"""对话记忆 — 按 session_id 管理对话历史，SQLite 持久化。

特性：
- 内存 + SQLite 双写：读走内存（快），写同时落盘（持久化）
- 启动时自动从 SQLite 加载历史
- 自动截断旧消息，防止超出 LLM 上下文窗口
- 单条消息最大 4000 字符
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 单条消息最大字符数（防止工具返回超长内容撑爆上下文）
_MAX_MESSAGE_CHARS = 4000
# 每个会话保留的最大消息轮数（一轮 = user + assistant）
_MAX_TURNS = 10
# SQLite 数据库路径
_DB_PATH = Path(__file__).parent.parent.parent / "data" / "conversations.db"


@dataclass
class Message:
    role: str  # system / user / assistant / tool
    content: str | None = None
    tool_call_id: str | None = None
    name: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role}
        if self.content is not None:
            d["content"] = self.content
        if self.tool_calls is not None:
            d["tool_calls"] = self.tool_calls
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        if self.name:
            d["name"] = self.name
        return d


class ConversationMemory:
    """按 session_id 管理的对话记忆，SQLite 持久化。"""

    def __init__(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt
        self._sessions: dict[str, list[Message]] = defaultdict(list)
        self._db: sqlite3.Connection | None = None
        self._init_db()
        self._load_from_db()

    def _init_db(self) -> None:
        """初始化 SQLite 数据库。"""
        try:
            _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(_DB_PATH), check_same_thread=False)
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT,
                    tool_call_id TEXT,
                    name TEXT,
                    tool_calls_json TEXT,
                    timestamp REAL NOT NULL
                )
            """)
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_session ON messages(session_id)")
            self._db.commit()
        except Exception as e:
            print(f"[memory] SQLite 初始化失败，将使用纯内存模式: {e}", file=sys.stderr)
            self._db = None

    def _load_from_db(self) -> None:
        """从 SQLite 加载历史对话到内存。"""
        if not self._db:
            return
        try:
            rows = self._db.execute(
                "SELECT session_id, role, content, tool_call_id, name, tool_calls_json, timestamp "
                "FROM messages ORDER BY id ASC"
            ).fetchall()
            count = 0
            for session_id, role, content, tool_call_id, name, tool_calls_json, timestamp in rows:
                tool_calls = json.loads(tool_calls_json) if tool_calls_json else None
                msg = Message(
                    role=role,
                    content=content,
                    tool_call_id=tool_call_id,
                    name=name,
                    tool_calls=tool_calls,
                    timestamp=timestamp,
                )
                self._sessions[session_id].append(msg)
                count += 1
            # 加载后也做一次截断
            for sid in list(self._sessions.keys()):
                self._truncate(sid)
            print(f"[memory] 已从 SQLite 加载 {count} 条历史消息，{len(self._sessions)} 个会话", file=sys.stderr)
        except Exception as e:
            print(f"[memory] 从 SQLite 加载失败: {e}", file=sys.stderr)

    def _persist(self, session_id: str, msg: Message) -> None:
        """写入一条消息到 SQLite。"""
        if not self._db:
            return
        try:
            tool_calls_json = json.dumps(msg.tool_calls, ensure_ascii=False) if msg.tool_calls else None
            self._db.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, name, tool_calls_json, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, msg.role, msg.content, msg.tool_call_id, msg.name, tool_calls_json, msg.timestamp),
            )
            self._db.commit()
        except Exception as e:
            print(f"[memory] 写入 SQLite 失败: {e}", file=sys.stderr)

    def add(self, session_id: str, role: str, content: str | None = None, **kwargs: Any) -> None:
        """添加一条消息。"""
        if content and len(content) > _MAX_MESSAGE_CHARS:
            content = content[:_MAX_MESSAGE_CHARS] + "\n...(已截断)"
        msg = Message(role=role, content=content, **kwargs)
        self._sessions[session_id].append(msg)
        self._persist(session_id, msg)
        self._truncate(session_id)

    def add_raw(self, session_id: str, message: Message) -> None:
        """直接添加 Message 对象（用于含 tool_calls 的 assistant 消息）。"""
        if message.content and len(message.content) > _MAX_MESSAGE_CHARS:
            message.content = message.content[:_MAX_MESSAGE_CHARS] + "\n...(已截断)"
        self._sessions[session_id].append(message)
        self._persist(session_id, message)
        self._truncate(session_id)

    def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        """获取发送给 LLM 的完整消息列表（含 system prompt）。"""
        history = self._sessions.get(session_id, [])
        return [{"role": "system", "content": self._system_prompt}] + [
            m.to_dict() for m in history
        ]

    def get_recent_summary(self, session_id: str, limit: int = 5) -> str:
        """获取最近几条消息的摘要（用于会话列表展示）。"""
        history = self._sessions.get(session_id, [])
        user_msgs = [m for m in history if m.role == "user"]
        if not user_msgs:
            return "空会话"
        last = user_msgs[-1].content or ""
        return last[:50] + ("..." if len(last) > 50 else "")

    def clear(self, session_id: str) -> None:
        """清空会话（同时删除 SQLite 记录）。"""
        self._sessions.pop(session_id, None)
        if self._db:
            try:
                self._db.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
                self._db.commit()
            except Exception as e:
                print(f"[memory] 删除 SQLite 记录失败: {e}", file=sys.stderr)

    def _truncate(self, session_id: str) -> None:
        """保留最近 N 轮对话，防止上下文过长。"""
        history = self._sessions[session_id]
        max_messages = _MAX_TURNS * 2 + 4
        while len(history) > max_messages:
            first_user_idx = next(
                (i for i, m in enumerate(history) if m.role == "user"), 0
            )
            del history[:first_user_idx + 1]

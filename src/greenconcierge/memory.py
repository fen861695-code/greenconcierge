"""短期对话记忆 — 按 session_id 管理对话历史。

P1 阶段用内存存储，后续可换 SQLite/Redis。
自动截断旧消息，防止超出 LLM 上下文窗口。
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

# 单条消息最大字符数（防止工具返回超长内容撑爆上下文）
_MAX_MESSAGE_CHARS = 4000
# 每个会话保留的最大消息轮数（一轮 = user + assistant）
_MAX_TURNS = 10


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
    """按 session_id 管理的对话记忆。"""

    def __init__(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt
        self._sessions: dict[str, list[Message]] = defaultdict(list)

    def add(self, session_id: str, role: str, content: str | None = None, **kwargs: Any) -> None:
        """添加一条消息。"""
        if content and len(content) > _MAX_MESSAGE_CHARS:
            content = content[:_MAX_MESSAGE_CHARS] + "\n...(已截断)"
        self._sessions[session_id].append(
            Message(role=role, content=content, **kwargs)
        )
        self._truncate(session_id)

    def add_raw(self, session_id: str, message: Message) -> None:
        """直接添加 Message 对象（用于含 tool_calls 的 assistant 消息）。"""
        if message.content and len(message.content) > _MAX_MESSAGE_CHARS:
            message.content = message.content[:_MAX_MESSAGE_CHARS] + "\n...(已截断)"
        self._sessions[session_id].append(message)
        self._truncate(session_id)

    def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        """获取发送给 LLM 的完整消息列表（含 system prompt）。"""
        history = self._sessions.get(session_id, [])
        return [{"role": "system", "content": self._system_prompt}] + [
            m.to_dict() for m in history
        ]

    def clear(self, session_id: str) -> None:
        """清空会话。"""
        self._sessions.pop(session_id, None)

    def _truncate(self, session_id: str) -> None:
        """保留最近 N 轮对话，防止上下文过长。"""
        history = self._sessions[session_id]
        max_messages = _MAX_TURNS * 2 + 4
        while len(history) > max_messages:
            first_user_idx = next(
                (i for i, m in enumerate(history) if m.role == "user"), 0
            )
            del history[:first_user_idx + 1]

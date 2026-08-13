"""用户偏好记忆 — 按 session_id 存储用户的常用设置。

P2 功能：记住用户的预算、质量要求、模式偏好等，下次对话自动带入。
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# 偏好持久化文件（P2 先用 JSON 文件，后续可换 SQLite）
_PREF_FILE = Path(__file__).parent.parent.parent / "data" / "preferences.json"


@dataclass
class UserPreference:
    """用户偏好。"""
    default_budget_rmb: float | None = None
    default_quality: str | None = None  # economy / standard / high
    default_mode: str | None = None  # smart / economy / quality
    default_output_length: str | None = None  # short / medium / long
    preferred_models: list[str] = field(default_factory=list)
    auto_confirm: bool = False  # 是否自动确认下单（默认关闭）
    note: str = ""  # 用户备注

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def update(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            if hasattr(self, key) and value is not None:
                setattr(self, key, value)


class PreferenceStore:
    """按 session_id 管理的用户偏好存储。"""

    def __init__(self) -> None:
        self._prefs: dict[str, UserPreference] = {}
        self._load()

    def get(self, session_id: str) -> UserPreference:
        """获取用户偏好，不存在则返回默认。"""
        return self._prefs.get(session_id, UserPreference())

    def update(self, session_id: str, **kwargs: Any) -> UserPreference:
        """更新用户偏好。"""
        pref = self._prefs.setdefault(session_id, UserPreference())
        pref.update(**kwargs)
        self._save()
        logger.info("会话 %s 偏好已更新: %s", session_id, kwargs)
        return pref

    def reset(self, session_id: str) -> None:
        """重置用户偏好。"""
        self._prefs.pop(session_id, None)
        self._save()

    def fill_analyze_params(self, session_id: str, params: dict[str, Any]) -> dict[str, Any]:
        """用用户偏好补全 analyze_task 的缺失参数。"""
        pref = self.get(session_id)
        filled = dict(params)
        if not filled.get("budget_rmb") and pref.default_budget_rmb:
            filled["budget_rmb"] = pref.default_budget_rmb
        if not filled.get("quality_requirement") and pref.default_quality:
            filled["quality_requirement"] = pref.default_quality
        if not filled.get("output_length") and pref.default_output_length:
            filled["output_length"] = pref.default_output_length
        return filled

    def _load(self) -> None:
        """从文件加载偏好。"""
        try:
            if _PREF_FILE.exists():
                data = json.loads(_PREF_FILE.read_text(encoding="utf-8"))
                for sid, pref_data in data.items():
                    self._prefs[sid] = UserPreference(**pref_data)
                logger.info("已加载 %d 个用户偏好", len(self._prefs))
        except (json.JSONDecodeError, TypeError, OSError) as e:
            logger.warning("加载偏好文件失败: %s", e)

    def _save(self) -> None:
        """保存偏好到文件。"""
        try:
            _PREF_FILE.parent.mkdir(parents=True, exist_ok=True)
            data = {sid: pref.to_dict() for sid, pref in self._prefs.items()}
            _PREF_FILE.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as e:
            logger.warning("保存偏好文件失败: %s", e)

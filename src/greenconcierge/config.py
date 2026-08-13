"""Agent 配置 — 从环境变量加载，支持 .env 文件。"""
from __future__ import annotations

import os
from enum import Enum
from pathlib import Path

from dotenv import load_dotenv

# 加载项目根目录的 .env
_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)


class LLMProvider(str, Enum):
    OLLAMA = "ollama"
    OPENAI = "openai"


def _get(key: str, default: str) -> str:
    return os.environ.get(key, default)


def _get_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, str(default)))
    except ValueError:
        return default


def _get_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, str(default)))
    except ValueError:
        return default


class Settings:
    """应用配置。"""

    def __init__(self) -> None:
        # LLM
        self.llm_provider = LLMProvider(_get("LLM_PROVIDER", "ollama"))
        self.ollama_base_url = _get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        self.ollama_model = _get("OLLAMA_MODEL", "qwen2.5:7b")
        self.openai_base_url = _get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        self.openai_api_key = _get("OPENAI_API_KEY", "")
        self.openai_model = _get("OPENAI_MODEL", "gpt-4o-mini")

        # GreenFlex
        self.greenflex_api_url = _get("GREENFLEX_API_URL", "http://127.0.0.1:8000")

        # Agent server
        self.agent_host = _get("AGENT_HOST", "127.0.0.1")
        self.agent_port = _get_int("AGENT_PORT", 8001)

        # 下单确认阈值（微元，100000 = ¥0.1）
        self.order_confirm_threshold_micro_rmb = _get_int(
            "ORDER_CONFIRM_THRESHOLD_MICRO_RMB", 100_000
        )

        # LLM 生成参数
        self.llm_temperature = _get_float("LLM_TEMPERATURE", 0.3)
        self.llm_max_tokens = _get_int("LLM_MAX_TOKENS", 1024)

    @property
    def llm_model(self) -> str:
        if self.llm_provider == LLMProvider.OLLAMA:
            return self.ollama_model
        return self.openai_model


settings = Settings()

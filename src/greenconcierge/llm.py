"""LLM 客户端 — OpenAI 兼容格式，支持 Ollama 本地和云 API 切换。

不依赖 openai 库，直接用 httpx 调 /v1/chat/completions，
因为 Ollama、DeepSeek、豆包、OpenAI 都兼容这个格式。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from .config import LLMProvider, settings

logger = logging.getLogger(__name__)


@dataclass
class ToolCall:
    """LLM 返回的工具调用请求。"""
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    """LLM 响应：要么是文本，要么是工具调用。"""
    content: str | None
    tool_calls: list[ToolCall]
    raw: dict[str, Any]


class LLMClient:
    """OpenAI 兼容的 chat completions 客户端。"""

    def __init__(self) -> None:
        if settings.llm_provider == LLMProvider.OLLAMA:
            self._base_url = settings.ollama_base_url.rstrip("/")
            self._api_key = "ollama"  # Ollama 不校验
            self._model = settings.ollama_model
        else:
            # 去掉末尾的 /v1，统一在请求时拼接
            self._base_url = settings.openai_base_url.rstrip("/").removesuffix("/v1")
            self._api_key = settings.openai_api_key
            self._model = settings.openai_model

        self._temperature = settings.llm_temperature
        self._max_tokens = settings.llm_max_tokens

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """调用 chat completions API。

        Args:
            messages: OpenAI 格式消息列表
            tools: function calling 工具定义
            temperature: 覆盖默认温度
            max_tokens: 覆盖默认最大 token
        """
        url = f"{self._base_url}/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self._temperature,
            "max_tokens": max_tokens if max_tokens is not None else self._max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        choice = data["choices"][0]
        msg = choice["message"]

        tool_calls: list[ToolCall] = []
        if msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                func = tc["function"]
                try:
                    args = json.loads(func["arguments"])
                except (json.JSONDecodeError, TypeError):
                    args = {}
                tool_calls.append(ToolCall(
                    id=tc["id"],
                    name=func["name"],
                    arguments=args,
                ))

        return LLMResponse(
            content=msg.get("content"),
            tool_calls=tool_calls,
            raw=data,
        )

    async def health_check(self) -> bool:
        """检查 LLM 服务是否可用。"""
        try:
            if settings.llm_provider == LLMProvider.OLLAMA:
                url = f"{self._base_url}/api/tags"
            else:
                url = f"{self._base_url}/models"
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(url, headers={"Authorization": f"Bearer {self._api_key}"})
                return resp.status_code == 200
        except Exception:
            return False

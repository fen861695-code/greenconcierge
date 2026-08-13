"""Agent API 请求/响应模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """用户聊天请求。"""
    session_id: str = Field(
        default="default",
        description="会话 ID，用于隔离不同用户的对话历史",
        min_length=1,
        max_length=64,
    )
    message: str = Field(
        ...,
        description="用户消息",
        min_length=1,
        max_length=8192,
    )


class ChatResponse(BaseModel):
    """Agent 回复。"""
    session_id: str
    reply: str


class HealthResponse(BaseModel):
    """健康检查响应。"""
    status: str
    llm_provider: str
    llm_model: str
    llm_available: bool
    greenflex_url: str


class ResetRequest(BaseModel):
    """重置会话请求。"""
    session_id: str = Field(default="default", min_length=1, max_length=64)

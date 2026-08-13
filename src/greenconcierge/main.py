"""GreenFlex Agent FastAPI 入口。

启动：
    uvicorn greenconcierge.main:app --host 127.0.0.1 --port 8001 --reload

接口：
    POST /agent/chat    — 发送消息
    POST /agent/reset   — 重置会话
    GET  /agent/health  — 健康检查
"""
from __future__ import annotations

import logging

from fastapi import FastAPI

from . import __version__
from .agent import GreenFlexAgent
from .config import LLMProvider, settings
from .schemas import ChatRequest, ChatResponse, HealthResponse, ResetRequest

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="GreenFlex Agent",
    description="绿色推理智能管家 — 对话式模型推荐与订单管理",
    version=__version__,
)

# 全局 agent 实例
_agent = GreenFlexAgent()


@app.post("/agent/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    """发送消息给 agent，返回回复。"""
    logger.info("会话 %s 收到消息: %s", req.session_id, req.message[:100])
    reply = await _agent.chat(req.session_id, req.message)
    return ChatResponse(session_id=req.session_id, reply=reply)


@app.post("/agent/reset")
async def reset(req: ResetRequest) -> dict:
    """重置指定会话的对话历史。"""
    _agent.reset(req.session_id)
    return {"status": "ok", "session_id": req.session_id}


@app.get("/agent/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """检查 agent 和 LLM 服务状态。"""
    llm_ok = await _agent.llm.health_check()
    return HealthResponse(
        status="ok" if llm_ok else "degraded",
        llm_provider=settings.llm_provider.value,
        llm_model=settings.llm_model,
        llm_available=llm_ok,
        greenflex_url=settings.greenflex_api_url,
    )


@app.get("/")
async def root() -> dict:
    return {
        "name": "GreenFlex Agent",
        "version": __version__,
        "docs": "/docs",
    }

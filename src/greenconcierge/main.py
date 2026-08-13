"""GreenFlex Agent FastAPI 入口。

启动：
    uvicorn greenconcierge.main:app --host 127.0.0.1 --port 8001 --reload

接口：
    POST /agent/chat    — 发送消息
    POST /agent/reset   — 重置会话
    GET  /agent/health  — 健康检查
    GET  /              — 聊天测试页面
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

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
    title="GreenConcierge",
    description="绿色推理管家 — 对话式模型推荐与订单管理",
    version=__version__,
)

# 全局 agent 实例
_agent = GreenFlexAgent()

# 静态文件目录
_STATIC_DIR = Path(__file__).parent / "static"


@app.get("/")
async def index() -> FileResponse:
    """聊天测试页面。"""
    return FileResponse(_STATIC_DIR / "index.html")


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


# 挂载静态文件（放在最后，避免覆盖 API 路由）
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

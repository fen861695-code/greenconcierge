"""GreenFlex Agent FastAPI 入口。

启动：
    uvicorn greenconcierge.main:app --host 127.0.0.1 --port 8001 --reload

接口：
    POST /agent/chat          — 发送消息（同步）
    POST /agent/chat/stream   — 发送消息（SSE 流式，实时展示工具调用）
    POST /agent/reset         — 重置会话
    GET  /agent/health        — 健康检查
    GET  /agent/sessions      — 列出活跃会话
    GET  /                    — 聊天测试页面
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .agent import GreenFlexAgent
from .config import LLMProvider, settings
from .mcp_server import MCPServer
from .mcp_sse import MCPSSEManager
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

# MCP SSE 传输（复用同一个 agent 实例，共享记忆与 RAG 索引）
_mcp_server = MCPServer(agent=_agent)
_mcp_manager = MCPSSEManager(_mcp_server)

# 静态文件目录
_STATIC_DIR = Path(__file__).parent / "static"


@app.get("/")
async def index() -> FileResponse:
    """聊天测试页面。"""
    return FileResponse(_STATIC_DIR / "index.html")


@app.post("/agent/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    """发送消息给 agent，返回回复（同步版本）。"""
    logger.info("会话 %s 收到消息: %s", req.session_id, req.message[:100])
    reply = await _agent.chat(req.session_id, req.message)
    return ChatResponse(session_id=req.session_id, reply=reply)


@app.post("/agent/chat/stream")
async def chat_stream(req: ChatRequest):
    """发送消息给 agent，SSE 流式返回事件。

    事件格式：data: {"type": "thinking|tool_call|tool_result|reply|error|done", ...}
    """
    logger.info("流式会话 %s 收到消息: %s", req.session_id, req.message[:100])

    async def event_generator():
        async for event in _agent.chat_stream(req.session_id, req.message):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/agent/reset")
async def reset(req: ResetRequest) -> dict:
    """重置指定会话的对话历史。"""
    _agent.reset(req.session_id)
    return {"status": "ok", "session_id": req.session_id}


@app.get("/agent/sessions")
async def list_sessions() -> dict:
    """列出当前活跃的会话 ID。"""
    sessions = list(_agent.memory._sessions.keys())
    return {"sessions": sessions, "count": len(sessions)}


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


# ------------------------------------------------------------------
# MCP SSE 端点（远程接入：豆包手机端 / 远程客户端）
# ------------------------------------------------------------------

@app.get("/mcp/sse")
async def mcp_sse(request: Request) -> StreamingResponse:
    """MCP SSE 长连接端点。"""
    return await _mcp_manager.sse_endpoint(request)


@app.post("/mcp/messages/")
async def mcp_messages(request: Request):
    """MCP JSON-RPC 消息接收端点。"""
    return await _mcp_manager.messages_endpoint(request)


@app.get("/mcp/health")
async def mcp_health() -> dict:
    """MCP SSE 服务状态。"""
    return {
        "status": "ok",
        "active_sessions": len(_mcp_manager.sessions),
        "transport": "sse",
    }


# 挂载静态文件（放在最后，避免覆盖 API 路由）
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

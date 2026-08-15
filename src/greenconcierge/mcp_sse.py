"""MCP SSE 传输 — 将 MCPServer 通过 HTTP + Server-Sent Events 暴露。

MCP SSE 协议流程：
  1. 客户端 GET /mcp/sse 建立长连接
  2. 服务器立即发送 event: endpoint，告知客户端 POST 消息的 URL
  3. 客户端 POST JSON-RPC 消息到该 URL
  4. 服务器处理后通过 SSE 连接发送 event: message

端点：
  GET  /mcp/sse          — 建立 SSE 连接
  POST /mcp/messages/    — 发送 JSON-RPC 消息（query 参数 session_id）

无需第三方 SSE 库，基于 Starlette StreamingResponse 实现。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Optional

from fastapi import Request, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse

from .mcp_server import MCPServer

logger = logging.getLogger("greenconcierge.mcp_sse")

# SSE 心跳间隔（秒），防止反向代理超时断开
_HEARTBEAT_INTERVAL = 15


class MCPSSEManager:
    """管理 SSE 会话：每个连接一个 session_id + asyncio.Queue。"""

    def __init__(self, server: MCPServer, messages_path: str = "/mcp/messages/") -> None:
        self.server = server
        self.messages_path = messages_path
        self.sessions: dict[str, asyncio.Queue[dict[str, Any]]] = {}

    async def sse_endpoint(self, request: Request) -> StreamingResponse:
        """GET /mcp/sse — 建立 SSE 长连接。"""
        session_id = str(uuid.uuid4())
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sessions[session_id] = queue
        logger.info("MCP SSE 连接建立: %s (当前 %d 个连接)", session_id, len(self.sessions))

        async def event_stream():
            try:
                # 立即发送一个注释行，强制代理/隧道刷新缓冲区
                yield ": connected\r\n\r\n"
                # 第一条事件：endpoint，告诉客户端 POST 消息的地址
                endpoint_url = f"{self.messages_path}?session_id={session_id}"
                yield f"event: endpoint\r\ndata: {endpoint_url}\r\n\r\n"

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        message = await asyncio.wait_for(
                            queue.get(), timeout=_HEARTBEAT_INTERVAL
                        )
                        payload = json.dumps(message, ensure_ascii=False)
                        yield f"event: message\r\ndata: {payload}\r\n\r\n"
                    except asyncio.TimeoutError:
                        # SSE 注释行作为心跳，客户端会忽略
                        yield ": keepalive\r\n\r\n"
            finally:
                self.sessions.pop(session_id, None)
                logger.info("MCP SSE 连接断开: %s (剩余 %d 个)", session_id, len(self.sessions))

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    async def messages_endpoint(self, request: Request) -> JSONResponse:
        """POST /mcp/messages/?session_id=xxx — 接收 JSON-RPC 消息。"""
        session_id = request.query_params.get("session_id", "")
        if not session_id or session_id not in self.sessions:
            raise HTTPException(status_code=404, detail="Unknown or expired session_id")

        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON body")

        logger.debug("SSE session %s 收到消息: %s", session_id, body.get("method", ""))

        response = await self.server.handle_message(body)
        if response is not None:
            await self.sessions[session_id].put(response)

        # MCP 规范：POST 端点返回 202 Accepted
        return JSONResponse(status_code=202, content={"ok": True})


def create_sse_app(server: Optional[MCPServer] = None) -> tuple[Any, MCPSSEManager]:
    """创建独立的 MCP SSE ASGI 应用（用于单独部署）。

    返回 (app, manager)。如果只想挂载到已有 FastAPI 应用，
    直接实例化 MCPSSEManager 并添加路由即可。
    """
    from fastapi import FastAPI

    server = server or MCPServer()
    manager = MCPSSEManager(server)

    app = FastAPI(title="GreenConcierge MCP (SSE)", version="1.0.0")

    @app.get("/mcp/sse")
    async def _sse(request: Request):
        return await manager.sse_endpoint(request)

    @app.post("/mcp/messages/")
    async def _messages(request: Request):
        return await manager.messages_endpoint(request)

    @app.get("/health")
    async def _health():
        return {"status": "ok", "sessions": len(manager.sessions)}

    return app, manager

"""GreenConcierge MCP Server — Model Context Protocol 实现。

支持两种传输方式：
  1. stdio：python -m greenconcierge.mcp_server（Codex / Claude Code / Cursor / 豆包桌面端）
  2. SSE ：通过 FastAPI 挂载 /mcp/sse 和 /mcp/messages/（远程 / 手机端接入）

MCP 工具列表：
    - chat: 与绿色推理管家对话（核心能力，含 pre-task 分析、工具调用、RAG）
    - analyze_task: 任务分析与报价（快捷方式）
    - list_models: 列出可用模型
    - search_knowledge_base: 知识库检索
    - get_energy_status: 实时能耗/碳排状态
"""
from __future__ import annotations

import asyncio
import json
import sys
import logging
from typing import Any, Optional

from .agent import GreenFlexAgent

logger = logging.getLogger("greenconcierge.mcp")

# MCP 协议版本
MCP_PROTOCOL_VERSION = "2024-11-05"

# 服务器信息
SERVER_INFO = {
    "name": "greenconcierge",
    "version": "1.0.0",
}


class MCPServer:
    """MCP Server，核心逻辑与传输层解耦。

    handle_message() 接收一条 JSON-RPC 消息，返回响应 dict（通知返回 None）。
    - stdio 传输：调用 run() 读写标准流
    - SSE 传输：由 mcp_sse.py 中的路由调用 handle_message()
    """

    def __init__(self, agent: Optional[GreenFlexAgent] = None) -> None:
        self.agent = agent or GreenFlexAgent()
        self._initialized = False
        self._sessions: dict[str, str] = {}  # mcp_session_id -> agent_session_id

    # ------------------------------------------------------------------
    # 传输无关的核心处理
    # ------------------------------------------------------------------

    async def handle_message(self, request: dict[str, Any]) -> Optional[dict[str, Any]]:
        """处理单条 JSON-RPC 消息，返回响应 dict；通知（无 id）返回 None。"""
        req_id = request.get("id")
        method = request.get("method", "")
        params = request.get("params", {})

        # initialized 通知：无响应
        if method in ("initialized", "notifications/initialized"):
            self._initialized = True
            return None

        try:
            if method == "initialize":
                result = await self._handle_initialize(params)
            elif method == "tools/list":
                result = self._handle_tools_list()
            elif method == "tools/call":
                result = await self._handle_tools_call(params)
            elif method == "ping":
                result = {}
            else:
                # 未知通知（无 id）静默忽略
                if req_id is None:
                    return None
                return self._error(req_id, -32601, f"未知方法: {method}")
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as e:
            logger.exception("处理请求异常: %s", e)
            return self._error(req_id, -32603, str(e))

    # ------------------------------------------------------------------
    # stdio 传输
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """stdio 主循环：从 stdin 读取请求，处理后写入 stdout。"""
        while True:
            try:
                line = await asyncio.to_thread(sys.stdin.readline)
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    request = json.loads(line)
                except json.JSONDecodeError:
                    continue
                response = await self.handle_message(request)
                if response is not None:
                    self._write(response)
            except Exception as e:
                logger.exception("MCP 主循环异常: %s", e)

    def _write(self, data: dict[str, Any]) -> None:
        """写入 JSON-RPC 响应到 stdout（仅 stdio 模式使用）。"""
        try:
            sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except Exception as e:
            logger.error("写入响应失败: %s", e)

    # ------------------------------------------------------------------
    # 各 method 处理
    # ------------------------------------------------------------------

    async def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        self._initialized = True
        return {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": SERVER_INFO,
        }

    def _handle_tools_list(self) -> dict[str, Any]:
        tools = [
            {
                "name": "chat",
                "description": "与绿色推理管家对话。支持任务分析、模型推荐、报价、下单、能耗查询、知识库问答。自动进行 pre-task 分析（模糊输入渐进式澄清、参数自动解析、能力推荐）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "message": {
                            "type": "string",
                            "description": "用户消息，例如'帮我分类500条评论预算10块'、'PUE是什么'、'再跑一次'",
                        },
                        "session_id": {
                            "type": "string",
                            "description": "会话ID，用于多轮对话。同一对话请保持相同的 session_id。",
                        },
                    },
                    "required": ["message"],
                },
            },
            {
                "name": "analyze_task",
                "description": "任务分析与报价快捷方式。输入任务描述，返回推荐模型方案（含价格、能耗、碳排、预计耗时）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "任务描述，例如'帮我分类500条客户评论'"},
                        "task_type": {
                            "type": "string",
                            "enum": ["auto", "classification", "extraction", "summarization", "generation", "analysis", "code", "translation", "general"],
                            "description": "任务类型",
                        },
                        "item_count": {"type": "integer", "description": "数据条数"},
                        "budget_rmb": {"type": "number", "description": "预算（元）"},
                        "quality_requirement": {
                            "type": "string",
                            "enum": ["minimum", "standard", "high"],
                            "description": "质量要求",
                        },
                    },
                    "required": ["prompt"],
                },
            },
            {
                "name": "list_models",
                "description": "列出 GreenFlex 平台可用的模型，包含本地模型和云端 API 模型的规格、定价、能耗数据。",
                "inputSchema": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "search_knowledge_base",
                "description": "检索能耗/碳排放知识库。覆盖 PUE、GPU 功耗、电网碳强度、碳排计算方法、绿电、WUE 等 7 大领域。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索关键词"},
                        "top_k": {"type": "integer", "description": "返回结果数量", "default": 3},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "get_energy_status",
                "description": "获取当前实时电价、电网碳强度、绿色时段等能耗相关状态信息。",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]
        return {"tools": tools}

    async def _handle_tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name", "")
        arguments = params.get("arguments", {})
        if name == "chat":
            content = await self._tool_chat(arguments)
        elif name == "analyze_task":
            content = await self._tool_analyze_task(arguments)
        elif name == "list_models":
            content = await self._tool_list_models(arguments)
        elif name == "search_knowledge_base":
            content = await self._tool_search_kb(arguments)
        elif name == "get_energy_status":
            content = await self._tool_energy_status(arguments)
        else:
            return {
                "content": [{"type": "text", "text": f"未知工具: {name}"}],
                "isError": True,
            }
        return {"content": [{"type": "text", "text": content}]}

    async def _tool_chat(self, args: dict[str, Any]) -> str:
        message = args.get("message", "")
        session_id = args.get("session_id", "default")
        if not message:
            return "请提供 message 参数。"
        agent_session = f"mcp_{session_id}"
        reply = await self.agent.chat(agent_session, message)
        return reply

    async def _tool_analyze_task(self, args: dict[str, Any]) -> str:
        result = await self.agent.tools.execute("analyze_task", args)
        return result

    async def _tool_list_models(self, args: dict[str, Any]) -> str:
        result = await self.agent.tools.execute("list_models", args)
        return result

    async def _tool_search_kb(self, args: dict[str, Any]) -> str:
        result = await self.agent.tools.execute("search_knowledge_base", args)
        return result

    async def _tool_energy_status(self, args: dict[str, Any]) -> str:
        result = await self.agent.tools.execute("get_energy_status", args)
        return result

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------

    def _error(self, req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }


def main() -> None:
    """stdio MCP Server 入口。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        stream=sys.stderr,
    )
    server = MCPServer()
    asyncio.run(server.run())


if __name__ == "__main__":
    main()

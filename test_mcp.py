#!/usr/bin/env python3
"""MCP 客户端测试脚本 — 模拟真实用户与 GreenConcierge MCP Server 的对话。"""
import asyncio
import json
import sys
import os

# 确保 greenconcierge 包可导入
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from greenconcierge.mcp_server import MCPServer


class MCPClientTester:
    """直接调用 MCPServer 内部方法，模拟 stdio JSON-RPC 交互。"""

    def __init__(self):
        self.server = MCPServer()
        self.req_id = 0

    async def initialize(self):
        self.req_id += 1
        result = await self.server._handle_initialize({
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "tester", "version": "1.0"},
        })
        return result

    async def list_tools(self):
        return self.server._handle_tools_list()

    async def call_tool(self, name, arguments):
        self.req_id += 1
        params = {"name": name, "arguments": arguments}
        result = await self.server._handle_tools_call(params)
        return result

    async def chat(self, message, session_id="test-session"):
        """模拟用户发消息，返回 Agent 回复。"""
        result = await self.call_tool("chat", {
            "message": message,
            "session_id": session_id,
        })
        # 提取文本内容
        if isinstance(result, dict) and "content" in result:
            for item in result["content"]:
                if item.get("type") == "text":
                    return item["text"]
        return json.dumps(result, ensure_ascii=False, indent=2)


async def main():
    tester = MCPClientTester()

    print("=" * 70)
    print("  GreenConcierge MCP Server 测试")
    print("=" * 70)

    # 1. 初始化
    print("\n[1] 初始化 MCP 连接...")
    init_result = await tester.initialize()
    print(f"  协议版本: {init_result['protocolVersion']}")
    print(f"  服务器: {init_result['serverInfo']['name']} v{init_result['serverInfo']['version']}")

    # 2. 列出工具
    print("\n[2] 可用 MCP 工具:")
    tools_result = await tester.list_tools()
    for tool in tools_result["tools"]:
        print(f"  - {tool['name']}: {tool['description'][:60]}...")

    # 3. 模拟真实用户问答
    test_cases = [
        {
            "title": "场景1: 知识库问答 — 询问 PUE 概念",
            "message": "PUE是什么？国家一级标准是多少？",
        },
        {
            "title": "场景2: 任务分析与报价 — 分类任务",
            "message": "帮我分类500条客户评论，预算5块钱",
        },
        {
            "title": "场景3: 查看可用模型",
            "message": "现在有哪些模型可以用？",
        },
        {
            "title": "场景4: 知识库问答 — GPU 功耗",
            "message": "H100 GPU的功耗是多少？",
        },
        {
            "title": "场景5: 实时能耗状态",
            "message": "现在电网碳强度怎么样？",
        },
    ]

    for i, tc in enumerate(test_cases, 3):
        print(f"\n{'=' * 70}")
        print(f"[{i}] {tc['title']}")
        print(f"{'=' * 70}")
        print(f"\n👤 用户: {tc['message']}")
        print(f"\n🤖 GreenConcierge:")
        print("-" * 50)
        try:
            reply = await tester.chat(tc["message"], session_id=f"user_{i}")
            print(reply)
        except Exception as e:
            print(f"❌ 错误: {e}")
            import traceback
            traceback.print_exc()
        print("-" * 50)

    print("\n" + "=" * 70)
    print("  测试完成")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())

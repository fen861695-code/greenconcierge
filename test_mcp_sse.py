#!/usr/bin/env python3
"""MCP SSE 客户端测试 — 模拟豆包等远程客户端通过 HTTP+SSE 连接 GreenConcierge。

用法: python3 test_mcp_sse.py [base_url]
默认 base_url: http://127.0.0.1:8001
"""
import asyncio
import json
import sys
import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"


async def wait_for_event(queue: asyncio.Queue, timeout: float = 60.0) -> dict:
    """从 SSE 事件队列中取出一条 message 事件的 JSON 数据。"""
    while True:
        event_type, data = await asyncio.wait_for(queue.get(), timeout=timeout)
        if event_type == "message":
            return json.loads(data)


async def main():
    # 用 queue 接收 SSE 事件
    event_queue: asyncio.Queue = asyncio.Queue()

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10, read=None, write=10, pool=10),
        trust_env=False,
    ) as client:
        # 1. 建立 SSE 连接
        async with client.stream("GET", f"{BASE}/mcp/sse") as resp:
            assert resp.status_code == 200, f"SSE 连接失败: {resp.status_code}"
            assert "text/event-stream" in resp.headers.get("content-type", "")

            messages_url = None
            current_event = None
            buffer = ""

            # 后台读取 SSE 流，解析事件放入 queue
            async def read_sse():
                nonlocal messages_url, current_event, buffer
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        current_event = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        data = line.split(":", 1)[1].strip()
                        if current_event == "endpoint":
                            messages_url = data if data.startswith("http") else f"{BASE}{data}"
                            print(f"[SSE] 收到 endpoint: {messages_url}")
                        elif current_event == "message":
                            await event_queue.put(("message", data))
                    elif line == "":
                        current_event = None

            reader_task = asyncio.create_task(read_sse())

            # 等待 endpoint 事件
            while messages_url is None:
                await asyncio.sleep(0.1)

            def post(msg):
                return client.post(messages_url, json=msg)

            # 2. initialize
            print("\n[1] initialize ...")
            await post({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": "sse-tester", "version": "1.0"}}
            })
            # initialized 通知
            await post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            r = await wait_for_event(event_queue)
            print(f"    ✅ {r['result']['serverInfo']}")

            # 3. tools/list
            print("\n[2] tools/list ...")
            await post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            r = await wait_for_event(event_queue)
            tools = [t["name"] for t in r["result"]["tools"]]
            print(f"    ✅ 工具: {tools}")

            # 4. get_energy_status
            print("\n[3] get_energy_status ...")
            await post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "get_energy_status", "arguments": {}}})
            r = await wait_for_event(event_queue)
            txt = r["result"]["content"][0]["text"]
            print(f"    ✅ {txt[:120]}")

            # 5. search_knowledge_base
            print("\n[4] search_knowledge_base ...")
            await post({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": "search_knowledge_base",
                                   "arguments": {"query": "PUE是什么", "top_k": 2}}})
            r = await wait_for_event(event_queue)
            data = json.loads(r["result"]["content"][0]["text"])
            print(f"    ✅ 命中 {data['result_count']} 条: " +
                  " | ".join(f"{x['source']}({x['score']:.2f})" for x in data["results"]))

            # 6. chat（端到端，含 DeepSeek + RAG）
            print("\n[5] chat: 'PUE是什么？' ...")
            await post({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {"name": "chat",
                                   "arguments": {"message": "PUE是什么？简单说", "session_id": "sse_test"}}})
            r = await wait_for_event(event_queue, timeout=90)
            reply = r["result"]["content"][0]["text"]
            print(f"    ✅ 回复 ({len(reply)}字): {reply[:150]}...")

            reader_task.cancel()

    print("\n" + "=" * 60)
    print("  MCP over SSE 端到端测试全部通过 ✅")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())

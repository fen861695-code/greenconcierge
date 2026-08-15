#!/bin/bash
# 一键启动 GreenFlex 后端 + GreenConcierge（含 MCP SSE 端点）
# 用法: ./start_all.sh
#
# 启动后：
#   GreenFlex 后端:     http://127.0.0.1:8000
#   GreenConcierge API: http://127.0.0.1:8001
#   MCP SSE 端点:       http://127.0.0.1:8001/mcp/sse
#   聊天测试页面:       http://127.0.0.1:8001/
#
# 远程接入（豆包手机端等）：用 ngrok/cloudflared 把 8001 端口暴露到公网，
# 然后在 MCP 客户端配置 SSE URL 为 https://<你的域名>/mcp/sse

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
GREENFLEX_DIR="${SCRIPT_DIR}/../greenflex/backend"

# ---------- 1. 启动 GreenFlex 后端 ----------
echo "==> 启动 GreenFlex 后端 (:8000) ..."
cd "$GREENFLEX_DIR"
PYTHONPATH=src nohup .venv/bin/uvicorn greenflex.api:app \
    --host 0.0.0.0 --port 8000 \
    > /tmp/greenflex_backend.log 2>&1 &
BACKEND_PID=$!
echo "    GreenFlex PID: $BACKEND_PID"

# 等待后端就绪
for i in $(seq 1 15); do
    if curl -s -m 1 http://127.0.0.1:8000/health/live >/dev/null 2>&1; then
        echo "    GreenFlex 后端就绪"
        break
    fi
    sleep 1
done

# ---------- 2. 启动 GreenConcierge ----------
echo "==> 启动 GreenConcierge (:8001, 含 MCP SSE) ..."
cd "$SCRIPT_DIR"
PYTHONPATH=src nohup python3 -m uvicorn greenconcierge.main:app \
    --host 0.0.0.0 --port 8001 \
    > /tmp/greenconcierge.log 2>&1 &
CONCIERGE_PID=$!
echo "    GreenConcierge PID: $CONCIERGE_PID"

# 等待就绪
for i in $(seq 1 15); do
    if curl -s -m 1 http://127.0.0.1:8001/agent/health >/dev/null 2>&1; then
        echo "    GreenConcierge 就绪"
        break
    fi
    sleep 1
done

echo ""
echo "========================================"
echo "  服务已启动"
echo "========================================"
echo "  GreenFlex 后端:  http://127.0.0.1:8000"
echo "  GreenConcierge:  http://127.0.0.1:8001"
echo "  MCP SSE 端点:    http://127.0.0.1:8001/mcp/sse"
echo "  测试页面:        http://127.0.0.1:8001/"
echo ""
echo "  日志: tail -f /tmp/greenflex_backend.log /tmp/greenconcierge.log"
echo "  停止: kill $BACKEND_PID $CONCIERGE_PID"
echo "========================================"

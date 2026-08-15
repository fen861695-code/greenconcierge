#!/bin/bash
# GreenConcierge MCP Server 启动脚本
# 用法: ./run_mcp.sh
# 用于 Codex / Claude Code / Cursor / 豆包 等 MCP 客户端配置

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

export PYTHONPATH="${SCRIPT_DIR}/src"

# 检查 API Key（config.py 会自动加载项目根目录 .env，此处仅做环境变量提示）
if [ -z "$OPENAI_API_KEY" ] && [ ! -f "${SCRIPT_DIR}/.env" ]; then
    echo "警告: 未设置 OPENAI_API_KEY 且 .env 不存在，chat 工具将无法使用" >&2
fi

# 检查 GreenFlex 后端
if [ -z "$GREENFLEX_API_URL" ]; then
    export GREENFLEX_API_URL="http://127.0.0.1:8000"
fi

exec python3 -m greenconcierge.mcp_server

# GreenConcierge — 绿色推理管家

GreenFlex 平台的对话式 AI 助手。用户用自然语言描述任务，agent 自动完成任务识别、模型推荐、报价、下单和状态查询。

> 详细搭建文档见 [BUILD_GUIDE.md](BUILD_GUIDE.md)

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置（推荐 DeepSeek API）
cp .env.example .env
# 编辑 .env，填入 DeepSeek API Key

# 3. 启动 GreenFlex 后端（端口 8000）
cd ../greenflex/backend
uvicorn greenflex.api:app --host 127.0.0.1 --port 8000

# 4. 启动 GreenConcierge（端口 8001）
cd ../../greenconcierge
PYTHONPATH=src uvicorn greenconcierge.main:app --host 127.0.0.1 --port 8001 --reload
```

## 使用

```bash
# 健康检查
curl http://127.0.0.1:8001/agent/health

# 对话
curl -X POST http://127.0.0.1:8001/agent/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id": "user1", "message": "帮我分类100条评论，预算5块钱"}'
```

或访问 http://127.0.0.1:8001/docs 在 Swagger 中测试。

## 项目结构

```
greenconcierge/
├── BUILD_GUIDE.md     # 详细搭建文档
├── requirements.txt
├── .env.example
└── src/greenconcierge/
    ├── main.py        # FastAPI 入口
    ├── config.py      # 配置
    ├── llm.py         # LLM 客户端（OpenAI 兼容）
    ├── tools.py       # GreenFlex API 工具集
    ├── agent.py       # Agent 核心循环
    ├── memory.py      # 对话记忆
    └── schemas.py     # API 模型
```

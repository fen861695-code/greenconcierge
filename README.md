# GreenConcierge — 绿色推理管家

> GreenFlex 平台的对话式 AI 助手，支持自然语言任务分析、模型推荐、报价下单、能耗查询和知识库问答。已打包为 MCP Server，可接入 Claude Desktop、Cursor、豆包等 MCP 客户端。

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-green.svg)](https://fastapi.tiangolo.com/)
[![MCP](https://img.shields.io/badge/MCP-2024--11--05-orange.svg)](https://modelcontextprotocol.io/)

## 功能特性

### Agent 核心能力

- **自然语言任务分析** — 用户描述任务（分类/抽取/摘要/生成/代码等），Agent 自动识别任务类型、数据量、预算，返回 Top3 模型推荐方案（含价格、能耗、碳排、预计耗时）
- **Pre-task 智能路由** — 不调用 LLM 的确定性前置层：模糊输入渐进式澄清、参数自动解析、复用意图识别（"再跑一次"）、跳过意图识别（"直接做"）、GreenFlex 离线提前拦截
- **12 个 Function Calling 工具** — 任务分析、下单、订单查询、取消、消费统计、模型列表、试跑对比、能耗状态、知识库检索、用户偏好管理
- **下单确认保护** — 提交订单前必须用户明确确认，防止误操作
- **多轮对话记忆** — SQLite 持久化对话历史，重启不丢失
- **流式输出** — SSE 实时推送思考状态、工具调用过程和结果

### RAG 知识库

- 内置 **AI 能耗与碳排放知识库**（7 篇文档，147 个文本片段）
- 基于 **jieba + TF-IDF + FAISS** 的轻量中文检索，无需 GPU 和外部 API
- 覆盖领域：PUE/WUE 标准、GPU 功耗基准、电网碳强度、碳排计算方法、Token 成本计算、数据中心能效、行业报告数据
- 知识问答自动 RAG 检索注入，Agent 基于检索结果回答，不编造

### MCP Server

- 同时支持 **stdio** 和 **SSE** 两种传输方式
- stdio 模式：接入 Claude Desktop、Cursor、Codex 等桌面客户端
- SSE 模式：通过 HTTP 远程接入豆包手机端等远程客户端
- 暴露 5 个 MCP 工具：`chat`、`analyze_task`、`list_models`、`search_knowledge_base`、`get_energy_status`

### Web 界面

- 深色主题聊天界面，支持流式输出、工具调用过程可视化
- 快捷操作按钮（分类任务、模型对比、能耗查询、我的偏好）
- 会话管理（多会话切换、新建对话、清空对话）
- 自动健康检查（LLM 和 GreenFlex 后端状态）

![首页](docs/screenshots/01-homepage.png)

## 架构

```
用户消息
   │
   ▼
┌─────────────────────────────────────────────┐
│           Pre-task 智能路由层                 │
│  意图检测(跳过/复用) │ 参数解析(数量/预算)    │
│  渐进式澄清(一次一个问题) │ GreenFlex健康检查  │
│  知识问答自动 RAG 注入                       │
└───────────────────┬─────────────────────────┘
                    ▼
┌─────────────────────────────────────────────┐
│        LLM Function Calling 循环             │
│   (DeepSeek / OpenAI 兼容 / Ollama 本地)     │
│                                              │
│   12 个工具 ──▶ GreenFlex API (模型/订单)    │
│             ──▶ RAG 知识库 (TF-IDF+FAISS)    │
└─────────────────────────────────────────────┘
                    │
                    ▼
              用户回复 / 流式事件
```

## 快速开始

### 环境要求

- Python 3.10+
- LLM API Key（推荐 [DeepSeek](https://platform.deepseek.com/)，便宜且 function calling 能力强）
- （可选）[GreenFlex](https://github.com/fen861695-code/greenflex) 后端运行在 `http://127.0.0.1:8000`
- （可选）Ollama 本地运行（使用本地模型时）

### 1. 安装

```bash
git clone https://github.com/fen861695-code/greenconcierge.git
cd greenconcierge

python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r requirements.txt
pip install jieba faiss-cpu numpy  # RAG 知识库依赖
```

### 2. 配置

```bash
cp .env.example .env
# 编辑 .env，填入 DeepSeek API Key
```

关键配置：

```bash
# LLM 提供商：openai（OpenAI 兼容格式，推荐 DeepSeek）或 ollama（本地）
LLM_PROVIDER=openai
OPENAI_BASE_URL=https://api.deepseek.com/v1
OPENAI_API_KEY=sk-你的APIKey
OPENAI_MODEL=deepseek-chat

# GreenFlex 后端地址（任务分析/下单需要，知识库问答不需要）
GREENFLEX_API_URL=http://127.0.0.1:8000
```

### 3. 启动

```bash
# 启动 GreenConcierge（含 Web 界面 + MCP SSE）
PYTHONPATH=src uvicorn greenconcierge.main:app --host 127.0.0.1 --port 8001

# 或一键启动 GreenFlex 后端 + GreenConcierge
./start_all.sh
```

启动后访问：

| 地址 | 说明 |
|------|------|
| http://127.0.0.1:8001/ | 聊天 Web 界面 |
| http://127.0.0.1:8001/docs | Swagger API 文档 |
| http://127.0.0.1:8001/agent/health | 健康检查 |
| http://127.0.0.1:8001/mcp/sse | MCP SSE 端点 |

## 使用示例

### 示例 1：知识库问答（RAG）

询问能耗/碳排放领域知识，Agent 自动检索知识库并回答：

```
👤 用户：PUE是什么？国家一级标准是多少？

🤖 GreenConcierge：
根据知识库的检索结果，我来为您解答：

## PUE 是什么？

PUE（Power Usage Effectiveness，电能使用效率）是衡量数据中心能效的核心指标。

  PUE = 数据中心总耗电量 ÷ IT设备耗电量

- PUE 越接近 1，能效越高
- 理论最小值为 1.0

## 关于国家相关标准

- 2026年起，北京对 PUE > 1.35 的存量数据中心征收差别电价
- "东数西算"八大枢纽节点新建数据中心 PUE 普遍要求 1.2-1.3
- 截至2025年底，全国超大型算力设施平均 PUE 已降至 1.34
```

![RAG知识库问答](docs/screenshots/02-rag-knowledge-qa.png)

### 示例 2：任务分析与报价

描述任务需求，Agent 自动解析参数并推荐模型方案：

```
👤 用户：帮我分类500条客户评论，预算5块钱

🤖 GreenConcierge：
（Pre-task 自动解析：任务类型=分类，数据量=500条，预算=5元）

为您推荐以下方案：

| 排名 | 模型 | 档位 | 价格 | 能耗 | 碳排 | 预计耗时 |
|------|------|------|------|------|------|---------|
| ⭐1 | Gemma3 1B | economy | ¥0.12 | 3.2 Wh | 1.5 g | ~2分钟 |
| 2 | Llama3.2 3B | balanced | ¥0.35 | 8.7 Wh | 4.1 g | ~5分钟 |
| 3 | Qwen2.5 7B | quality | ¥0.82 | 19.5 Wh | 9.2 g | ~12分钟 |

推荐 Gemma3 1B：分类任务对模型能力要求不高，1B 模型性价比最优，
500条评论预计花费不到0.2元，远低于您的5元预算。

确认下单吗？
```

### 示例 3：GreenFlex 离线自动拦截

当 GreenFlex 后端未启动时，Pre-task 层提前拦截并提示：

```
👤 用户：帮我分类500条客户评论

🤖 GreenConcierge：
⚠️ GreenFlex 后端未连接，请先启动服务。
请先解决上述问题后再试。
```

![GreenFlex离线拦截](docs/screenshots/03-greenflex-offline.png)

### 示例 4：GPU 功耗知识问答

```
👤 用户：H100 GPU的功耗是多少？

🤖 GreenConcierge：
## H100 GPU 功耗信息

### 推理基准测试
- H100 SXM5 平均功耗：520W（推理任务）

### 数据中心额定功耗
- 单卡 H100 SXM5：700W（额定）
- 8卡服务器：约 7.6 kW（含CPU/内存）
- 含 PUE=1.2：约 9.1 kW/服务器
```

### 示例 5：渐进式澄清

当用户输入模糊时，Agent 一次只问一个最关键的问题：

```
👤 用户：帮我处理一下数据

🤖 GreenConcierge：
好的！请问您需要对数据做什么类型的处理？
- 分类（如情感分析、标注）
- 提取（如抽取关键信息）
- 摘要（如总结长文本）
- 生成（如写文案、翻译）

👤 用户：分类

🤖 GreenConcierge：
明白，分类任务。请问大概有多少条数据？
```

### 示例 6：复用意图

```
👤 用户：帮我分类500条评论，预算5块
（...Agent 返回推荐方案...）

👤 用户：再跑一次

🤖 GreenConcierge：
（自动复用上一轮参数：分类、500条、预算5元，重新获取最新报价）
```

## MCP 接入

### 方式一：stdio 模式（本地客户端）

适用于 Claude Desktop、Cursor、Codex、豆包桌面端等。

1. 启动 MCP Server：

```bash
./run_mcp.sh
# 或
PYTHONPATH=src python3 -m greenconcierge.mcp_server
```

2. 在 MCP 客户端配置中添加（参考 `mcp_config.example.json`）：

```json
{
  "mcpServers": {
    "greenconcierge": {
      "command": "python3",
      "args": ["-m", "greenconcierge.mcp_server"],
      "cwd": "/path/to/greenconcierge",
      "env": {
        "PYTHONPATH": "src"
      }
    }
  }
}
```

### 方式二：SSE 模式（远程/手机端）

适用于豆包手机端等远程 MCP 客户端。

1. 启动服务（SSE 端点随 Web 服务一起启动）：

```bash
PYTHONPATH=src uvicorn greenconcierge.main:app --host 0.0.0.0 --port 8001
```

2. MCP 客户端配置（参考 `mcp_sse_config.example.json`）：

```json
{
  "mcpServers": {
    "greenconcierge": {
      "url": "http://你的服务器IP:8001/mcp/sse"
    }
  }
}
```

3. 如需公网访问，可用 ngrok 或 Cloudflare Tunnel 暴露：

```bash
ngrok http 8001
# 然后用 https://xxxx.ngrok.io/mcp/sse 作为 MCP URL
```

### MCP 工具列表

| 工具名 | 说明 | 参数 |
|--------|------|------|
| `chat` | 与绿色推理管家对话（核心工具，包含全部 Agent 能力） | `message`（必填）、`session_id` |
| `analyze_task` | 任务分析与报价快捷方式 | `prompt`（必填）、`task_type`、`item_count`、`budget_rmb`、`quality_requirement` |
| `list_models` | 列出 GreenFlex 平台可用模型 | 无 |
| `search_knowledge_base` | 检索能耗/碳排放知识库 | `query`（必填）、`top_k` |
| `get_energy_status` | 获取当前实时电价、电网碳强度 | 无 |

## HTTP API

### 对话接口

```bash
# 同步对话
curl -X POST http://127.0.0.1:8001/agent/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id": "user1", "message": "帮我分类100条评论，预算5块钱"}'

# 流式对话（SSE，实时展示工具调用过程）
curl -N -X POST http://127.0.0.1:8001/agent/chat/stream \
  -H "Content-Type: application/json" \
  -d '{"session_id": "user1", "message": "PUE是什么"}'
```

流式事件类型：

| type | 说明 |
|------|------|
| `thinking` | Agent 思考中 |
| `tool_call` | 正在调用工具（含 name 和 arguments） |
| `tool_result` | 工具返回结果（含 name 和 result） |
| `reply` | Agent 回复内容 |
| `error` | 错误信息 |
| `done` | 对话结束 |

### 其他接口

```bash
# 健康检查
curl http://127.0.0.1:8001/agent/health

# 重置会话
curl -X POST http://127.0.0.1:8001/agent/reset \
  -H "Content-Type: application/json" \
  -d '{"session_id": "user1"}'

# 列出活跃会话
curl http://127.0.0.1:8001/agent/sessions

# MCP SSE 健康检查
curl http://127.0.0.1:8001/mcp/health
```

![Swagger API文档](docs/screenshots/04-swagger-docs.png)

## 测试

### MCP Server 测试

```bash
# 测试 MCP stdio 协议（初始化、工具列表、5个场景对话）
PYTHONPATH=src python3 test_mcp.py

# 测试 MCP SSE 传输（需要先启动服务）
PYTHONPATH=src python3 test_mcp_sse.py
```

测试覆盖场景：

| 场景 | 测试内容 | 预期结果 |
|------|---------|---------|
| 场景1 | 知识库问答 — PUE 概念 | RAG 检索返回 PUE 定义和中国政策数据 |
| 场景2 | 任务分析 — 分类500条评论 | Pre-task 解析参数，返回推荐方案（需 GreenFlex） |
| 场景3 | 查看可用模型 | 返回模型列表（需 GreenFlex） |
| 场景4 | 知识库问答 — H100 功耗 | RAG 检索返回 520W/700W 功耗数据 |
| 场景5 | 实时能耗状态 | 返回电网碳强度（需 GreenFlex） |

### RAG 知识库测试

```bash
PYTHONPATH=src python3 -m greenconcierge.rag_engine
```

输出 5 个测试查询的检索结果。

## Agent 工具完整列表

| 工具 | 说明 | 需 GreenFlex |
|------|------|:---:|
| `analyze_task` | 分析任务，返回 Top3 推荐方案（价格/能耗/碳排/耗时） | 是 |
| `submit_order` | 提交推理订单（需用户确认） | 是 |
| `get_order_status` | 查询订单状态和结果 | 是 |
| `cancel_order` | 取消待执行订单 | 是 |
| `list_orders` | 列出历史订单 | 是 |
| `get_usage_stats` | 消费统计（总花费/能耗/碳排） | 是 |
| `list_models` | 列出所有可用模型及规格 | 是 |
| `preview_model` | 试跑单个模型 | 是 |
| `compare_models` | 同时试跑多个模型对比 | 是 |
| `get_energy_status` | 查询当前电网碳强度/电价 | 是 |
| `search_knowledge_base` | 检索能耗/碳排放知识库 | 否 |
| `set_preference` / `get_preference` | 用户偏好管理 | 否 |

## 项目结构

```
greenconcierge/
├── src/greenconcierge/
│   ├── main.py           # FastAPI 入口（HTTP API + Web 界面 + MCP SSE）
│   ├── agent.py          # Agent 核心（function calling 循环 + pre-task 路由）
│   ├── pre_task.py       # Pre-task 智能路由层（意图检测/参数解析/渐进式澄清）
│   ├── tools.py          # 12 个工具定义与实现
│   ├── mcp_server.py     # MCP Server 核心（stdio + 传输无关）
│   ├── mcp_sse.py        # MCP SSE 传输实现
│   ├── rag_engine.py     # RAG 知识库（jieba + TF-IDF + FAISS）
│   ├── memory.py         # 对话记忆（SQLite 持久化）
│   ├── preference.py     # 用户偏好存储
│   ├── llm.py            # LLM 客户端（OpenAI 兼容 / Ollama）
│   ├── config.py         # 配置管理
│   ├── schemas.py        # Pydantic 数据模型
│   └── static/
│       └── index.html    # 深色主题聊天 Web 界面
├── knowledge_base/       # 能耗/碳排放知识库（7 篇 Markdown）
├── data/                 # SQLite 数据库 + RAG 索引（运行时生成）
├── docs/screenshots/     # 运行截图
├── test_mcp.py           # MCP stdio 测试脚本
├── test_mcp_sse.py       # MCP SSE 测试脚本
├── run_mcp.sh            # MCP stdio 启动脚本
├── start_all.sh          # 一键启动 GreenFlex + GreenConcierge
├── mcp_config.example.json      # MCP stdio 配置模板
├── mcp_sse_config.example.json  # MCP SSE 配置模板
├── requirements.txt
├── .env.example
└── README.md
```

## 配置项

| 环境变量 | 默认值 | 说明 |
|---------|--------|------|
| `LLM_PROVIDER` | `ollama` | LLM 提供商：`openai` 或 `ollama` |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容 API 地址（DeepSeek 等） |
| `OPENAI_API_KEY` | - | API Key |
| `OPENAI_MODEL` | `gpt-4o-mini` | 模型名（DeepSeek 用 `deepseek-chat`） |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama 地址 |
| `OLLAMA_MODEL` | `qwen2.5:7b` | Ollama 模型 |
| `GREENFLEX_API_URL` | `http://127.0.0.1:8000` | GreenFlex 后端地址 |
| `AGENT_HOST` | `127.0.0.1` | 服务监听地址 |
| `AGENT_PORT` | `8001` | 服务端口 |
| `LLM_TEMPERATURE` | `0.3` | LLM 温度 |
| `LLM_MAX_TOKENS` | `1024` | LLM 最大输出 token |

## 技术栈

- **后端**：FastAPI + Uvicorn + Pydantic
- **Agent**：自研 function calling 循环（支持 DeepSeek / OpenAI / Ollama）
- **RAG**：jieba 分词 + TF-IDF + FAISS 向量检索
- **记忆**：SQLite 持久化
- **MCP**：JSON-RPC 2.0 over stdio / SSE
- **前端**：原生 HTML/CSS/JS（深色主题，SSE 流式渲染）

## License

MIT

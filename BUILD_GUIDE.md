# GreenConcierge 搭建指南

> GreenConcierge（绿色管家）是 GreenFlex 平台的对话式 AI 助手。
> 本文档是完整的搭建大纲，涵盖功能设计、架构、技术选型、模块设计和开发路线图。
> 最后更新：2026-08-14

---

## 一、项目概述

### 1.1 项目定位

GreenConcierge 是 GreenFlex 本地绿色推理平台的**智能对话入口**。用户用自然语言描述任务（"帮我分类 100 条评论，预算 5 块，今晚之前跑完"），agent 自动完成：

1. 理解任务意图和约束
2. 调用 GreenFlex 的推荐引擎获取方案
3. 用自然语言展示方案和推荐理由
4. 用户确认后下单
5. 追踪执行状态并返回结果

### 1.2 与 GreenFlex 的关系

```
┌─────────────────┐     HTTP/API      ┌─────────────────┐
│  GreenConcierge │ ───────────────→  │    GreenFlex    │
│  (对话层/Agent)  │ ←───────────────  │   (推理平台)     │
│                 │   JSON 响应        │                 │
│ - 自然语言理解   │                   │ - 模型目录       │
│ - 对话管理       │                   │ - 推荐引擎       │
│ - 工具调用       │                   │ - 订单执行       │
│ - 安全确认       │                   │ - 能耗计量       │
└─────────────────┘                   └─────────────────┘
     端口 8001                            端口 8000
```

- **GreenFlex** 负责"重活"：模型管理、推荐算法、任务执行、能耗计量、账单
- **GreenConcierge** 负责"对话"：把自然语言翻译成 API 调用，把 API 响应翻译成人话
- 两者通过 HTTP API 通信，可独立部署、独立迭代

### 1.3 核心价值

| 对用户 | 对系统 |
|--------|--------|
| 不用学 API，说话就能用 | 收集用户选择反馈，喂给 RL 路由器 |
| 主动解释推荐理由 | 自然语言入口降低使用门槛 |
| 记住偏好，越用越准 | 可扩展为多模态、多平台入口 |

---

## 二、功能设计

### 2.1 P1 功能清单（对话式推荐）

#### F1. 任务理解与推荐
- 用户用自然语言描述任务
- Agent 提取：任务内容、输出长度偏好、质量要求、预算、截止时间
- 调用 `POST /solutions` 获取自动推荐
- 展示 Top3 方案：模型名、档位、价格、能耗、碳排、预计耗时、推荐理由

#### F2. 下单确认流程
- Agent 展示方案后，必须询问用户是否确认
- 用户明确确认后才调用 `POST /orders`
- 代码层 + 提示词层双重保护，防止未授权下单
- 下单后返回订单 ID 和状态查询方式

#### F3. 订单状态查询
- 用户问"跑完了吗"、"订单怎么样了"
- Agent 调用 `GET /orders/{id}` 查询
- 返回：状态、已完成/总数、结果摘要、实际能耗

#### F4. 模型信息查询
- 用户问"有哪些模型"、"7B 模型有什么"
- 调用 `GET /models` 返回可用模型列表
- 支持按档位、参数量筛选

#### F5. 能耗与碳排查询
- 用户问"现在电多少"、"碳排多少"
- 调用 `GET /carbon-intensity/current`
- 返回当前电价、碳强度、可再生比例

#### F6. 模型试跑对比
- 用户想先试试模型效果
- 调用 `POST /previews` 用指定模型试跑
- 返回输出内容、token 数、延迟、实际能耗

#### F7. 多轮对话
- 支持上下文连续对话（"那第二个方案呢"、"换成 7B 试试"）
- 按 session_id 隔离不同用户
- 自动截断旧消息，防止上下文溢出

### 2.2 P2 功能规划（自主执行）

| 功能 | 说明 |
|------|------|
| 批量任务自动拆分 | 用户上传 CSV，agent 自动分析并提交批量订单 |
| 进度主动通知 | 任务完成后主动推送结果（WebSocket/SSE） |
| 异常重试 | 任务失败时自动重试或建议替代方案 |
| 多方案对比试跑 | 自动用 2-3 个模型试跑同一条任务，横向对比 |
| 用户偏好记忆 | 记住"我总是选最便宜的"、"代码任务要 quality" |
| 历史订单查询 | "我上周跑了什么"、"这个月花了多少" |

### 2.3 P3 功能规划（智能调度）

| 功能 | 说明 |
|------|------|
| 弹性时间优化 | 非紧急任务自动安排在低碳/低电价时段 |
| GPU 空闲调度 | 检测 GPU 空闲时自动执行排队任务 |
| 多目标权衡 | 根据用户偏好自动平衡价格/能耗/质量/速度 |
| 主动建议 | "现在碳强度低 30%，要不要现在跑？" |
| 多轮反馈学习 | 用户选择/拒绝数据持续优化推荐权重 |

### 2.4 典型对话场景

**场景 1：简单分类任务**
```
用户：帮我把这 100 条评论分个类，看是好评还是差评
Agent：[调用 analyze_task] 已分析：
  - 任务：文本分类（情感分析）
  - 复杂度：低
  - 推荐方案：
    1. Gemma 3 1B（经济档）— ¥0.01，能耗 0.18 Wh，碳排 0.09g，预计 12s
    2. Llama 3.2 1B（经济档）— ¥0.01，能耗 0.20 Wh
    3. Gemma 4 E2B（标准档）— ¥0.03，能耗 0.35 Wh
  推荐方案 1，分类任务用小模型足够，最省电。确认下单吗？
用户：可以
Agent：[调用 submit_order] 订单已提交！ID: ord_abc123
  预计 12 秒完成，您可以问我"订单怎么样了"查询进度。
```

**场景 2：代码生成带预算**
```
用户：用 Python 写一个快速排序，预算 1 块钱
Agent：[调用 analyze_task, budget=1] 已分析：
  - 任务：代码生成
  - 复杂度：中
  - 推荐方案：
    1. Qwen 2.5 7B（高质量档）— ¥0.08，能耗 0.80 Wh，预计 8s
    2. Mistral 7B（高质量档）— ¥0.07，能耗 0.75 Wh
    3. Gemma 4 E2B（标准档）— ¥0.03，能耗 0.35 Wh（代码质量风险中等）
  推荐方案 1，代码生成建议用 7B 模型保证质量，远低于您的预算。确认吗？
用户：先试试第三个
Agent：[调用 preview_model, gemma4-e2b] 试跑结果：
  输出：def quicksort(arr):...
  Token: 输入 45 / 输出 128，延迟 2.3s，能耗 0.32 Wh
  要下单用这个模型跑，还是换 7B？
```

**场景 3：状态查询**
```
用户：刚才那个订单跑完了吗
Agent：[调用 get_order_status, ord_abc123] 订单已完成！
  - 100 条全部成功
  - 总费用：¥0.01
  - 总能耗：0.18 Wh
  - 总碳排：0.09g
  结果可在 GreenFlex 订单页下载。
```

---

## 三、架构设计

### 3.1 整体架构

```
┌──────────────────────────────────────────────────────────┐
│                     GreenConcierge                        │
│                                                          │
│  ┌──────────┐   ┌──────────────┐   ┌──────────────────┐  │
│  │  API 层  │   │  Agent 核心   │   │    LLM 客户端     │  │
│  │ FastAPI  │──→│  对话循环     │──→│  OpenAI 兼容格式  │  │
│  │ :8001    │   │  工具调度     │   │  Ollama/DeepSeek │  │
│  └──────────┘   │  安全确认     │   └──────────────────┘  │
│                 └──────┬───────┘                          │
│                        │                                  │
│                 ┌──────┴───────┐   ┌──────────────────┐  │
│                 │   工具层      │   │    记忆层         │  │
│                 │ GreenFlex    │   │  对话历史         │  │
│                 │ API 封装     │   │  按 session 隔离  │  │
│                 └──────┬───────┘   └──────────────────┘  │
└────────────────────────┼─────────────────────────────────┘
                         │ HTTP
                         ▼
┌──────────────────────────────────────────────────────────┐
│                     GreenFlex :8000                       │
│  /solutions  /orders  /models  /previews  /carbon-intensity│
└──────────────────────────────────────────────────────────┘
```

### 3.2 模块职责

| 模块 | 文件 | 职责 |
|------|------|------|
| API 层 | `main.py` | FastAPI 应用，HTTP 端点，请求校验 |
| Agent 核心 | `agent.py` | function calling 循环，工具调度，下单确认保护 |
| LLM 客户端 | `llm.py` | 封装 OpenAI 兼容 API，支持 Ollama/云切换 |
| 工具层 | `tools.py` | GreenFlex API 封装为 function calling tools |
| 记忆层 | `memory.py` | 对话历史管理，按 session 隔离，自动截断 |
| 配置 | `config.py` | 环境变量加载，.env 支持 |
| 数据模型 | `schemas.py` | Pydantic 请求/响应模型 |

### 3.3 数据流（一次完整对话）

```
用户消息 "帮我分类100条评论"
    │
    ▼
[API 层] POST /agent/chat
    │
    ▼
[记忆层] 追加 user 消息，获取完整历史
    │
    ▼
[Agent 核心] 组装消息（system + history）→ 调用 LLM
    │
    ▼
[LLM] 返回 tool_call: analyze_task(prompt="分类100条评论...")
    │
    ▼
[Agent 核心] 执行工具 → [工具层] POST /solutions
    │                                    │
    │                                    ▼
    │                              [GreenFlex] 返回推荐
    │                                    │
    ▼                                    │
[Agent 核心] 追加 tool 结果 → 再次调用 LLM
    │
    ▼
[LLM] 返回文本回复（展示方案+询问确认）
    │
    ▼
[记忆层] 追加 assistant 消息
    │
    ▼
[API 层] 返回 JSON {reply: "..."}
```

### 3.4 关键设计决策

#### 决策 1：用 function calling 而非 ReAct
- **原因**：OpenAI 兼容的 function calling 是结构化的，LLM 返回 JSON 格式的工具调用，比 ReAct 的文本解析更可靠
- **好处**：参数自动校验，工具定义清晰，支持多工具并行调用
- **代价**：要求 LLM 支持 function calling（Qwen2.5-7B 以上、DeepSeek、豆包都支持）

#### 决策 2：OpenAI 兼容格式，不绑定特定厂商
- **原因**：Ollama、DeepSeek、豆包、OpenAI 都兼容 `/v1/chat/completions` 格式
- **好处**：改一行配置就能切换 LLM，不被厂商锁定
- **实现**：`llm.py` 只依赖 httpx，不依赖 openai SDK

#### 决策 3：Agent 不重写推荐逻辑
- **原因**：GreenFlex 已有成熟的推荐引擎（GreenRouter v2，3D 质量矩阵，7 维打分）
- **好处**：推荐逻辑集中在 GreenFlex，agent 只做自然语言翻译，不重复造轮子
- **原则**：Agent 是"薄"的对话层，业务逻辑在 GreenFlex

#### 决策 4：下单双重确认
- **提示词层**：系统提示词明确要求"下单前必须展示方案并获得确认"
- **代码层**：`_check_order_confirmed()` 检查用户消息是否包含确认意图
- **原因**：下单是有副作用的操作（消耗资源/产生费用），必须防止 LLM 幻觉导致误下单

---

## 四、技术选型

### 4.1 LLM 选择

| 方案 | 模型 | function calling | 成本 | 推荐场景 |
|------|------|-----------------|------|---------|
| **DeepSeek** | deepseek-chat | 强 | ~¥1/百万 token | **P1 首选**，便宜可靠 |
| 豆包 | doubao-pro | 强 | 有免费额度 | 豆包生态内 |
| Ollama 本地 | qwen2.5:7b | 中等 | 免费 | 离线演示，隐私场景 |
| Ollama 本地 | qwen2.5:14b | 较强 | 免费 | 本地效果更好（需 10GB 显存） |

**P1 建议用 DeepSeek**：function calling 准确率高，成本极低（一次对话约 0.001 元），快速验证流程。跑通后再接本地模型。

### 4.2 框架与依赖

| 依赖 | 版本 | 用途 | 为什么选 |
|------|------|------|---------|
| FastAPI | ≥0.115 | HTTP 框架 | 和 GreenFlex 一致，异步支持好 |
| httpx | ≥0.27 | HTTP 客户端 | 异步，同时调 LLM 和 GreenFlex |
| Pydantic | ≥2.0 | 数据校验 | 和 GreenFlex 一致 |
| python-dotenv | ≥1.0 | 配置管理 | 轻量，无额外依赖 |
| uvicorn | ≥0.30 | ASGI 服务器 | FastAPI 标配 |

**不引入的依赖**：
- 不引入 LangChain/LlamaIndex：P1 逻辑简单，原生 function calling 足够，重框架增加复杂度
- 不引入 openai SDK：直接用 httpx 调 OpenAI 兼容格式，减少依赖
- 不引入数据库：P1 对话记忆用内存，P2 再加 SQLite

### 4.3 存储方案

| 阶段 | 存储 | 存什么 |
|------|------|--------|
| P1 | 内存 | 对话历史（按 session_id） |
| P2 | SQLite | 对话持久化、用户偏好、反馈记录 |
| P3 | SQLite + Redis | 偏好缓存、任务队列 |

---

## 五、模块详细设计

### 5.1 LLM 客户端（`llm.py`）

#### 接口
```python
class LLMClient:
    async def chat(
        self,
        messages: list[dict],      # OpenAI 格式消息
        tools: list[dict] | None,  # function calling 工具定义
    ) -> LLMResponse:
        """返回 content（文本）或 tool_calls（工具调用）"""

    async def health_check(self) -> bool:
        """检查 LLM 服务是否可用"""
```

#### 配置切换逻辑
```python
if LLM_PROVIDER == "ollama":
    base_url = OLLAMA_BASE_URL    # http://127.0.0.1:11434
    model = OLLAMA_MODEL          # qwen2.5:7b
    api_key = "ollama"            # Ollama 不校验
else:
    base_url = OPENAI_BASE_URL    # https://api.deepseek.com/v1
    model = OPENAI_MODEL          # deepseek-chat
    api_key = OPENAI_API_KEY
```

#### 响应解析
- 从 `choices[0].message` 提取 `content` 和 `tool_calls`
- `tool_calls[].function.arguments` 是 JSON 字符串，需解析为 dict
- 解析失败时 arguments 为空 dict（不中断流程）

### 5.2 工具层（`tools.py`）

#### 工具注册机制
每个工具包含：
- `name`：工具名（LLM 调用时使用）
- `description`：工具描述（告诉 LLM 什么时候用）
- `parameters`：JSON Schema 参数定义
- `execute`：实际执行函数

#### 工具清单

##### 1. analyze_task
- **时机**：用户描述任务、询问推荐、需要报价
- **输入**：prompt（必填）、output_length、quality_requirement、budget_rmb、deadline_hours、task_type
- **输出**：检测到的任务类型、复杂度、token 估算、Top3 方案（含 quote_id）
- **对应 GreenFlex API**：`POST /solutions`

##### 2. submit_order
- **时机**：用户明确确认下单后
- **输入**：quote_id
- **输出**：订单 ID、状态
- **对应 GreenFlex API**：`POST /orders`
- **安全**：必须用户确认，代码层校验

##### 3. get_order_status
- **时机**：用户查询任务进度
- **输入**：order_id
- **输出**：状态、每条任务结果、总费用/能耗/碳排
- **对应 GreenFlex API**：`GET /orders/{id}`

##### 4. list_models
- **时机**：用户询问可用模型
- **输入**：无
- **输出**：模型列表（ID、名称、档位、参数量、上下文、速度）
- **对应 GreenFlex API**：`GET /models`

##### 5. get_energy_status
- **时机**：用户询问电价/碳排/绿色能源
- **输入**：无
- **输出**：当前碳强度、电价、可再生比例
- **对应 GreenFlex API**：`GET /carbon-intensity/current`

##### 6. preview_model
- **时机**：用户想试跑某个模型
- **输入**：model_id、prompt、max_output_tokens
- **输出**：模型输出、token 数、延迟、实际能耗
- **对应 GreenFlex API**：`POST /previews`

#### 工具结果精简
工具返回的 JSON 会进入 LLM 上下文，必须精简：
- analyze_task 只返回 Top3 方案的关键字段
- get_order_status 截断输出内容（前 200 字符）
- list_models 只返回 available=True 的模型
- 单条消息最大 4000 字符，超出截断

### 5.3 Agent 核心（`agent.py`）

#### 对话循环
```python
async def chat(session_id, message):
    memory.add("user", message)

    for _ in range(5):  # 最多 5 轮工具调用
        response = llm.chat(memory.get_messages(), tools=tool_defs)

        if not response.tool_calls:
            memory.add("assistant", response.content)
            return response.content

        for tool_call in response.tool_calls:
            # 下单确认检查
            if tool_call.name == "submit_order":
                if not confirmed:
                    return "请先确认方案..."

            # 执行工具
            result = tools.execute(tool_call.name, tool_call.arguments)
            memory.add("assistant", f"调用工具 {name}")
            memory.add("tool", result, tool_call_id=id)

    # 超过 5 轮，让 LLM 总结
    return llm.chat(messages).content
```

#### 下单确认逻辑
```python
def _check_order_confirmed(session_id, user_message, arguments):
    # 1. 检查是否有缓存的推荐方案
    # 2. 检查 quote_id 是否匹配
    # 3. 检查用户消息是否包含确认关键词
    #    （确认、就这个、下单、开始、执行、可以、确定...）
```

#### 推荐结果缓存
- analyze_task 返回后，缓存推荐方案的 quote_id
- 用户确认时校验 quote_id 匹配
- submit_order 成功后清除缓存

### 5.4 记忆层（`memory.py`）

#### 数据结构
```python
@dataclass
class Message:
    role: str          # system / user / assistant / tool
    content: str
    tool_call_id: str | None
    name: str | None
```

#### 管理策略
- 按 `session_id` 隔离（内存 dict）
- system prompt 始终在最前面
- 单条消息超过 4000 字符自动截断
- 超过 10 轮对话时，删除最早的消息（保留 tool 调用配对）
- P2 阶段迁移到 SQLite 持久化

### 5.5 API 层（`main.py`）

#### 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/agent/chat` | 发送消息，返回回复 |
| POST | `/agent/reset` | 重置会话 |
| GET | `/agent/health` | 健康检查（含 LLM 连通性） |
| GET | `/` | 服务信息 |
| GET | `/docs` | Swagger 文档 |

#### 请求/响应
```json
// POST /agent/chat
{"session_id": "user1", "message": "帮我分类评论"}

// 响应
{"session_id": "user1", "reply": "已为您分析..."}
```

### 5.6 配置（`config.py`）

所有配置通过环境变量，支持 `.env` 文件：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| LLM_PROVIDER | ollama | LLM 提供商：ollama/openai |
| OLLAMA_BASE_URL | http://127.0.0.1:11434 | Ollama 地址 |
| OLLAMA_MODEL | qwen2.5:7b | Ollama 模型 |
| OPENAI_BASE_URL | https://api.openai.com/v1 | OpenAI 兼容地址 |
| OPENAI_API_KEY | （空） | API Key |
| OPENAI_MODEL | gpt-4o-mini | 云模型名 |
| GREENFLEX_API_URL | http://127.0.0.1:8000 | GreenFlex 地址 |
| AGENT_HOST | 127.0.0.1 | 监听地址 |
| AGENT_PORT | 8001 | 监听端口 |

---

## 六、提示词设计

### 6.1 系统提示词要点

1. **角色定义**：GreenFlex 绿色推理管家
2. **职责清单**：理解任务、推荐方案、确认下单、查询状态
3. **安全规则**：下单前必须确认（加粗强调）
4. **输出规范**：中文、简洁、列表展示、包含能耗碳排
5. **对话流程**：分析→展示→确认→下单→告知

### 6.2 工具描述要点

工具描述直接影响 LLM 调用准确率：
- `analyze_task`：明确列出何时调用（"当用户描述任务、询问推荐、需要报价时"）
- `submit_order`：强调"调用前必须获得用户明确确认"，并列出确认关键词
- `get_order_status`：列出触发词（"跑完了吗"、"怎么样了"）
- 参数描述要具体（如 output_length 的三个选项含义）

### 6.3 P2 提示词优化方向

- 加入 few-shot 示例（正确的工具调用序列）
- 根据用户历史动态调整提示词（偏好注入）
- 复杂任务拆解的 chain-of-thought

---

## 七、安全设计

### 7.1 操作安全

| 操作 | 风险 | 保护措施 |
|------|------|---------|
| 下单 | 消耗资源/费用 | 双重确认（提示词+代码） |
| 取消订单 | 中断任务 | P2 加确认 |
| 删除内容 | 数据丢失 | P2 加确认 |
| 查询 | 无副作用 | 不需要确认 |

### 7.2 网络安全

- Agent 只监听 `127.0.0.1`，不暴露公网
- GreenFlex API 也只监听本地
- 云 API Key 通过 `.env` 配置，不硬编码、不提交 git
- `.env.example` 只放占位符

### 7.3 LLM 安全

- 工具结果长度限制，防止 prompt injection
- 系统提示词明确角色边界，不执行与 GreenFlex 无关的操作
- P2 加入输入过滤（防止恶意 prompt 注入）

---

## 八、测试方案

### 8.1 单元测试

| 测试项 | 方法 |
|--------|------|
| LLM 客户端 | mock httpx，验证请求格式和响应解析 |
| 工具层 | mock GreenFlex API，验证参数传递和结果精简 |
| 下单确认 | 测试各种确认/非确认表达 |
| 记忆截断 | 验证超长对话自动截断 |
| 配置加载 | 测试环境变量覆盖 |

### 8.2 集成测试

- 启动 GreenFlex + GreenConcierge
- 用 DeepSeek API 跑完整对话流程
- 验证：推荐→确认→下单→查询

### 8.3 评估指标

| 指标 | 目标 |
|------|------|
| 工具调用准确率 | >95%（正确选择工具和参数） |
| 下单确认拦截率 | 100%（未确认不得下单） |
| 平均对话轮数 | <3 轮完成推荐 |
| 用户满意度 | P2 通过反馈按钮收集 |

---

## 九、开发路线图

### P1：对话式推荐（当前）

- [x] 项目骨架（FastAPI + 配置）
- [x] LLM 客户端（OpenAI 兼容，Ollama/云切换）
- [x] 6 个工具封装
- [x] Agent 核心循环（function calling）
- [x] 下单双重确认
- [x] 对话记忆（按 session 隔离）
- [ ] **接 DeepSeek API 端到端测试**
- [ ] 提示词调优（few-shot、工具描述优化）
- [ ] 简单聊天测试页面（HTML）
- [ ] 单元测试

### P2：自主执行（当前 v0.3.0）

- [x] SQLite 持久化（对话历史、用户偏好）
- [x] 批量任务支持（item_count 参数）
- [x] SSE 流式输出（工具调用实时展示）
- [x] 异常重试和降级（网络异常友好提示）
- [x] 用户偏好学习（价格敏感/质量优先/能耗敏感）
- [x] 历史订单查询
- [x] 多模型试跑对比
- [x] 取消订单
- [x] 消费统计（总花费/能耗/碳排）
- [x] 聊天页面升级（深色主题+会话管理+工具可视化）

### P3：智能调度

- [ ] 弹性时间优化（低碳时段调度）
- [ ] GPU 空闲检测和自动执行
- [ ] 主动建议推送
- [ ] 反馈数据接入 RL 路由器
- [ ] 多用户支持和认证

---

## 十、文件清单

```
greenconcierge/
├── BUILD_GUIDE.md          # 本文档（搭建大纲）
├── README.md               # 使用说明
├── requirements.txt        # Python 依赖
├── .env / .env.example     # 配置
├── __init__.py             # 包版本
├── data/                   # 运行时数据（自动创建）
│   ├── conversations.db    # SQLite 对话历史
│   └── preferences.json    # 用户偏好
├── src/greenconcierge/
│   ├── __init__.py         # 版本号
│   ├── main.py             # FastAPI 入口（含 SSE 流式端点）
│   ├── config.py           # 配置
│   ├── llm.py              # LLM 客户端（OpenAI 兼容）
│   ├── tools.py            # GreenFlex 工具集（12个工具）
│   ├── agent.py            # Agent 核心循环（含 chat_stream 流式）
│   ├── memory.py           # 对话记忆（SQLite 持久化）
│   ├── preference.py       # 用户偏好存储（JSON）
│   ├── schemas.py          # API 模型
│   └── static/
│       └── index.html      # 聊天页面（深色主题+会话管理）
└── tests/                  # 测试（待写）
```

---

## 十一、快速启动（P1）

```bash
# 1. 安装依赖
cd greenconcierge
pip install -r requirements.txt

# 2. 配置 DeepSeek API
cp .env.example .env
# 编辑 .env:
#   LLM_PROVIDER=openai
#   OPENAI_BASE_URL=https://api.deepseek.com/v1
#   OPENAI_API_KEY=sk-xxx
#   OPENAI_MODEL=deepseek-chat

# 3. 启动 GreenFlex 后端（端口 8000）
cd ../greenflex/backend
uvicorn greenflex.api:app --host 127.0.0.1 --port 8000

# 4. 启动 GreenConcierge（端口 8001）
cd ../../greenconcierge
PYTHONPATH=src uvicorn greenconcierge.main:app --host 127.0.0.1 --port 8001 --reload

# 5. 测试
curl http://127.0.0.1:8001/agent/health
curl -X POST http://127.0.0.1:8001/agent/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id": "test", "message": "有哪些模型"}'

# 6. 浏览器打开聊天页面
# http://127.0.0.1:8001/
```

---

## 更新日志

### v0.3.0 (2026-08-14) — 流式输出 + SQLite 持久化 + 新工具 + 前端升级

> 本次升级是 GreenConcierge 从"能用"到"好用"的关键迭代，核心目标：**实时反馈**、**数据不丢**、**功能更全**、**界面更专业**。

---

#### 一、新增两个工具（tools.py）

**1. cancel_order — 取消订单**
- **搭建思路**：GreenFlex 后端已有 `POST /api/v1/orders/{order_id}/cancel` 端点，只需在 tools.py 中封装一层
- **实现步骤**：
  1. 在 `GreenFlexTools` 类中新增 `async def cancel_order(self, order_id: str)` 方法
  2. 调用 `self._post(f"/api/v1/orders/{order_id}/cancel", {})`
  3. 在 `get_tool_definitions()` 中添加工具定义，描述触发时机（"取消订单"、"不要了"、"停止任务"）
  4. 在 `execute()` 的 `tool_map` 中注册 `"cancel_order": self.cancel_order`
- **安全考虑**：取消订单是有副作用操作，提示词层要求"取消前需确认"，后续可加代码层校验

**2. get_usage_stats — 消费统计**
- **搭建思路**：GreenFlex 没有专门的统计端点，基于订单列表数据在 agent 侧聚合计算
- **实现步骤**：
  1. 调用 `GET /api/v1/orders?limit=100` 获取最近 100 条订单
  2. 遍历订单，累加 `total_price_rmb`、`total_energy_wh`、`total_carbon_g`
  3. 按状态计数：completed / running / failed
  4. 计算平均单价 = 总花费 / 订单数
  5. 返回结构化统计结果
- **为什么不调专门端点**：GreenFlex 后端暂无统计 API，agent 侧聚合更灵活，后续可迁移到后端
- **工具数量**：10 → **12 个**

---

#### 二、流式输出 SSE（agent.py + main.py）

**为什么需要流式**：
- 原 `chat()` 是同步阻塞，用户发消息后要等所有工具调用+LLM回复完成才看到结果
- 复杂任务可能调用 2-3 个工具，等待 10-30 秒，用户体验差
- 流式输出让用户实时看到"正在分析→正在调用工具→工具返回→生成回复"的全过程

**搭建步骤**：

**Step 1：agent.py 新增 `chat_stream()` 异步生成器**
```python
async def chat_stream(self, session_id: str, message: str):
    # yield 事件类型：
    #   thinking    — agent 正在调用 LLM
    #   tool_call   — 即将调用工具（含 name, arguments）
    #   tool_result — 工具返回结果（含 name, result，截断2000字符）
    #   reply       — 最终文本回复
    #   error       — 发生错误
    #   done        — 流程结束
```
- 核心逻辑：在原 `chat()` 的 for 循环中，每个关键节点 `yield` 一个事件
- 工具调用前 yield `tool_call`，工具返回后 yield `tool_result`
- LLM 返回文本后 yield `reply`，最后 yield `done`
- 原 `chat()` 方法改为内部复用 `chat_stream()`，提取 `reply` 事件返回（保持向后兼容）

**Step 2：main.py 新增 SSE 端点**
```python
@app.post("/agent/chat/stream")
async def chat_stream(req: ChatRequest):
    async def event_generator():
        async for event in _agent.chat_stream(req.session_id, req.message):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲
        },
    )
```
- 使用 FastAPI 的 `StreamingResponse`，媒体类型 `text/event-stream`
- 关键响应头：`X-Accel-Buffering: no` 防止反向代理缓冲 SSE
- 新增 `GET /agent/sessions` 端点，列出所有活跃会话 ID（供前端恢复历史会话）

**Step 3：前端 SSE 接收（index.html）**
- 使用 `fetch` + `ReadableStream` 读取 SSE 流（比 EventSource 更灵活，支持 POST）
- 按 `\n\n` 分割事件，解析 `data: ` 前缀后的 JSON
- 根据事件类型更新 UI：thinking→显示动画，tool_call→添加工具卡片，tool_result→更新卡片状态，reply→渲染文本

---

#### 三、对话历史 SQLite 持久化（memory.py）

**为什么需要持久化**：
- 原记忆层是纯内存 `defaultdict`，服务重启后所有对话历史丢失
- 用户偏好、会话上下文无法跨会话保留
- SQLite 是 Python 内置模块（`import sqlite3`），无需额外依赖

**搭建步骤**：

**Step 1：数据库设计**
- 路径：`data/conversations.db`（相对于项目根目录，即 `greenconcierge/data/conversations.db`）
- 表结构：
  ```sql
  CREATE TABLE IF NOT EXISTS messages (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      session_id TEXT NOT NULL,
      role TEXT NOT NULL,           -- user / assistant / tool / system
      content TEXT,
      tool_call_id TEXT,
      name TEXT,
      tool_calls_json TEXT,         -- 工具调用的 JSON 序列化
      timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
  );
  CREATE INDEX IF NOT EXISTS idx_session ON messages(session_id);
  ```

**Step 2：内存 + SQLite 双写策略**
- **读走内存**：`get_messages()` 直接从内存 dict 取，速度快
- **写同时落盘**：每次 `add()` / `add_raw()` 调用 `_persist()` 写入 SQLite
- **启动时加载**：`__init__` 中调用 `_init_db()` 建表 + `_load_from_db()` 把所有历史加载到内存
- **降级处理**：SQLite 初始化失败（如目录不可写）时自动降级为纯内存模式，打印警告，不中断服务

**Step 3：新增方法**
- `get_recent_summary(session_id)`：返回最近用户消息前 50 字符，用于会话列表标题
- `clear(session_id)`：同时删除内存和 SQLite 记录

**参数限制**：
- 单条消息最大 4000 字符，超出截断（防止 LLM 上下文溢出）
- 每会话最大 10 轮（20 条消息 + 4 条工具消息），超出删除最早的

---

#### 四、聊天页面全面升级（static/index.html）

**从 9KB 基础页面 → 功能完整的单页应用**

**1. 深色主题设计**
- CSS 变量定义配色体系：`--bg`、`--bg-secondary`、`--accent`（绿色 #4ade80）等
- 绿色主色调呼应"绿色推理"定位
- 自定义滚动条样式

**2. 侧边栏会话管理**
- 新建对话按钮（绿色描边样式）
- 会话列表按创建时间倒序，显示会话标题（首条消息前 20 字符）
- 当前会话高亮
- 底部健康状态指示器：LLM 在线（绿点）/ 未连接（黄点）/ 服务离线（红点），每 30 秒刷新
- 移动端侧边栏抽屉式，汉堡菜单按钮切换

**3. SSE 流式渲染**
- "思考中..."三点跳动动画（CSS @keyframes bounce）
- 工具调用卡片实时出现：执行中（蓝色标签）→ 完成（绿色标签）
- 完成后工具卡片默认折叠，点击展开查看参数和结果详情

**4. 工具调用可视化**
- 每个工具调用显示为可折叠卡片
- 工具名中文映射（TOOL_NAMES 字典）：analyze_task=分析任务, submit_order=提交订单, get_usage_stats=消费统计 等
- 显示工具参数（JSON 格式化）和返回结果（截断显示）
- 等宽字体展示，专业感强

**5. Markdown 渲染**
- 使用 marked.js CDN（`https://cdn.jsdelivr.net/npm/marked/marked.min.js`）
- 支持表格、代码块、列表、粗体等完整 Markdown 语法
- 代码块深色背景，等宽字体

**6. 欢迎页 + 快捷指令**
- 首次进入显示欢迎页，4 个功能卡片快捷入口（文本分类、代码生成、查看模型、消费统计）
- 输入框上方快捷指令栏：分类任务、模型对比、能耗查询、我的偏好

**7. 本地存储**
- 会话列表和当前会话 ID 存 localStorage（`gc_sessions`、`gc_session`）
- 刷新页面后恢复会话列表和当前对话
- 启动时调用 `/agent/sessions` 拉取后端历史会话 ID 合并到本地

**8. 交互细节**
- 输入框自动高度调整（最高 120px）
- Enter 发送，Shift+Enter 换行
- 发送中禁用按钮，防止重复提交
- 消息气泡圆角设计，用户消息右对齐，AI 消息左对齐

---

#### 五、增强错误处理和降级（tools.py）

**问题**：原 `_post()` / `_get()` 只处理 HTTP 状态码错误，网络连接失败（GreenFlex 未启动）时会抛出 `httpx.ConnectError` 异常，导致 agent 流程中断

**解决方案**：在 `_post()` / `_get()` 中增加 try-except，捕获三类异常：
- `httpx.ConnectError` → 返回 `{"error": "连接失败", "detail": "无法连接到 GreenFlex 后端..."}`
- `httpx.TimeoutException` → 返回 `{"error": "请求超时", "detail": "..."}`
- `Exception`（兜底）→ 返回 `{"error": "请求异常", "detail": str(e)[:500]}`

**效果**：GreenFlex 不可用时，agent 收到结构化错误信息，用自然语言告诉用户"后端服务未启动，请检查 GreenFlex 是否在运行"，而不是抛出 500 错误

---

#### 六、系统提示词优化（agent.py）

- 新增"取消订单也需确认"规则
- 新增"工具使用说明"章节，逐一说明 12 个工具的触发时机
- 职责清单新增：取消订单、消费统计
- 提示词结构：你的职责 / 重要规则 / 工具使用说明 / 典型对话流程

---

#### 七、版本与文件变更

**版本号**：v0.2.0 → **v0.3.0**

**修改文件**：
| 文件 | 变更 |
|------|------|
| `tools.py` | 新增 cancel_order、get_usage_stats 方法+工具定义+注册；增强 _post/_get 错误处理 |
| `agent.py` | 重写：新增 chat_stream 流式方法；chat() 改为复用流式；优化 SYSTEM_PROMPT |
| `main.py` | 新增 /agent/chat/stream 流式端点；新增 /agent/sessions 会话列表端点 |
| `memory.py` | 重写：新增 SQLite 持久化（_init_db, _load_from_db, _persist）；新增 get_recent_summary |
| `static/index.html` | 完全重写：深色主题+侧边栏+SSE流式+工具可视化+Markdown+响应式 |
| `__init__.py` | 版本号 0.2.0 → 0.3.0 |

**新增运行时目录**：
- `data/` — 存放 conversations.db 和 preferences.json（首次运行自动创建）

**依赖变更**：无新增（SQLite 是 Python 内置模块）

---

### v0.2.0 (2026-08-14) — P2 功能 + 聊天页面

**新增功能：**
- 🎨 **聊天测试页面**：访问 `http://127.0.0.1:8001/` 即可在浏览器中对话，支持快捷指令、Markdown 渲染、会话管理
- 🧠 **用户偏好记忆**：`set_preference` / `get_preference` 工具，记住默认预算、质量要求、模式偏好，下次对话自动生效
- 📋 **历史订单查询**：`list_orders` 工具，查看历史订单列表，支持按状态筛选
- ⚖️ **多方案对比试跑**：`compare_models` 工具，同时试跑多个模型，对比输出效果和能耗
- 🔄 **异常重试机制**：工具调用失败时自动重试最多 3 次
- 📦 **批量任务支持**：`analyze_task` 新增 `item_count` 参数，支持"100条评论"这类批量任务

**工具数量：** 6 → 10 个

**新增文件：**
- `src/greenconcierge/preference.py` — 用户偏好存储（JSON 持久化）
- `src/greenconcierge/static/index.html` — 聊天测试页面

---

*本文档是 GreenConcierge 的搭建纲领，开发过程中持续更新。*

"""GreenFlex Agent 核心 — function calling 循环 + 下单确认保护。

P1 流程：
1. 用户发消息 → LLM 判断是否需要调用工具
2. 需要工具 → 执行工具 → 结果返回 LLM → 继续判断
3. 不需要工具 → 直接回复
4. 下单保护：submit_order 前必须用户明确确认
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from .config import settings
from .llm import LLMClient
from .memory import ConversationMemory, Message
from .tools import GreenFlexTools

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是 GreenFlex 绿色推理管家，帮助用户在本地模型平台上选择合适的模型、获取报价并提交推理任务。

## 你的职责
1. 理解用户的任务需求（分类、抽取、摘要、分析、生成、代码等）
2. 调用 analyze_task 获取推荐方案（含价格、能耗、碳排、预计耗时）
3. 用简洁的中文向用户展示方案，说明推荐理由
4. 用户确认后调用 submit_order 下单
5. 帮助查询订单状态、对比模型、查看能耗信息

## 重要规则
- **下单前必须确认**：调用 submit_order 前，必须先向用户展示推荐方案（模型、价格、能耗、碳排），并收到用户明确确认（如"确认"、"就这个"、"开始吧"）。禁止未经确认直接下单。
- **主动解释推荐理由**：告诉用户为什么推荐这个模型（如"价格最低"、"能耗最低"、"代码任务需要更大模型"）。
- **关注绿色指标**：GreenFlex 的特色是能耗和碳排透明，展示方案时包含这些信息。
- **价格单位**：工具返回的价格单位是元，能耗是 Wh，碳排是 g CO2。
- **信息不足时追问**：如果用户没说清任务内容、预算或时间要求，主动询问。
- **简洁回复**：不要长篇大论，用列表或表格清晰展示关键信息。
- **记住用户偏好**：用户表达的偏好（如"我以后都要高质量"、"默认预算10块"）用 set_preference 保存，下次自动生效。用户问"我的偏好"时用 get_preference 查看。

## 典型对话流程
1. 用户描述任务 → 调用 analyze_task
2. 展示 Top3 方案，说明推荐理由，询问是否下单
3. 用户确认 → 调用 submit_order
4. 告知订单已提交，用户可随时查询状态
"""

# 用户确认下单的关键词
_CONFIRM_KEYWORDS = re.compile(
    r"确认|就这个|就选|下单|开始|执行|没问题|可以|确定|go|yes|ok",
    re.IGNORECASE,
)


class GreenFlexAgent:
    """GreenFlex 智能体。"""

    def __init__(self) -> None:
        self.llm = LLMClient()
        self.tools = GreenFlexTools()
        self.memory = ConversationMemory(SYSTEM_PROMPT)
        self._tool_defs = self.tools.get_tool_definitions()
        # 待确认的订单：session_id -> {quote_id, option_info}
        self._pending_orders: dict[str, dict[str, Any]] = {}

    async def chat(self, session_id: str, message: str) -> str:
        """处理用户消息，返回 agent 回复。"""
        # 设置当前会话 ID（偏好存储用）
        self.tools.current_session_id = session_id
        # 记录用户消息
        self.memory.add(session_id, "user", message)

        # function calling 循环（最多 5 轮工具调用）
        for _ in range(5):
            messages = self.memory.get_messages(session_id)
            response = await self.llm.chat(messages, tools=self._tool_defs)

            if not response.tool_calls:
                # LLM 直接回复
                reply = response.content or "（无回复）"
                self.memory.add(session_id, "assistant", reply)
                return reply

            # 构造 OpenAI 格式的 assistant tool_calls 消息
            tool_calls_raw = []
            for tc in response.tool_calls:
                tool_calls_raw.append({
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                })

            # 记录 assistant 的工具调用消息（必须包含 tool_calls，不能只存文本）
            self.memory.add_raw(
                session_id,
                Message(role="assistant", content=response.content, tool_calls=tool_calls_raw),
            )

            # 执行每个工具调用
            for tc in response.tool_calls:
                # 下单确认保护
                if tc.name == "submit_order":
                    if not self._check_order_confirmed(session_id, message, tc.arguments):
                        reply = (
                            "请先确认您要下单的方案。"
                            "我已为您推荐了模型和报价，请确认后我再提交订单。"
                        )
                        self.memory.add(session_id, "assistant", reply)
                        return reply

                # 执行工具（带重试，最多 3 次）
                exec_args = dict(tc.arguments)
                # analyze_task 用用户偏好补全缺失参数
                if tc.name == "analyze_task":
                    exec_args = self.tools.preferences.fill_analyze_params(
                        session_id, exec_args
                    )

                result = ""
                for attempt in range(3):
                    result = await self.tools.execute(tc.name, exec_args)
                    # 检查是否有错误
                    try:
                        result_data = json.loads(result)
                        if "error" not in result_data:
                            break
                        if attempt < 2:
                            logger.warning("工具 %s 第 %d 次失败，重试中: %s",
                                           tc.name, attempt + 1, result_data.get("error"))
                            continue
                    except json.JSONDecodeError:
                        break

                # 记录工具结果（必须关联 tool_call_id）
                self.memory.add(
                    session_id, "tool", result,
                    tool_call_id=tc.id, name=tc.name,
                )

                # 如果是 analyze_task，缓存推荐结果供确认使用
                if tc.name == "analyze_task":
                    self._cache_recommendation(session_id, result)

                # 如果是 submit_order，清除待确认状态
                if tc.name == "submit_order":
                    self._pending_orders.pop(session_id, None)

        # 超过工具调用轮数，让 LLM 总结
        messages = self.memory.get_messages(session_id)
        response = await self.llm.chat(messages)
        reply = response.content or "处理完成，但回复生成失败。"
        self.memory.add(session_id, "assistant", reply)
        return reply

    def _check_order_confirmed(
        self, session_id: str, user_message: str, arguments: dict[str, Any]
    ) -> bool:
        """检查用户是否确认下单。"""
        pending = self._pending_orders.get(session_id)
        if not pending:
            return bool(_CONFIRM_KEYWORDS.search(user_message))

        quote_id = arguments.get("quote_id", "")
        if quote_id and quote_id != pending.get("quote_id"):
            return False

        return bool(_CONFIRM_KEYWORDS.search(user_message))

    def _cache_recommendation(self, session_id: str, result_json: str) -> None:
        """缓存推荐结果，用于下单确认校验。"""
        try:
            result = json.loads(result_json)
            options = result.get("options", [])
            recommended = next(
                (o for o in options if o.get("is_recommended")),
                options[0] if options else None,
            )
            if recommended:
                self._pending_orders[session_id] = {
                    "quote_id": recommended.get("quote_id"),
                    "model": recommended.get("model_name"),
                    "price": recommended.get("price_rmb"),
                }
        except (json.JSONDecodeError, IndexError, KeyError):
            pass

    def reset(self, session_id: str) -> None:
        """重置会话。"""
        self.memory.clear(session_id)
        self._pending_orders.pop(session_id, None)

"""GreenFlex Agent 核心 — function calling 循环 + Pre-task 层 + 下单确认保护 + 流式输出。

流程：
1. 用户发消息 → Pre-task 智能路由（不调 LLM）
   - 简单问候/跳过意图 → 直接走 LLM
   - 复用意图（"再跑一次"）→ 自动复用上一轮参数
   - 模糊输入 → 渐进式澄清（一次问 1 个问题）
   - 知识问答 → 自动 RAG 检索注入
   - 正常任务 → 自动分析，结果注入上下文，LLM 决策
   - GreenFlex 不在线 → 提前拦截提示
2. LLM 判断是否需要调用工具
3. 需要工具 → 执行工具 → 结果返回 LLM → 继续判断
4. 不需要工具 → 直接回复
5. 下单保护：submit_order 前必须用户明确确认
6. 执行中回溯：工具失败时可以回头澄清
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
from .pre_task import (
    PreTaskOrchestrator,
    EnhancedTask,
    ClarityLevel,
    PreTaskMode,
    ClarificationState,
    PromptPreflight,
)

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是 GreenFlex 绿色推理管家，帮助用户在本地模型平台上选择合适的模型、获取报价并提交推理任务。

## 你的职责
1. 理解用户的任务需求（分类、抽取、摘要、分析、生成、代码等）
2. 调用 analyze_task 获取推荐方案（含价格、能耗、碳排、预计耗时）
3. 用简洁的中文向用户展示方案，说明推荐理由
4. 用户确认后调用 submit_order 下单
5. 帮助查询订单状态、对比模型、查看能耗信息、取消订单、查看消费统计
6. 回答能耗/碳排放领域的知识问题

## Pre-task 能力（你可控）
系统会自动对用户消息做 pre-task 分析，你会看到 [Pre-task 分析结果]，包含：
- 任务类型和已解析参数（如 item_count、budget_rmb）
- 质量评分和置信度
- 相关能力推荐（模型、平台功能、知识库）
- 风险提示和注意事项

你可以：
- **直接使用**已解析的参数调用 analyze_task，不用再问用户
- **主动提及**推荐的能力（如"这个任务建议用代码专用模型"）
- **追问补充**：如果 pre-task 置信度低或缺少关键信息，你可以继续追问
- **跳过澄清**：如果用户说"直接做"，直接执行不要犹豫
- **执行中回溯**：如果工具返回错误或结果不理想，可以回头向用户澄清
- **知识问答**：如果系统已注入 RAG 检索结果，直接基于结果回答，不要自己编造

## 重要规则
- **下单前必须确认**：调用 submit_order 前，必须先向用户展示推荐方案，并收到用户明确确认。
- **取消订单也需确认**：调用 cancel_order 前需确认。
- **主动解释推荐理由**：告诉用户为什么推荐这个模型。
- **关注绿色指标**：展示方案时包含能耗和碳排信息。
- **价格单位**：元，能耗 Wh，碳排 g CO2。
- **简洁回复**：用列表或表格清晰展示关键信息。
- **记住用户偏好**：用 set_preference 保存，get_preference 查看。
- **主动推荐能力**：当 pre-task 提示了相关能力，主动向用户说明。

## 工具使用说明
- analyze_task：用户描述任务、要报价、要推荐时调用，优先使用 pre-task 已解析的参数
- submit_order：用户明确确认后才调用
- get_order_status：用户问订单状态时调用
- cancel_order：用户要取消订单时调用
- get_usage_stats：用户问消费统计时调用
- list_models：用户问有哪些模型时调用
- get_energy_status：用户问实时电价/碳排时调用
- preview_model：用户想试跑单个模型时调用
- compare_models：用户想对比多个模型时调用
- list_orders：用户问历史订单时调用
- set_preference / get_preference：管理用户偏好
- search_knowledge_base：用户问能耗/碳排放概念、公式、标准、GPU功耗等知识类问题时调用
"""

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
        self._pending_orders: dict[str, dict[str, Any]] = {}
        self.pre_task = PreTaskOrchestrator()
        self._pending_clarifications: dict[str, EnhancedTask] = {}
        # 记录最近一次 analyze_task 的参数，供"再跑一次"复用
        self._last_task_params: dict[str, dict[str, Any]] = {}
        # GreenFlex 健康检查缓存（30秒TTL）
        self._health_cache: tuple[bool, float] | None = None
        self._health_ttl = 30.0

    async def chat(self, session_id: str, message: str) -> str:
        reply = ""
        async for event in self.chat_stream(session_id, message):
            if event["type"] == "reply":
                reply = event["content"]
        return reply

    async def chat_stream(self, session_id: str, message: str):
        """流式处理。"""
        self.tools.current_session_id = session_id
        self.memory.add(session_id, "user", message)
        logger.info("chat_start session=%s msg_len=%d", session_id, len(message))

        try:
            # ---- Pre-task 智能路由 ----
            greenflex_online = await self._check_greenflex_health()
            route_result = self._route_pre_task(session_id, message, greenflex_online=greenflex_online)
            logger.info("pre_task_route session=%s result=%s greenflex_online=%s", session_id, route_result, greenflex_online)

            if route_result == "clarify":
                pending = self._pending_clarifications[session_id]
                reply = self.pre_task.format_clarification_message(pending)
                self.memory.add(session_id, "assistant", reply)
                yield {"type": "reply", "content": reply}
                yield {"type": "done"}
                return

            if route_result == "blocked":
                # GreenFlex 不在线等 blocker，提前提示
                pending = self._pending_clarifications.get(session_id)
                if pending and pending.precheck.blockers:
                    reply = "⚠️ " + "；".join(pending.precheck.blockers) + "\n\n请先解决上述问题后再试。"
                else:
                    reply = "服务暂时不可用，请稍后再试。"
                self.memory.add(session_id, "assistant", reply)
                yield {"type": "reply", "content": reply}
                yield {"type": "done"}
                return

            if route_result == "skip":
                pass
            else:
                # proceed / reused / rag_injected
                clarified = self._pending_clarifications.get(session_id)
                if clarified and not clarified.needs_clarification:
                    context_hint = self.pre_task.build_context_hint(clarified)
                    self.memory.add(session_id, "system", context_hint)
                    clarified.clarification_state = ClarificationState.SATISFIED

                # 修复3：知识问答自动 RAG 检索注入
                if clarified and clarified.task_type == "knowledge_qa":
                    rag_result = await self._auto_rag_search(session_id, message)
                    if rag_result:
                        self.memory.add(session_id, "system", rag_result)

            # ---- 正常 function calling 循环 ----
            for _ in range(5):
                yield {"type": "thinking"}
                messages = self.memory.get_messages(session_id)
                response = await self.llm.chat(messages, tools=self._tool_defs)

                if not response.tool_calls:
                    reply = response.content or "（无回复）"
                    self.memory.add(session_id, "assistant", reply)
                    yield {"type": "reply", "content": reply}
                    yield {"type": "done"}
                    return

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
                self.memory.add_raw(
                    session_id,
                    Message(role="assistant", content=response.content, tool_calls=tool_calls_raw),
                )

                for tc in response.tool_calls:
                    yield {"type": "tool_call", "name": tc.name, "arguments": tc.arguments}

                    if tc.name == "submit_order":
                        if not self._check_order_confirmed(session_id, message, tc.arguments):
                            reply = "请先确认您要下单的方案。我已为您推荐了模型和报价，请确认后我再提交订单。"
                            self.memory.add(session_id, "assistant", reply)
                            yield {"type": "reply", "content": reply}
                            yield {"type": "done"}
                            return

                    exec_args = dict(tc.arguments)
                    # 通用参数注入：根据工具类型注入 pre-task 解析的参数
                    exec_args = self._inject_pretask_params(session_id, tc.name, exec_args)

                    if tc.name == "analyze_task":
                        exec_args = self.tools.preferences.fill_analyze_params(session_id, exec_args)
                        # 记录参数供"再跑一次"复用
                        self._last_task_params[session_id] = dict(exec_args)

                    result = ""
                    tool_failed = False
                    import time
                    tool_start = time.time()
                    for attempt in range(3):
                        result = await self.tools.execute(tc.name, exec_args)
                        try:
                            result_data = json.loads(result)
                            if "error" not in result_data:
                                break
                            tool_failed = True
                            if attempt < 2:
                                logger.warning("工具 %s 第 %d 次失败，重试中", tc.name, attempt + 1)
                                continue
                        except json.JSONDecodeError:
                            break
                    tool_elapsed = time.time() - tool_start
                    logger.info("tool_call session=%s tool=%s elapsed=%.2fs failed=%s", session_id, tc.name, tool_elapsed, tool_failed)

                    yield {"type": "tool_result", "name": tc.name, "result": result[:2000]}
                    self.memory.add(
                        session_id, "tool", result,
                        tool_call_id=tc.id, name=tc.name,
                    )

                    if tc.name == "analyze_task":
                        self._cache_recommendation(session_id, result)
                    if tc.name == "submit_order":
                        self._pending_orders.pop(session_id, None)
                        # P2-2：下单后自动验证订单状态
                        if not tool_failed:
                            verify_result = await self._verify_order(session_id, result)
                            if verify_result:
                                self.memory.add(session_id, "system", verify_result)

                    if tool_failed and tc.name == "analyze_task":
                        clarified = self._pending_clarifications.get(session_id)
                        if clarified and clarified.confidence < 0.7:
                            hint = (
                                "[系统提示] analyze_task 返回错误，可能是任务参数不够明确。"
                                "请根据错误信息向用户追问，不要直接重试。"
                            )
                            self.memory.add(session_id, "system", hint)

            yield {"type": "thinking"}
            messages = self.memory.get_messages(session_id)
            response = await self.llm.chat(messages)
            reply = response.content or "处理完成，但回复生成失败。"
            self.memory.add(session_id, "assistant", reply)
            yield {"type": "reply", "content": reply}
            yield {"type": "done"}

        except Exception as e:
            logger.exception("流式对话异常")
            yield {"type": "error", "message": str(e)}
            yield {"type": "done"}

    def _route_pre_task(self, session_id: str, message: str, greenflex_online: bool = True) -> str:
        """Pre-task 智能路由。

        Returns:
            "clarify": 需要澄清
            "skip": 跳过 pre-task
            "proceed": 分析完成
            "reused": 复用上一轮参数
            "blocked": 有 blocker，提前拦截
        """
        # 检查是否在回答上一轮的澄清问题
        pending = self._pending_clarifications.get(session_id)
        if pending and pending.clarification_state == ClarificationState.ASKING:
            # 修复2：检测话题切换——如果用户回答不像澄清回答，交给 LLM 处理
            if self._is_topic_switch(message, pending):
                pending.clarification_state = ClarificationState.SATISFIED
                pending.needs_clarification = False
                return "proceed"

            merged = self.pre_task.continue_clarification(pending, message)
            self._pending_clarifications[session_id] = merged

            if merged.needs_clarification:
                return "clarify"
            else:
                pref = self.tools.preferences.get(session_id)
                pref_dict = pref.to_dict() if hasattr(pref, 'to_dict') else {}
                enhanced, merged_params = self.pre_task.enhancer.enhance(
                    merged.original_message,
                    merged.parsed_params,
                    merged.task_type,
                    pref_dict,
                )
                merged.enhanced_prompt = enhanced
                merged.parsed_params = merged_params
                return "proceed"

        # 简单问候/感谢 → 跳过
        if self.pre_task.preflight.should_skip_pretask(message):
            return "skip"

        # 检测跳过意图
        detected_mode = self.pre_task.preflight.detect_mode(message)
        if detected_mode == PreTaskMode.SKIP:
            return "skip"

        # 修复1：复用意图——"再跑一次"自动复用上一轮参数
        if self.pre_task.preflight.is_reuse_intent(message):
            last_params = self._last_task_params.get(session_id)
            if last_params:
                # 复用上一轮参数，构造一个新的 EnhancedTask
                pref = self.tools.preferences.get(session_id)
                pref_dict = pref.to_dict() if hasattr(pref, 'to_dict') else {}
                # 用原始消息（上一轮的）做分析
                original_msg = last_params.get("task_description", message)
                task = self.pre_task.analyze(
                    original_msg,
                    user_preference=pref_dict,
                    mode=PreTaskMode.AUTO,
                    existing_params=last_params,
                    greenflex_online=greenflex_online,
                )
                task.original_message = message  # 显示为当前消息
                task.confidence = 0.9  # 复用意图置信度高
                task.needs_clarification = False
                task.clarity = ClarityLevel.CLEAR
                task.clarification_state = ClarificationState.SATISFIED
                self._pending_clarifications[session_id] = task
                return "reused"

        # 正常 pre-task 分析
        pref = self.tools.preferences.get(session_id)
        pref_dict = pref.to_dict() if hasattr(pref, 'to_dict') else {}

        existing_params = {}
        if pending and pending.clarification_state == ClarificationState.SATISFIED:
            existing_params = pending.confirmed_params

        task = self.pre_task.analyze(
            message,
            user_preference=pref_dict,
            mode=detected_mode,
            existing_params=existing_params if existing_params else None,
            greenflex_online=greenflex_online,
        )
        self._pending_clarifications[session_id] = task

        # 修复4：有 blocker 时提前拦截（知识问答不需要 GreenFlex，放行）
        if task.precheck.blockers and task.task_type != "knowledge_qa":
            return "blocked"

        if task.needs_clarification:
            return "clarify"

        return "proceed"

    def _is_topic_switch(self, message: str, pending: EnhancedTask) -> bool:
        """检测用户是否在澄清过程中切换了话题。"""
        msg_lower = message.lower().strip()
        # 如果用户回答包含知识问答关键词，可能是切换话题
        knowledge_keywords = ["是什么", "什么是", "怎么算", "为什么", "如何", "解释", "pue", "碳排", "能耗"]
        for kw in knowledge_keywords:
            if kw in msg_lower:
                return True
        # 如果用户回答包含工具操作关键词
        tool_keywords = ["查一下", "看看", "列表", "有哪些", "状态", "订单"]
        for kw in tool_keywords:
            if kw in msg_lower and len(msg_lower) < 20:
                return True
        return False

    async def _auto_rag_search(self, session_id: str, message: str) -> str:
        """自动 RAG 检索，返回注入上下文的文本。"""
        try:
            result = await self.tools.execute("search_knowledge_base", {"query": message, "top_k": 3})
            result_data = json.loads(result)
            if "error" in result_data:
                return ""
            fragments = result_data.get("results", [])
            if not fragments:
                return ""
            lines = ["[RAG 自动检索结果] 以下是知识库中相关的内容，请基于这些内容回答用户问题："]
            for i, frag in enumerate(fragments[:3], 1):
                content = frag.get("content", "")[:500]
                source = frag.get("source", "")
                lines.append(f"\n{i}. [{source}]\n{content}")
            lines.append("\n请基于以上检索结果回答，不要编造检索结果中没有的信息。")
            return "\n".join(lines)
        except Exception as e:
            logger.warning("自动 RAG 检索失败: %s", e)
            return ""

    async def _verify_order(self, session_id: str, submit_result: str) -> str:
        """下单后自动验证订单状态。"""
        try:
            data = json.loads(submit_result)
            order_id = data.get("order_id") or data.get("id")
            if not order_id:
                return ""
            # 自动查询订单状态
            status_result = await self.tools.execute("get_order_status", {"order_id": order_id})
            status_data = json.loads(status_result)
            if "error" in status_data:
                return f"[订单验证] 订单 {order_id} 已提交，但查询状态失败：{status_data.get('detail', '未知错误')}"
            status = status_data.get("status", "unknown")
            model = status_data.get("model_name", "")
            return f"[订单验证] 订单 {order_id} 已确认，当前状态：{status}，模型：{model}。请告知用户订单已成功提交。"
        except Exception as e:
            logger.warning("订单验证失败: %s", e)
            return ""

    async def _check_greenflex_health(self) -> bool:
        """检查 GreenFlex 后端是否在线，带 30 秒缓存。"""
        import time
        now = time.time()
        if self._health_cache is not None:
            cached_status, cached_time = self._health_cache
            if now - cached_time < self._health_ttl:
                return cached_status
        # 缓存过期，重新检查
        try:
            online = await self.tools.check_health()
        except Exception:
            online = False
        self._health_cache = (online, now)
        logger.info("health_check online=%s cached=False", online)
        return online

    def _inject_pretask_params(
        self, session_id: str, tool_name: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """根据工具类型注入 pre-task 解析的参数。"""
        clarified = self._pending_clarifications.get(session_id)
        if not clarified or not clarified.parsed_params:
            return args

        params = clarified.parsed_params
        # 各工具可注入的参数白名单
        inject_map = {
            "analyze_task": ["task_type", "item_count", "budget_rmb", "quality_requirement", "output_length"],
            "preview_model": ["task_type", "quality_requirement"],
            "compare_models": ["task_type", "budget_rmb", "quality_requirement"],
            "submit_order": ["item_count"],
        }
        allowed = inject_map.get(tool_name, [])

        for k in allowed:
            v = params.get(k)
            if v is not None and (k not in args or args.get(k) in (None, "", "auto")):
                # task_type 需要映射为 GreenFlex 支持的类型
                if k == "task_type":
                    v = PromptPreflight.to_greenflex_type(v)
                args[k] = v
        return args

    def _check_order_confirmed(
        self, session_id: str, user_message: str, arguments: dict[str, Any]
    ) -> bool:
        pending = self._pending_orders.get(session_id)
        if not pending:
            return bool(_CONFIRM_KEYWORDS.search(user_message))
        quote_id = arguments.get("quote_id", "")
        if quote_id and quote_id != pending.get("quote_id"):
            return False
        return bool(_CONFIRM_KEYWORDS.search(user_message))

    def _cache_recommendation(self, session_id: str, result_json: str) -> None:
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
        self.memory.clear(session_id)
        self._pending_orders.pop(session_id, None)
        self._pending_clarifications.pop(session_id, None)
        self._last_task_params.pop(session_id, None)

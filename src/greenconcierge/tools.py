"""GreenFlex API 工具集 — 封装为 LLM function calling 可调用的 tools。

P1 阶段工具：
- analyze_task: 分析任务并返回推荐方案（调用 POST /solutions）
- submit_order: 用 quote_id 下单（调用 POST /orders，需用户确认）
- get_order_status: 查询订单状态（调用 GET /orders/{id}）
- list_models: 列出可用模型（调用 GET /models）
- get_energy_status: 查询当前碳强度/电价（调用 GET /carbon-intensity/current）
- preview_model: 试跑单个模型（调用 POST /previews）
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from .config import settings
from .preference import PreferenceStore
from .rag_engine import get_retriever

logger = logging.getLogger(__name__)


@dataclass
class ToolDefinition:
    """工具定义（OpenAI function calling 格式）+ 执行函数。"""
    name: str
    description: str
    parameters: dict[str, Any]
    execute: Any  # callable


class GreenFlexTools:
    """GreenFlex API 封装。"""

    def __init__(self) -> None:
        self._base_url = settings.greenflex_api_url.rstrip("/")
        self.preferences = PreferenceStore()
        self.current_session_id: str = "default"

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(f"{self._base_url}{path}", json=body)
                if resp.status_code >= 400:
                    return {"error": f"HTTP {resp.status_code}", "detail": resp.text[:500]}
                return resp.json()
        except httpx.ConnectError:
            return {"error": "连接失败", "detail": f"无法连接到 GreenFlex 后端 ({self._base_url})，请确认服务已启动"}
        except httpx.TimeoutException:
            return {"error": "请求超时", "detail": "GreenFlex 后端响应超时，请稍后重试"}
        except Exception as e:
            return {"error": "请求异常", "detail": str(e)[:500]}

    async def _get(self, path: str) -> dict[str, Any] | list[Any]:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(f"{self._base_url}{path}")
                if resp.status_code >= 400:
                    return {"error": f"HTTP {resp.status_code}", "detail": resp.text[:500]}
                return resp.json()
        except httpx.ConnectError:
            return {"error": "连接失败", "detail": f"无法连接到 GreenFlex 后端 ({self._base_url})，请确认服务已启动"}
        except httpx.TimeoutException:
            return {"error": "请求超时", "detail": "GreenFlex 后端响应超时，请稍后重试"}
        except Exception as e:
            return {"error": "请求异常", "detail": str(e)[:500]}

    async def check_health(self) -> bool:
        """检查 GreenFlex 后端是否在线。轻量探测，超时 3 秒。"""
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self._base_url}/api/v1/models")
                return resp.status_code < 500
        except Exception:
            return False

    # ---- 工具实现 ----

    async def analyze_task(
        self,
        prompt: str,
        output_length: str = "medium",
        quality_requirement: str = "standard",
        budget_rmb: float | None = None,
        deadline_hours: float | None = None,
        task_type: str = "auto",
        item_count: int | None = None,
    ) -> dict[str, Any]:
        """分析用户任务，自动识别任务类型和复杂度，返回 Top3 推荐方案（含价格、能耗、碳排）。"""
        from datetime import datetime, timedelta, timezone

        body: dict[str, Any] = {
            "prompt": prompt,
            "output_length": output_length,
            "quality_requirement": quality_requirement,
            "task_type": task_type,
            "mode": "smart",
        }
        if budget_rmb is not None:
            body["budget_rmb"] = budget_rmb
        if deadline_hours is not None:
            body["deadline"] = (
                datetime.now(timezone.utc) + timedelta(hours=deadline_hours)
            ).isoformat()
        if item_count is not None:
            body["item_count"] = item_count

        result = await self._post("/api/v1/solutions", body)
        if "error" in result:
            return result

        # 精简返回，避免 token 浪费
        options = []
        for opt in result.get("options", [])[:3]:
            options.append({
                "rank": opt["rank"],
                "is_recommended": opt["is_recommended"],
                "model_id": opt["model_id"],
                "model_name": opt.get("model_name", opt["model_id"]),
                "tier": opt["tier"],
                "quality_risk": opt["quality_risk"],
                "price_rmb": opt.get("total_price_rmb"),
                "energy_wh": opt.get("facility_energy_wh_est"),
                "carbon_g": opt.get("carbon_g_est"),
                "execution_seconds": opt.get("estimated_execution_seconds"),
                "quote_id": opt["quote_id"],
                "reason": opt.get("reason_summary", ""),
            })

        return {
            "detected_task_type": result.get("detected_task_type"),
            "complexity": result.get("complexity_level"),
            "input_tokens": result.get("estimated_input_tokens"),
            "output_tokens": result.get("estimated_output_tokens"),
            "options": options,
        }

    async def submit_order(self, quote_id: str) -> dict[str, Any]:
        """根据 quote_id 提交订单。调用前必须获得用户明确确认。"""
        return await self._post("/api/v1/orders", {"quote_id": quote_id})

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        """查询订单状态和结果。"""
        result = await self._get(f"/api/v1/orders/{order_id}")
        if isinstance(result, dict) and "error" in result:
            return result
        # 精简
        items = []
        for item in result.get("items", []):
            items.append({
                "client_item_id": item.get("client_item_id"),
                "status": item.get("status"),
                "output": (item.get("output") or "")[:200],
                "prompt_tokens": item.get("prompt_tokens"),
                "output_tokens": item.get("output_tokens"),
                "error": item.get("error_code"),
            })
        return {
            "id": result.get("id"),
            "status": result.get("status"),
            "tier": result.get("tier"),
            "model_id": result.get("model_id"),
            "items": items,
            "total_price_rmb": result.get("total_price_rmb"),
            "total_energy_wh": result.get("total_energy_wh"),
            "total_carbon_g": result.get("total_carbon_g"),
        }

    async def list_models(self) -> dict[str, Any]:
        """列出所有模型及其规格（含可用/不可用状态）。"""
        result = await self._get("/api/v1/models")
        if isinstance(result, dict) and "error" in result:
            return result
        models = []
        for m in result:
            models.append({
                "id": m["id"],
                "name": m.get("display_name", m["id"]),
                "tier": m.get("tier"),
                "params": m.get("parameter_b"),
                "context_limit": m.get("context_limit"),
                "speed": m.get("estimated_tokens_per_second"),
                "available": m.get("available", False),
                "status": m.get("availability_detail", ""),
                "is_cloud_model": m.get("is_cloud_model", False),
            })
        available_count = sum(1 for m in models if m["available"])
        return {
            "total_models": len(models),
            "available_count": available_count,
            "models": models,
        }

    async def get_energy_status(self) -> dict[str, Any]:
        """查询当前电网碳强度和电价。"""
        return await self._get("/api/v1/carbon-intensity/current")

    async def preview_model(
        self, model_id: str, prompt: str, max_output_tokens: int = 256
    ) -> dict[str, Any]:
        """用指定模型试跑一条任务，返回输出和实际能耗。"""
        return await self._post("/api/v1/previews", {
            "model_id": model_id,
            "prompt": prompt,
            "max_output_tokens": max_output_tokens,
        })

    # ---- 用户偏好管理（P2）----

    async def set_preference(
        self,
        default_budget_rmb: float | None = None,
        default_quality: str | None = None,
        default_mode: str | None = None,
        default_output_length: str | None = None,
        auto_confirm: bool | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """设置用户偏好，下次对话自动生效。"""
        kwargs = {k: v for k, v in {
            "default_budget_rmb": default_budget_rmb,
            "default_quality": default_quality,
            "default_mode": default_mode,
            "default_output_length": default_output_length,
            "auto_confirm": auto_confirm,
            "note": note,
        }.items() if v is not None}
        pref = self.preferences.update(self.current_session_id, **kwargs)
        return {"status": "ok", "preference": pref.to_dict()}

    async def get_preference(self) -> dict[str, Any]:
        """获取当前用户的偏好设置。"""
        pref = self.preferences.get(self.current_session_id)
        return {"preference": pref.to_dict()}

    async def list_orders(self, limit: int = 10, status: str | None = None) -> dict[str, Any]:
        """列出历史订单。"""
        params = f"?limit={limit}"
        if status:
            params += f"&status={status}"
        result = await self._get(f"/api/v1/orders{params}")
        if isinstance(result, list):
            simplified = [
                {
                    "id": o.get("id"),
                    "status": o.get("status"),
                    "model_id": o.get("model_id"),
                    "item_count": o.get("item_count"),
                    "total_price_rmb": o.get("total_price_rmb"),
                    "created_at": o.get("created_at"),
                }
                for o in result[:limit]
            ]
            return {"orders": simplified, "total": len(result)}
        return result

    async def cancel_order(self, order_id: str) -> dict[str, Any]:
        """取消待执行的订单。"""
        return await self._post(f"/api/v1/orders/{order_id}/cancel", {})

    async def get_usage_stats(self, days: int = 7) -> dict[str, Any]:
        """统计近期消费：总花费、总能耗、总碳排、任务数。"""
        result = await self._get(f"/api/v1/orders?limit=100")
        if isinstance(result, dict) and "error" in result:
            return result
        orders = result if isinstance(result, list) else result.get("orders", [])
        total_price = sum(o.get("total_price_rmb", 0) or 0 for o in orders)
        total_energy = sum(o.get("total_energy_wh", 0) or 0 for o in orders)
        total_carbon = sum(o.get("total_carbon_g", 0) or 0 for o in orders)
        completed = sum(1 for o in orders if o.get("status") == "completed")
        failed = sum(1 for o in orders if o.get("status") == "failed")
        running = sum(1 for o in orders if o.get("status") == "running")
        return {
            "period_days": days,
            "total_orders": len(orders),
            "completed": completed,
            "running": running,
            "failed": failed,
            "total_spent_rmb": round(total_price, 4),
            "total_energy_wh": round(total_energy, 2),
            "total_carbon_g": round(total_carbon, 2),
            "avg_cost_per_order_rmb": round(total_price / len(orders), 4) if orders else 0,
        }

    async def compare_models(
        self,
        model_ids: list[str],
        prompt: str,
        max_output_tokens: int = 256,
    ) -> dict[str, Any]:
        """同时试跑多个模型，返回对比结果。"""
        results = []
        for mid in model_ids:
            try:
                r = await self._post("/api/v1/previews", {
                    "model_id": mid,
                    "prompt": prompt,
                    "max_output_tokens": max_output_tokens,
                })
                results.append({
                    "model_id": mid,
                    "status": "ok",
                    "output": r.get("output", "")[:500],
                    "input_tokens": r.get("input_tokens"),
                    "output_tokens": r.get("output_tokens"),
                    "latency_ms": r.get("latency_ms"),
                    "energy_wh": r.get("energy_wh"),
                })
            except Exception as e:
                results.append({"model_id": mid, "status": "error", "error": str(e)})
        return {"comparison": results, "prompt": prompt[:200]}

    async def search_knowledge_base(self, query: str, top_k: int = 3) -> dict[str, Any]:
        """检索AI能耗与碳排放领域知识库。
        当用户询问PUE/碳强度/能耗计算方法/GPU功耗/行业标准/碳排放公式等概念性问题时调用。
        注意：查询平台实时数据（当前碳强度、订单状态等）请用 get_energy_status。
        """
        retriever = get_retriever()
        results = retriever.search(query, top_k=top_k)
        if not results:
            return {"answer": "知识库中未找到相关内容。", "sources": []}
        # 精简返回，避免token浪费
        simplified = []
        for r in results:
            simplified.append({
                "source": r["source"],
                "score": round(r["score"], 3),
                "content": r["text"][:800],
            })
        return {
            "query": query,
            "results": simplified,
            "result_count": len(simplified),
        }

    # ---- 工具定义（给 LLM 的 function schema）----

    def get_tool_definitions(self) -> list[dict[str, Any]]:
        """返回 OpenAI function calling 格式的工具列表。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": "analyze_task",
                    "description": (
                        "分析用户的文本处理任务，自动识别任务类型（分类/抽取/摘要/分析/生成/代码）"
                        "和复杂度，返回 Top3 推荐模型方案，包含价格、能耗、碳排和预计耗时。"
                        "当用户描述任务、询问推荐、需要报价时调用。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "prompt": {
                                "type": "string",
                                "description": "用户的任务文本",
                            },
                            "output_length": {
                                "type": "string",
                                "enum": ["short", "medium", "long"],
                                "description": "期望输出长度：short=简短，medium=中等，long=详细",
                                "default": "medium",
                            },
                            "quality_requirement": {
                                "type": "string",
                                "enum": ["minimum", "standard", "high", "critical"],
                                "description": "质量要求：minimum=最低，standard=标准，high=较高，critical=关键",
                                "default": "standard",
                            },
                            "budget_rmb": {
                                "type": "number",
                                "description": "预算上限（元），如用户提到预算则填写",
                            },
                            "deadline_hours": {
                                "type": "number",
                                "description": "截止时间（小时后），如用户提到时间要求则填写",
                            },
                            "task_type": {
                                "type": "string",
                                "enum": ["auto", "classification", "extraction", "summarization", "analysis", "generation", "code"],
                                "description": "任务类型，默认 auto 自动检测",
                                "default": "auto",
                            },
                            "item_count": {
                                "type": "integer",
                                "description": "批量任务的条目数量，如用户说'100条评论'则填100",
                            },
                        },
                        "required": ["prompt"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "submit_order",
                    "description": (
                        "根据推荐方案的 quote_id 提交订单执行。"
                        "【重要】调用此工具前必须向用户展示方案并获得明确确认。"
                        "当用户说'确认下单'、'就这个'、'开始执行'时调用。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "quote_id": {
                                "type": "string",
                                "description": "推荐方案中的 quote_id",
                            },
                        },
                        "required": ["quote_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_order_status",
                    "description": "查询订单执行状态和结果。当用户问'我的任务怎么样了'、'跑完了吗'时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "order_id": {
                                "type": "string",
                                "description": "订单 ID",
                            },
                        },
                        "required": ["order_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_models",
                    "description": "列出所有可用的本地模型及其规格（参数量、上下文、速度）。当用户问'有哪些模型'时调用。",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_energy_status",
                    "description": "查询当前电网碳强度和电价信息。当用户问'现在电多少'、'碳排'、'绿色能源'时调用。",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "preview_model",
                    "description": "用指定模型试跑一条任务，查看实际输出和能耗。当用户想对比模型效果时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "model_id": {
                                "type": "string",
                                "description": "模型 ID",
                            },
                            "prompt": {
                                "type": "string",
                                "description": "试跑的任务文本",
                            },
                            "max_output_tokens": {
                                "type": "integer",
                                "description": "最大输出 token 数",
                                "default": 256,
                            },
                        },
                        "required": ["model_id", "prompt"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_preference",
                    "description": "设置用户偏好（默认预算、质量要求、模式等），设置后下次对话自动生效。当用户说'我以后都要高质量'、'默认预算设为10块'时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "default_budget_rmb": {"type": "number", "description": "默认预算（元）"},
                            "default_quality": {"type": "string", "description": "默认质量要求：economy/standard/high", "enum": ["economy", "standard", "high"]},
                            "default_mode": {"type": "string", "description": "默认模式：smart/economy/quality", "enum": ["smart", "economy", "quality"]},
                            "default_output_length": {"type": "string", "description": "默认输出长度：short/medium/long", "enum": ["short", "medium", "long"]},
                            "auto_confirm": {"type": "boolean", "description": "是否自动确认下单（默认false，不建议开启）"},
                            "note": {"type": "string", "description": "用户备注"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_preference",
                    "description": "查看当前用户的偏好设置。当用户问'我的偏好是什么'、'我设置了什么'时调用。",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_orders",
                    "description": "列出历史订单。当用户问'我有哪些订单'、'历史记录'、'之前的任务'时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "limit": {"type": "integer", "description": "返回数量，默认10", "default": 10},
                            "status": {"type": "string", "description": "按状态筛选：pending/running/completed/failed/cancelled", "enum": ["pending", "running", "completed", "failed", "cancelled"]},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cancel_order",
                    "description": "取消待执行的订单。当用户说'取消订单'、'不要了'、'停止任务'时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "order_id": {"type": "string", "description": "要取消的订单 ID"},
                        },
                        "required": ["order_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_usage_stats",
                    "description": "统计近期消费情况：总花费、总能耗、总碳排、任务数量。当用户问'我花了多少钱'、'用了多少电'、'消费统计'时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "days": {"type": "integer", "description": "统计天数，默认7天", "default": 7},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "compare_models",
                    "description": "同时试跑多个模型，对比输出效果和能耗。当用户说'对比一下这几个模型'、'试试哪个效果好'时调用。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "model_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "要对比的模型 ID 列表，如 [\"llama3.2-1b-q4\", \"qwen2.5-7b-q4\"]",
                            },
                            "prompt": {"type": "string", "description": "试跑的任务文本"},
                            "max_output_tokens": {"type": "integer", "description": "最大输出 token 数", "default": 256},
                        },
                        "required": ["model_ids", "prompt"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_knowledge_base",
                    "description": (
                        "检索AI能耗与碳排放领域知识库，回答概念性、方法论、行业标准类问题。"
                        "当用户问PUE是什么、碳排放怎么算、GPU功耗对比、中国电网碳强度、"
                        "CodeCarbon怎么用、行业报告数据等知识类问题时调用。"
                        "注意：查询平台实时数据（当前碳强度、订单状态、模型列表）请用对应工具，不要用此工具。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "检索关键词或问题",
                            },
                            "top_k": {
                                "type": "integer",
                                "description": "返回结果数量，默认3",
                                "default": 3,
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
        ]

    async def execute(self, name: str, arguments: dict[str, Any]) -> str:
        """执行工具并返回 JSON 字符串结果。"""
        tool_map = {
            "analyze_task": self.analyze_task,
            "submit_order": self.submit_order,
            "get_order_status": self.get_order_status,
            "list_models": self.list_models,
            "get_energy_status": self.get_energy_status,
            "preview_model": self.preview_model,
            "set_preference": self.set_preference,
            "get_preference": self.get_preference,
            "list_orders": self.list_orders,
            "cancel_order": self.cancel_order,
            "get_usage_stats": self.get_usage_stats,
            "compare_models": self.compare_models,
            "search_knowledge_base": self.search_knowledge_base,
        }
        func = tool_map.get(name)
        if not func:
            return json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)
        try:
            result = await func(**arguments)
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as e:
            logger.exception("工具执行失败: %s", name)
            return json.dumps({"error": f"工具执行失败: {e}"}, ensure_ascii=False)

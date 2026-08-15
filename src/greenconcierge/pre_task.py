"""GreenConcierge Pre-task 层 — Agent 可控的任务前优化与引导

融合了以下开源项目的核心设计：
- Promptize (netcopilot-labs/promptize): 置信度门控、意图澄清、有依据的推荐、完成检查
- Prompt Preflight (akg268/prompt-preflight): 确定性质量检查、模糊检测、示例生成
- agent-skill-finder (theshubh007/agent-skill-finder): 任务前 skill 路由
- Claude Prompt Improver (DEX-XL/claude-prompt-improver): 针对性提问+选项
- Prompt Refine (Apeironics/prompt-refine-skill): 静默 prompt 优化
- Enhance Prompt (vodailocz/enhance-prompt): 上下文注入、质量评分
- Claude-Flow pre-task hook: 前置条件验证

与上述项目的区别：
- 不是外部 Skill/Hook，而是 Agent 自身可控的能力
- Agent 可以决定何时触发、触发深度、是否跳过
- 领域特定：深度感知 GreenFlex 的模型、能耗、碳排、批量处理
- 参数闭环：直接输出结构化参数供 analyze_task 使用
- 渐进式澄清：一次只问一个最关键的问题
- 执行中回溯：工具失败时可以回头澄清
- 完成验证：任务完成后对照用户意图检查
"""
from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ============================================================
# 枚举与数据结构
# ============================================================

class PreTaskMode(str, Enum):
    """Pre-task 运行模式，Agent 和用户都可以控制。"""
    AUTO = "auto"       # 自动：根据任务清晰度决定（默认）
    STRICT = "strict"   # 严格：总是澄清确认，即使任务看起来清晰
    RELAXED = "relaxed" # 宽松：尽量少问，直接执行
    SKIP = "skip"       # 跳过：完全不做 pre-task，直接交给 LLM


class ClarityLevel(str, Enum):
    CLEAR = "clear"
    NEEDS_CLARIFICATION = "needs_clarification"
    VAGUE = "vague"


class RiskLevel(str, Enum):
    SAFE = "safe"
    ATTENTION = "attention"
    DANGEROUS = "dangerous"


class ClarificationState(str, Enum):
    """澄清流程状态机。"""
    IDLE = "idle"             # 没有澄清
    ASKING = "asking"         # 正在等待用户回答
    ANSWERED = "answered"     # 用户已回答，评估中
    SATISFIED = "satisfied"   # 信息足够
    SKIPPED = "skipped"       # 用户要求跳过
    TIMEOUT = "timeout"       # 超过最大轮次


@dataclass
class QualityScore:
    """prompt 质量评分（0-100）。"""
    total: int = 0
    specificity: int = 0
    context: int = 0
    actionability: int = 0
    completeness: int = 0

    def calculate(self) -> int:
        self.total = round(
            self.specificity * 0.30
            + self.context * 0.20
            + self.actionability * 0.25
            + self.completeness * 0.25
        )
        return self.total


@dataclass
class ClarificationQuestion:
    """澄清问题。"""
    question: str
    options: list[str] = field(default_factory=list)
    parameter: str = ""
    multi_select: bool = False
    priority: int = 0  # 越高越优先问


@dataclass
class SkillRecommendation:
    """Skill/能力推荐。"""
    skill_id: str
    name: str
    description: str
    relevance: float
    category: str
    action: str = ""
    install_hint: str = ""
    reason: str = ""


@dataclass
class PreCheckResult:
    """前置条件检查结果。"""
    greenflex_online: bool = True
    has_api_key: bool = False
    has_local_models: bool = True
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    @property
    def can_proceed(self) -> bool:
        return len(self.blockers) == 0


@dataclass
class EnhancedTask:
    """增强后的任务描述。"""
    original_message: str
    enhanced_prompt: str = ""
    parsed_params: dict[str, Any] = field(default_factory=dict)
    task_type: str = "general"
    quality_score: QualityScore = field(default_factory=QualityScore)
    clarity: ClarityLevel = ClarityLevel.CLEAR
    questions: list[ClarificationQuestion] = field(default_factory=list)
    confidence: float = 1.0
    skills: list[SkillRecommendation] = field(default_factory=list)
    risk: RiskLevel = RiskLevel.SAFE
    risk_notes: list[str] = field(default_factory=list)
    precheck: PreCheckResult = field(default_factory=PreCheckResult)
    needs_clarification: bool = False
    clarification_round: int = 0
    clarification_state: ClarificationState = ClarificationState.IDLE
    mode: PreTaskMode = PreTaskMode.AUTO
    # 已通过澄清获得的参数
    confirmed_params: dict[str, Any] = field(default_factory=dict)
    # 给用户的 prompt 示例（Prompt Preflight 风格）
    better_example: str = ""


# ============================================================
# [1] PromptPreflight — 确定性质量检查
# ============================================================

class PromptPreflight:
    """确定性的 prompt 质量检查器，不调用 LLM。"""

    VAGUE_PATTERNS = [
        r"^[^\w\u4e00-\u9fff]+$",
        r"^(嗯|哦|啊|好|行|ok|yes|no|hi|hello|你好|在吗)[\s。！？!?]*$",
        r"^(帮我|弄一下|搞一下|处理|优化|改改|看看)[\s。！？!?]*$",
        r"^(这个|那个|它|这|那)[\s。！？!?]*$",
    ]

    # 跳过 pre-task 的意图（用户明确要求直接执行）
    SKIP_PATTERNS = [
        r"直接(做|执行|开始|跑|下单|提交)",
        r"不用问|别问|不要问|少废话|赶紧|快点",
        r"随便|都行|看着办|你决定",
        r"skip|just do it|go ahead",
    ]

    # 严格模式意图（用户要求详细分析）
    STRICT_PATTERNS = [
        r"详细分析|仔细看看|认真分析|帮我分析一下",
        r"先分析|先看看|评估一下",
    ]

    TASK_KEYWORDS = {
        "classification": ["分类", "判断", "识别", "标注", "标签", "classify", "categorize", "sentiment", "情感"],
        "extraction": ["提取", "抽取", "抽出", "摘出", "extract", "parse", "结构化", "识别出"],
        "summarization": ["总结", "摘要", "概括", "提炼", "summarize", "summary", "概览", "简报"],
        "generation": ["写", "生成", "创作", "撰写", "起草", "generate", "write", "create", "compose"],
        "analysis": ["分析", "对比", "比较", "评估", "analyze", "compare", "evaluate", "研究"],
        "code": ["代码", "编程", "函数", "bug", "调试", "code", "program", "debug", "script", "脚本"],
        "translation": ["翻译", "translate", "英译", "中译", "转为英文", "转为中文"],
        "knowledge_qa": ["是什么", "什么是", "怎么算", "怎么计算", "为什么", "怎么用", "如何", "解释", "含义", "意思", "区别", "原理", "多少", "公式"],
    }

    # Agent 侧类型 → GreenFlex 侧类型映射
    # knowledge_qa 是 Agent 特有的 RAG 类型，传给 GreenFlex 时映射为 general
    GREENFLEX_TYPE_MAP = {
        "knowledge_qa": "general",
    }

    @classmethod
    def to_greenflex_type(cls, task_type: str) -> str:
        """将 Agent 侧任务类型转换为 GreenFlex 支持的类型。"""
        return cls.GREENFLEX_TYPE_MAP.get(task_type, task_type)

    COUNT_PATTERNS = [
        r"(\d+)\s*条", r"(\d+)\s*篇", r"(\d+)\s*个", r"(\d+)\s*份",
        r"(\d+)\s*段", r"(\d+)\s*句", r"(\d+)\s*行", r"(\d+)\s*件",
        r"(\d+)\s*items?", r"(\d+)\s*records?", r"(\d+)\s*entries?",
    ]

    BUDGET_PATTERNS = [
        r"(\d+(?:\.\d+)?)\s*(?:块|元|rmb|yuan|人民币)",
        r"预算\s*(\d+(?:\.\d+)?)",
        r"(\d+(?:\.\d+)?)\s*以内",
        r"不超过\s*(\d+(?:\.\d+)?)",
    ]

    QUALITY_KEYWORDS = {
        "critical": ["关键", "重要", "不能出错", "最高质量", "critical", "crucial"],
        "high": ["高质量", "精确", "准确", "严谨", "high quality", "accurate"],
        "minimum": ["随便", "快就行", "最便宜", "省钱", "cheap", "fast", "最低"],
    }

    LENGTH_KEYWORDS = {
        "short": ["简短", "短一点", "一句话", "简要", "short", "brief"],
        "long": ["详细", "长一点", "深入", "全面", "long", "detailed", "comprehensive"],
    }

    RISK_KEYWORDS = {
        RiskLevel.DANGEROUS: [
            "删除", "清空", "格式化", "不可逆", "全部取消", "批量删除",
            "delete all", "format", "purge",
        ],
        RiskLevel.ATTENTION: [
            "批量", "大量", "1000条", "10000条", "十万", "百万",
            "花费", "扣钱", "付费", "生产环境", "production",
        ],
    }

    # 复用意图（用户想复用上一轮任务）
    REUSE_PATTERNS = [
        r"再跑一次|再来一次|再做一次|再试一次|重新跑|重新做",
        r"同上|一样|同样|和上次一样|和之前一样",
        r"继续|接着|还是那个|就那个",
        r"again|repeat|same as before|one more time",
    ]

    def detect_mode(self, message: str) -> PreTaskMode:
        """检测用户意图，决定 pre-task 模式。"""
        msg_lower = message.lower()
        for pattern in self.SKIP_PATTERNS:
            if re.search(pattern, msg_lower):
                return PreTaskMode.SKIP
        for pattern in self.STRICT_PATTERNS:
            if re.search(pattern, msg_lower):
                return PreTaskMode.STRICT
        return PreTaskMode.AUTO

    def is_reuse_intent(self, message: str) -> bool:
        """检测用户是否想复用上一轮任务（"再跑一次"、"同上"等）。"""
        msg_lower = message.lower().strip()
        for pattern in self.REUSE_PATTERNS:
            if re.search(pattern, msg_lower):
                return True
        return False

    def should_skip_pretask(self, message: str) -> bool:
        """判断是否应该完全跳过 pre-task（简单问候/知识问答）。"""
        msg = message.strip()
        # 非常短的问候
        if re.match(r"^(你好|您好|hi|hello|hey|在吗|在不在)[\s。！？!?]*$", msg, re.IGNORECASE):
            return True
        # 纯感谢
        if re.match(r"^(谢谢|感谢|thanks|thank you|多谢)[\s。！？!?]*$", msg, re.IGNORECASE):
            return True
        return False

    def check(self, message: str) -> tuple[QualityScore, ClarityLevel, RiskLevel, list[str], dict[str, Any], str]:
        """执行确定性检查。"""
        msg = message.strip()
        score = QualityScore()
        parsed: dict[str, Any] = {}
        msg_lower = msg.lower()

        # --- 模糊检测 ---
        is_vague = False
        if len(msg) < 4:
            is_vague = True
        for pattern in self.VAGUE_PATTERNS:
            if re.match(pattern, msg, re.IGNORECASE):
                is_vague = True
                break

        # --- 任务类型识别 ---
        task_type = "general"
        task_type_scores: dict[str, int] = {}
        for ttype, keywords in self.TASK_KEYWORDS.items():
            hits = sum(1 for kw in keywords if kw in msg_lower)
            if hits > 0:
                task_type_scores[ttype] = hits

        if "code" in task_type_scores and "generation" in task_type_scores:
            code_signals = sum(1 for kw in ["代码", "编程", "函数", "bug", "调试", "code", "program", "debug", "script", "脚本", "python", "java", "javascript", "c++", "rust", "go"] if kw in msg_lower)
            if code_signals >= 1:
                task_type_scores["code"] += 2
                task_type_scores["generation"] = max(0, task_type_scores["generation"] - 1)

        if task_type_scores:
            task_type = max(task_type_scores, key=task_type_scores.get)
            parsed["task_type"] = task_type

        # --- 参数解析 ---
        for pattern in self.COUNT_PATTERNS:
            m = re.search(pattern, msg, re.IGNORECASE)
            if m:
                parsed["item_count"] = int(m.group(1))
                break

        for pattern in self.BUDGET_PATTERNS:
            m = re.search(pattern, msg, re.IGNORECASE)
            if m:
                parsed["budget_rmb"] = float(m.group(1))
                break

        for level, keywords in self.QUALITY_KEYWORDS.items():
            if any(kw in msg_lower for kw in keywords):
                parsed["quality_requirement"] = level
                break

        for length, keywords in self.LENGTH_KEYWORDS.items():
            if any(kw in msg_lower for kw in keywords):
                parsed["output_length"] = length
                break

        # --- 评分 ---
        type_clear = task_type != "general"

        score.specificity = 50 if type_clear else 10
        if "item_count" in parsed:
            score.specificity = min(100, score.specificity + 25)
        if len(msg) > 30:
            score.specificity = min(100, score.specificity + 15)
        if len(msg) > 100:
            score.specificity = min(100, score.specificity + 10)

        score.context = 30 if type_clear else 15
        if len(msg) > 50:
            score.context += 20
        if any(kw in msg for kw in ["因为", "由于", "背景", "目的是", "需要用", "场景", "这个", "这篇", "这些"]):
            score.context += 20
        if "item_count" in parsed or "budget_rmb" in parsed:
            score.context += 15
        score.context = min(100, score.context)

        score.actionability = 60 if type_clear else 15
        if "item_count" in parsed:
            score.actionability += 25
        if task_type in ("code", "translation"):
            score.actionability += 15
        score.actionability = min(100, score.actionability)

        score.completeness = 40 if type_clear else 20
        if "item_count" in parsed:
            score.completeness += 20
        if "budget_rmb" in parsed or "quality_requirement" in parsed:
            score.completeness += 15
        if len(msg) > 50:
            score.completeness += 15
        if "output_length" in parsed:
            score.completeness += 10
        score.completeness = min(100, score.completeness)

        total = score.calculate()

        # --- 清晰度判定 ---
        if task_type == "knowledge_qa":
            clarity = ClarityLevel.CLEAR
        elif is_vague:
            clarity = ClarityLevel.VAGUE
        elif total < 40:
            clarity = ClarityLevel.VAGUE
        elif total < 55:
            clarity = ClarityLevel.NEEDS_CLARIFICATION
        else:
            clarity = ClarityLevel.CLEAR

        if "item_count" in parsed and clarity == ClarityLevel.VAGUE:
            clarity = ClarityLevel.NEEDS_CLARIFICATION

        # --- 风险检测 ---
        risk = RiskLevel.SAFE
        risk_notes: list[str] = []
        for level, keywords in self.RISK_KEYWORDS.items():
            for kw in keywords:
                if kw in msg_lower:
                    if level == RiskLevel.DANGEROUS:
                        risk = RiskLevel.DANGEROUS
                        risk_notes.append(f"检测到高风险操作关键词「{kw}」，执行前需明确确认")
                    elif level == RiskLevel.ATTENTION and risk != RiskLevel.DANGEROUS:
                        risk = RiskLevel.ATTENTION
                        risk_notes.append(f"检测到需注意的关键词「{kw}」")
                    break

        # --- 生成更好的 prompt 示例（Prompt Preflight 风格）---
        better_example = self._generate_example(msg, task_type, parsed)

        return score, clarity, risk, risk_notes, parsed, better_example

    def _generate_example(self, msg: str, task_type: str, parsed: dict) -> str:
        """给用户一个更强的 prompt 示例。"""
        if task_type == "general" or len(msg) > 100:
            return ""

        examples = {
            "classification": "例：帮我把这100条用户评论按正面/负面/中性分类，输出JSON格式，预算5元以内",
            "extraction": "例：从这50篇新闻中提取公司名、产品名、融资金额，输出表格",
            "summarization": "例：总结这篇3000字报告的核心观点，分3点概括，每点不超过50字",
            "generation": "例：帮我写一封商务合作邮件，语气正式，200字以内，面向科技公司CEO",
            "analysis": "例：分析这100条客户反馈的主要问题分布，按频次排序，给出改进建议",
            "code": "例：用Python写一个函数，输入CSV文件路径，输出每列的缺失值比例和数据类型",
            "translation": "例：把这20条产品描述从中文翻译成英文，保持电商文案风格，保留专业术语",
        }
        return examples.get(task_type, "")


# ============================================================
# [2] SkillRouter — 技能/能力路由
# ============================================================

class SkillRouter:
    """根据任务类型推荐相关 skill/能力，纯关键词检索。"""

    SKILL_CATALOG: list[dict[str, Any]] = [
        {
            "skill_id": "model_code",
            "name": "代码专用模型",
            "description": "Qwen2.5-Coder 系列，针对代码生成/调试/优化优化",
            "category": "model",
            "keywords": ["代码", "编程", "函数", "bug", "调试", "code", "program", "debug", "script", "脚本", "开发", "python", "java"],
            "action": "建议使用代码专用模型",
            "install_hint": "GreenFlex 已内置 qwen2.5-coder 系列",
        },
        {
            "skill_id": "model_multilingual",
            "name": "多语言模型",
            "description": "Qwen2.5、Llama 3.3 等，中英文及其他语种表现优秀",
            "category": "model",
            "keywords": ["翻译", "英文", "中文", "多语言", "translate", "translation", "中英"],
            "action": "建议使用多语言模型",
            "install_hint": "GreenFlex 已内置 qwen2.5、llama3.3 系列",
        },
        {
            "skill_id": "model_long_context",
            "name": "长上下文模型",
            "description": "支持 128K+ 上下文，适合长文档分析、大批量处理",
            "category": "model",
            "keywords": ["长文档", "长文本", "大量", "批量", "1000条", "万字", "long context", "大文件"],
            "action": "建议使用长上下文模型",
            "install_hint": "推荐 qwen2.5-14b-q4 或云 API 模型",
        },
        {
            "skill_id": "model_fast_small",
            "name": "轻量快速模型",
            "description": "1B-3B 小模型，CPU 可运行，适合简单分类/抽取，速度快能耗低",
            "category": "model",
            "keywords": ["快速", "简单", "便宜", "省钱", "分类", "标注", "fast", "cheap", "simple"],
            "action": "适合使用轻量模型",
            "install_hint": "GreenFlex 已内置 llama3.2-1b/3b、qwen2.5-0.5b",
        },
        {
            "skill_id": "model_cloud_api",
            "name": "云端大模型 API",
            "description": "GPT-4o、Claude 3.5、DeepSeek-V3 等，适合复杂推理/高质量生成",
            "category": "model",
            "keywords": ["复杂", "高质量", "精确", "推理", "深度分析", "gpt", "claude", "deepseek", "高端"],
            "action": "复杂任务建议调用云端模型",
            "install_hint": "需在 GreenFlex 配置对应服务商 API Key",
        },
        {
            "skill_id": "platform_batch",
            "name": "批量处理模式",
            "description": "支持千条/万条数据批量推理，自动分片、并发控制、失败重试",
            "category": "platform",
            "keywords": ["批量", "100条", "1000条", "大量", "一批", "全部", "batch", "万条"],
            "action": "任务将使用批量处理模式",
            "install_hint": "GreenFlex 原生支持，指定 item_count 即可",
        },
        {
            "skill_id": "platform_green_schedule",
            "name": "绿色调度",
            "description": "自动选择碳强度最低的时段执行任务，降低碳排放",
            "category": "platform",
            "keywords": ["绿色", "低碳", "环保", "碳排", "节能", "green", "carbon", "可持续"],
            "action": "已启用绿色调度",
            "install_hint": "GreenFlex 内置，默认开启",
        },
        {
            "skill_id": "platform_energy_monitor",
            "name": "能耗实时监控",
            "description": "任务执行中实时记录 GPU 功耗、能耗、碳排，结果附带 C2PA 数字护照",
            "category": "platform",
            "keywords": ["能耗", "功耗", "电量", "碳排", "多少电", "energy", "power", "监控"],
            "action": "任务将自动记录能耗和碳排",
            "install_hint": "GreenFlex 内置，所有任务自动记录",
        },
        {
            "skill_id": "platform_model_compare",
            "name": "模型对比试跑",
            "description": "同时用多个模型试跑同一任务，对比输出质量、速度、能耗后再决定",
            "category": "platform",
            "keywords": ["对比", "比较", "哪个好", "试试", "compare", "versus", "vs"],
            "action": "可以先对比试跑再决定",
            "install_hint": "使用 compare_models 工具",
        },
        {
            "skill_id": "knowledge_energy_carbon",
            "name": "能耗碳排知识库",
            "description": "PUE、GPU 功耗基准、电网碳强度、碳排计算方法等 7 大领域知识",
            "category": "knowledge",
            "keywords": ["pue", "碳排", "碳排放", "能耗", "碳强度", "绿电", "wue", "co2", "carbon", "怎么算", "公式", "是什么", "什么是", "如何", "原理"],
            "action": "可从知识库查询",
            "install_hint": "RAG 知识库已集成",
        },
        {
            "skill_id": "knowledge_model_specs",
            "name": "模型参数知识库",
            "description": "35 个模型的官方参数、定价、能耗数据，全部标注官方来源",
            "category": "knowledge",
            "keywords": ["参数", "定价", "价格", "多少token", "上下文长度", "specs", "pricing", "官方数据"],
            "action": "可查询模型官方参数和定价",
            "install_hint": "使用 list_models 查看",
        },
        {
            "skill_id": "mode_economy",
            "name": "经济模式",
            "description": "优先选择价格最低的模型，适合预算敏感的简单任务",
            "category": "mode",
            "keywords": ["便宜", "省钱", "预算", "经济", "最低", "cheap", "budget", "economy"],
            "action": "将切换到经济模式",
            "install_hint": "选择 economy 档位或设置偏好",
        },
        {
            "skill_id": "mode_quality",
            "name": "质量模式",
            "description": "优先选择输出质量最高的模型，适合关键任务",
            "category": "mode",
            "keywords": ["高质量", "精确", "准确", "最好", "quality", "best", "critical"],
            "action": "将切换到质量模式",
            "install_hint": "选择 quality 档位或设置偏好",
        },
        {
            "skill_id": "mode_smart",
            "name": "智能模式",
            "description": "自动平衡质量、价格、能耗、碳排，多目标优化推荐",
            "category": "mode",
            "keywords": ["智能", "自动", "平衡", "推荐", "smart", "auto", "recommend"],
            "action": "智能模式已启用（默认）",
            "install_hint": "GreenRouter 多目标优化，默认开启",
        },
    ]

    def route(self, message: str, task_type: str = "general", top_k: int = 5, parsed_params: dict[str, Any] | None = None) -> list[SkillRecommendation]:
        msg_lower = message.lower()
        scored: list[tuple[float, dict[str, Any]]] = []
        parsed_params = parsed_params or {}

        for skill in self.SKILL_CATALOG:
            score = 0.0
            for kw in skill["keywords"]:
                if kw.lower() in msg_lower:
                    score += 1.0

            # 利用已解析参数加分
            if skill["skill_id"] == "platform_batch" and "item_count" in parsed_params:
                score += 1.5
            if skill["skill_id"] == "mode_economy" and "budget_rmb" in parsed_params:
                score += 1.0
            if skill["skill_id"] == "mode_quality" and parsed_params.get("quality_requirement") in ("high", "critical"):
                score += 1.0
            if skill["skill_id"] == "model_fast_small" and task_type in ("classification", "extraction"):
                score += 0.8
            if skill["skill_id"] == "model_long_context" and parsed_params.get("item_count", 0) >= 500:
                score += 0.8

            if score > 0 and task_type != "general":
                if skill["skill_id"] == f"model_{task_type}":
                    score += 1.5
                elif skill["category"] == "model" and task_type in ("code", "translation"):
                    score += 1.0
                elif skill["category"] == "knowledge" and task_type == "knowledge_qa":
                    score += 1.5

            if score > 0:
                relevance = min(1.0, score / 4.0)
                scored.append((relevance, skill))

        scored.sort(key=lambda x: x[0], reverse=True)

        if not scored and task_type != "general":
            defaults = {
                "classification": ("model_fast_small", 0.3),
                "extraction": ("model_fast_small", 0.3),
                "summarization": ("model_long_context", 0.3),
                "generation": ("model_cloud_api", 0.3),
                "analysis": ("model_cloud_api", 0.3),
                "code": ("model_code", 0.4),
                "translation": ("model_multilingual", 0.4),
                "knowledge_qa": ("knowledge_energy_carbon", 0.4),
            }
            default_id, default_score = defaults.get(task_type, ("mode_smart", 0.2))
            for skill in self.SKILL_CATALOG:
                if skill["skill_id"] == default_id:
                    scored.append((default_score, skill))
                    break

        results = []
        for relevance, skill in scored[:top_k]:
            reason = self._generate_reason(skill, task_type, parsed_params)
            results.append(SkillRecommendation(
                skill_id=skill["skill_id"],
                name=skill["name"],
                description=skill["description"],
                relevance=round(relevance, 2),
                category=skill["category"],
                action=skill.get("action", ""),
                install_hint=skill.get("install_hint", ""),
                reason=reason,
            ))
        return results

    def _generate_reason(self, skill: dict[str, Any], task_type: str, parsed_params: dict[str, Any]) -> str:
        """根据任务类型和参数生成推荐理由。"""
        sid = skill["skill_id"]
        reasons = []

        # 基于任务类型
        type_reasons = {
            "model_code": "代码任务需要专用模型提升准确率",
            "model_multilingual": "翻译/多语言任务需要多语言能力强的模型",
            "model_long_context": "长文本/大批量数据需要长上下文支持",
            "model_fast_small": "分类/抽取等简单任务用轻量模型更节能",
            "model_cloud_api": "复杂推理/高质量生成需要云端大模型",
            "knowledge_energy_carbon": "能耗碳排类问题可从知识库获取权威数据",
            "knowledge_model_specs": "模型参数/定价问题可查询官方数据",
        }
        if sid in type_reasons:
            reasons.append(type_reasons[sid])

        # 基于参数
        item_count = parsed_params.get("item_count", 0)
        if isinstance(item_count, (int, float)) and item_count >= 500 and sid in ("platform_batch", "model_long_context"):
            reasons.append(f"数据量 {int(item_count)} 条，适合批量/长上下文处理")
        if isinstance(item_count, (int, float)) and item_count >= 1000 and sid == "model_long_context":
            reasons.append("千条以上数据建议用长上下文模型")

        budget = parsed_params.get("budget_rmb")
        if budget is not None and isinstance(budget, (int, float)):
            if budget <= 5 and sid == "mode_economy":
                reasons.append(f"预算 {budget} 元，优先经济模式")
            elif budget >= 50 and sid == "mode_quality":
                reasons.append(f"预算 {budget} 元充足，可追求高质量")

        quality = parsed_params.get("quality_requirement")
        if quality == "high" and sid == "mode_quality":
            reasons.append("用户要求高质量输出")
        elif quality == "minimum" and sid == "mode_economy":
            reasons.append("用户优先低成本")

        if not reasons:
            reasons.append("与当前任务相关")

        return "；".join(reasons[:2])


# ============================================================
# [3] ContextEnhancer — 静默优化
# ============================================================

class ContextEnhancer:
    def enhance(
        self,
        message: str,
        parsed_params: dict[str, Any],
        task_type: str,
        user_preference: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        params = dict(parsed_params)
        if user_preference:
            if "default_budget_rmb" in user_preference and "budget_rmb" not in params:
                val = user_preference["default_budget_rmb"]
                if val is not None:
                    params["budget_rmb"] = val
            if "default_quality" in user_preference and "quality_requirement" not in params:
                val = user_preference["default_quality"]
                if val is not None:
                    params["quality_requirement"] = val
            if "default_output_length" in user_preference and "output_length" not in params:
                val = user_preference["default_output_length"]
                if val is not None:
                    params["output_length"] = val

        enhanced = message.strip()
        additions = []
        if task_type != "general" and "task_type" not in params:
            additions.append(f"任务类型：{task_type}")
        if "item_count" in params:
            additions.append(f"数据量：{params['item_count']} 条")
        if "budget_rmb" in params:
            additions.append(f"预算：{params['budget_rmb']} 元")
        if additions:
            enhanced = enhanced + "\n\n[系统解析] " + "；".join(additions)
        return enhanced, params


# ============================================================
# [4] ClarificationManager — 渐进式澄清状态机
# ============================================================

class ClarificationManager:
    """管理澄清流程，支持渐进式提问、跳过、回溯。"""

    # 参数优先级：决定先问哪个
    PARAM_PRIORITY = {
        "task_type": 100,
        "item_count": 80,
        "quality_requirement": 60,
        "budget_rmb": 50,
        "output_length": 30,
    }

    def generate_questions(
        self,
        task: EnhancedTask,
        max_questions: int = 1,
    ) -> list[ClarificationQuestion]:
        """渐进式生成问题：一次只问最关键的 1 个。"""
        questions: list[ClarificationQuestion] = []
        params = task.parsed_params
        task_type = task.task_type

        # 严格模式下多问
        if task.mode == PreTaskMode.STRICT:
            max_questions = 3

        # 问题1：任务类型
        if "task_type" not in params and len(questions) < max_questions:
            questions.append(ClarificationQuestion(
                question="你想完成什么类型的任务？",
                options=[
                    "分类/标注（如情感分析、内容分类）",
                    "信息抽取（如提取关键词、结构化数据）",
                    "摘要/概括（如长文总结）",
                    "内容生成（如写文案、写邮件）",
                    "分析/对比（如数据分析、方案对比）",
                    "代码相关（如写代码、调bug）",
                    "翻译",
                ],
                parameter="task_type",
                priority=self.PARAM_PRIORITY["task_type"],
            ))

        # 问题2：数据量
        if "item_count" not in params and len(questions) < max_questions:
            questions.append(ClarificationQuestion(
                question="大概有多少条数据需要处理？",
                options=[
                    "1-10 条（先试试）",
                    "10-100 条（小批量）",
                    "100-1000 条（中批量）",
                    "1000 条以上（大批量）",
                ],
                parameter="item_count",
                priority=self.PARAM_PRIORITY["item_count"],
            ))

        # 问题3：质量/预算
        if "budget_rmb" not in params and "quality_requirement" not in params and len(questions) < max_questions:
            questions.append(ClarificationQuestion(
                question="对价格和质量有什么偏好？",
                options=[
                    "越便宜越好（简单任务）",
                    "平衡就行（推荐）",
                    "质量优先（重要任务）",
                ],
                parameter="quality_requirement",
                priority=self.PARAM_PRIORITY["quality_requirement"],
            ))

        return questions[:max_questions]

    def process_answer(self, task: EnhancedTask, answer: str) -> EnhancedTask:
        """处理用户的澄清回答，更新任务状态。"""
        answer_lower = answer.lower()
        task.clarification_round += 1

        # 检查是否跳过
        for pattern in PromptPreflight.SKIP_PATTERNS:
            if re.search(pattern, answer_lower):
                task.clarification_state = ClarificationState.SKIPPED
                task.needs_clarification = False
                return task

        # 解析回答
        for q in task.questions:
            param = q.parameter
            if param == "task_type":
                type_map = {
                    "分类": "classification", "标注": "classification", "情感": "classification",
                    "抽取": "extraction", "提取": "extraction", "结构化": "extraction",
                    "摘要": "summarization", "概括": "summarization", "总结": "summarization",
                    "生成": "generation", "写": "generation", "创作": "generation", "文案": "generation", "邮件": "generation",
                    "分析": "analysis", "对比": "analysis", "比较": "analysis",
                    "代码": "code", "编程": "code", "bug": "code", "脚本": "code",
                    "翻译": "translation",
                }
                for kw, ttype in type_map.items():
                    if kw in answer_lower:
                        task.parsed_params["task_type"] = ttype
                        task.confirmed_params["task_type"] = ttype
                        task.task_type = ttype
                        break
            elif param == "item_count":
                m = re.search(r"(\d+)", answer)
                if m:
                    count = int(m.group(1))
                    task.parsed_params["item_count"] = count
                    task.confirmed_params["item_count"] = count
                elif "千" in answer or "1000" in answer:
                    task.parsed_params["item_count"] = 1000
                    task.confirmed_params["item_count"] = 1000
                elif "百" in answer or "100" in answer:
                    task.parsed_params["item_count"] = 100
                    task.confirmed_params["item_count"] = 100
                elif "10" in answer or "试试" in answer:
                    task.parsed_params["item_count"] = 10
                    task.confirmed_params["item_count"] = 10
            elif param == "quality_requirement":
                if any(kw in answer_lower for kw in ["便宜", "省钱", "最低"]):
                    task.parsed_params["quality_requirement"] = "minimum"
                    task.confirmed_params["quality_requirement"] = "minimum"
                elif any(kw in answer_lower for kw in ["质量", "精确", "准确", "最好"]):
                    task.parsed_params["quality_requirement"] = "high"
                    task.confirmed_params["quality_requirement"] = "high"
                else:
                    task.parsed_params["quality_requirement"] = "standard"
                    task.confirmed_params["quality_requirement"] = "standard"

        # 重新评估
        has_type = "task_type" in task.parsed_params
        has_count = "item_count" in task.parsed_params
        has_pref = "quality_requirement" in task.parsed_params or "budget_rmb" in task.parsed_params
        filled = sum([has_type, has_count, has_pref])

        if filled >= 2 or task.clarification_round >= 3:
            task.clarification_state = ClarificationState.SATISFIED
            task.needs_clarification = False
            task.clarity = ClarityLevel.CLEAR
            task.confidence = min(0.95, 0.6 + filled * 0.15)
        else:
            task.clarification_state = ClarificationState.ASKING
            # 生成下一个问题
            task.questions = self.generate_questions(task, max_questions=1)

        return task


# ============================================================
# [5] PreTaskOrchestrator — 主编排器（Agent 可控）
# ============================================================

class PreTaskOrchestrator:
    """Pre-task 层编排器，Agent 可以通过 mode 参数控制行为。"""

    def __init__(self) -> None:
        self.preflight = PromptPreflight()
        self.skill_router = SkillRouter()
        self.enhancer = ContextEnhancer()
        self.clarifier = ClarificationManager()

    def analyze(
        self,
        message: str,
        user_preference: dict[str, Any] | None = None,
        greenflex_online: bool = True,
        mode: PreTaskMode = PreTaskMode.AUTO,
        existing_params: dict[str, Any] | None = None,
    ) -> EnhancedTask:
        """分析用户消息。

        Args:
            mode: Agent 可控的运行模式
            existing_params: 已有的参数（从历史对话或上一轮澄清中获得）
        """
        result = EnhancedTask(original_message=message, mode=mode)

        # SKIP 模式：完全跳过
        if mode == PreTaskMode.SKIP:
            result.clarity = ClarityLevel.CLEAR
            result.needs_clarification = False
            result.confidence = 0.5
            result.clarification_state = ClarificationState.SKIPPED
            return result

        # 检测用户意图中的模式控制
        detected_mode = self.preflight.detect_mode(message)
        if detected_mode == PreTaskMode.SKIP:
            result.mode = PreTaskMode.SKIP
            result.clarity = ClarityLevel.CLEAR
            result.needs_clarification = False
            result.confidence = 0.5
            result.clarification_state = ClarificationState.SKIPPED
            return result
        if detected_mode == PreTaskMode.STRICT and mode == PreTaskMode.AUTO:
            result.mode = PreTaskMode.STRICT

        # 确定性检查
        score, clarity, risk, risk_notes, parsed, better_example = self.preflight.check(message)
        result.quality_score = score
        result.clarity = clarity
        result.risk = risk
        result.risk_notes = risk_notes
        result.better_example = better_example

        # 合并已有参数（历史对话/上一轮澄清）
        if existing_params:
            for k, v in existing_params.items():
                if k not in parsed:
                    parsed[k] = v

        result.parsed_params = parsed
        result.task_type = parsed.get("task_type", "general")

        # Skill 路由
        result.skills = self.skill_router.route(
            message, task_type=result.task_type, top_k=5, parsed_params=result.parsed_params
        )

        # 上下文增强
        enhanced_prompt, merged_params = self.enhancer.enhance(
            message, parsed, result.task_type, user_preference
        )
        result.enhanced_prompt = enhanced_prompt
        result.parsed_params = merged_params

        # RELAXED 模式：降低澄清门槛
        if mode == PreTaskMode.RELAXED:
            if clarity == ClarityLevel.NEEDS_CLARIFICATION:
                clarity = ClarityLevel.CLEAR
                result.clarity = ClarityLevel.CLEAR

        # 决定是否需要澄清
        if mode == PreTaskMode.STRICT and result.task_type != "knowledge_qa":
            # 严格模式：即使清晰也确认关键参数
            result.needs_clarification = True
            result.confidence = min(result.confidence, 0.7)
            result.clarification_state = ClarificationState.ASKING
            result.questions = self.clarifier.generate_questions(result, max_questions=3)
        elif clarity == ClarityLevel.VAGUE:
            result.needs_clarification = True
            result.confidence = 0.3
            result.clarification_state = ClarificationState.ASKING
            result.questions = self.clarifier.generate_questions(result, max_questions=1)
        elif clarity == ClarityLevel.NEEDS_CLARIFICATION and mode != PreTaskMode.RELAXED:
            result.needs_clarification = True
            result.confidence = 0.6
            result.clarification_state = ClarificationState.ASKING
            result.questions = self.clarifier.generate_questions(result, max_questions=1)
        else:
            result.confidence = 0.9
            result.clarification_state = ClarificationState.SATISFIED

        # 前置条件检查
        result.precheck = self._check_prerequisites(greenflex_online, result.skills)

        return result

    def continue_clarification(self, task: EnhancedTask, answer: str) -> EnhancedTask:
        """处理用户的澄清回答，继续澄清流程。"""
        return self.clarifier.process_answer(task, answer)

    def _check_prerequisites(self, greenflex_online: bool, skills: list[SkillRecommendation]) -> PreCheckResult:
        result = PreCheckResult()
        result.greenflex_online = greenflex_online
        if not greenflex_online:
            result.blockers.append("GreenFlex 后端未连接，请先启动服务。")
        cloud_skills = [s for s in skills if s.skill_id == "model_cloud_api"]
        if cloud_skills:
            result.warnings.append("复杂任务可能需要云端模型 API，请确认已配置 API Key。")
        batch_skills = [s for s in skills if s.skill_id == "platform_batch"]
        if batch_skills:
            result.warnings.append("批量任务建议先试跑几条确认效果，再全量执行。")
        return result

    def format_clarification_message(self, task: EnhancedTask) -> str:
        """格式化澄清消息。"""
        lines = []
        if task.quality_score.total < 50:
            lines.append("我想先确认一下，这样能给你更准确的推荐：")
        else:
            lines.append("了解了，再确认一下：")
        lines.append("")

        for i, q in enumerate(task.questions, 1):
            lines.append(f"{i}. {q.question}")
            for opt in q.options:
                lines.append(f"   - {opt}")
            lines.append("")

        if task.better_example:
            lines.append("---")
            lines.append(f"💡 {task.better_example}")
            lines.append("")

        if task.skills:
            top_skills = task.skills[:3]
            lines.append("---")
            lines.append("根据你的需求，这些能力可能用得上：")
            for s in top_skills:
                lines.append(f"  - **{s.name}**：{s.description}")
                if s.install_hint:
                    lines.append(f"    {s.install_hint}")

        if task.risk_notes:
            lines.append("")
            lines.append("注意：")
            for note in task.risk_notes:
                lines.append(f"  - {note}")

        lines.append("")
        lines.append("（你也可以直接说「直接做」跳过确认）")

        return "\n".join(lines)

    def build_context_hint(self, task: EnhancedTask) -> str:
        """构建注入 LLM 上下文的 pre-task 信息。"""
        lines = ["[Pre-task 分析结果]"]
        lines.append(f"任务类型：{task.task_type}")
        lines.append(f"清晰度：{task.clarity.value}，置信度：{task.confidence:.0%}")

        # 参数状态分类
        confirmed = {}
        suggested = {}
        for k, v in task.parsed_params.items():
            if v is not None:
                if k in task.confirmed_params:
                    confirmed[k] = v
                else:
                    suggested[k] = v

        if confirmed:
            lines.append(f"已确认参数（可直接使用）：{confirmed}")
        if suggested:
            lines.append(f"建议参数（可参考或向用户确认）：{suggested}")

        missing = []
        if "task_type" not in task.parsed_params or task.parsed_params.get("task_type") in (None, "general"):
            missing.append("任务类型")
        if "item_count" not in task.parsed_params:
            missing.append("数据量")
        if missing and task.confidence < 0.7:
            lines.append(f"缺失关键信息：{', '.join(missing)}（建议向用户追问）")

        if task.skills:
            lines.append("")
            lines.append("相关能力推荐（请主动向用户提及）：")
            for s in task.skills[:4]:
                reason = f"（{s.reason}）" if hasattr(s, 'reason') and s.reason else ""
                lines.append(f"  - {s.name}（{s.category}）：{s.action}{reason}。{s.install_hint}")

        if task.precheck.warnings:
            lines.append("")
            lines.append("注意事项：")
            for w in task.precheck.warnings:
                lines.append(f"  - {w}")

        if task.risk_notes:
            lines.append("")
            lines.append("风险提示：")
            for n in task.risk_notes:
                lines.append(f"  - {n}")

        lines.append("")
        # 行动建议
        if task.confidence >= 0.8 and confirmed:
            lines.append("行动建议：参数已较完整，可直接调用 analyze_task（使用已确认参数），无需追问。")
        elif task.confidence >= 0.6:
            lines.append("行动建议：可调用 analyze_task 获取方案，同时可向用户补充确认缺失信息。")
        else:
            lines.append("行动建议：信息不足，建议先向用户追问关键信息再调用工具。")
        lines.append("调用 analyze_task 时优先使用已确认参数，主动向用户提及相关能力。")
        return "\n".join(lines)

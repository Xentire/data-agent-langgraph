# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""计划生成（Plan-and-Execute 的第一步）。

与 ReAct 的区别（也是这个项目选 Plan-and-Execute 的原因）：
ReAct 每一步都要模型重新决定"下一步做什么"，工具多、步数多时**路径不可控、成本不可预估**；
Plan-and-Execute 先一次性出计划、再机械执行，计划本身还能给人审。
数据分析场景里"计划"恰好是有业务价值、需要人确认的产物，所以 HITL 天然落在它和执行之间。

计划是 JSON 并且**流式下发**：用户能看到 JSON 一点点长出来，
比"转圈 15 秒突然出现一坨 JSON"体验好得多；代价是解析必须容忍半截输出（见 plan.parse_plan）。
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.domain.plan import nl2sql_plan, parse_plan
from app.graph.deps import GraphDeps
from app.graph.emit import emit, get_writer, stream_and_emit
from app.graph.prompts import render_question
from app.graph.state import AgentState

MSG_PLANNER = "planner"

log = get_logger(__name__)


def _empty_output_error(usage: LlmUsage) -> str:
    """模型一个字都没吐出来时的提示。

    思考型模型（qwen3 系列、deepseek-r1 等）会先把 `max_tokens` 花在思考上，
    额度用尽后正文为空、`finish_reason=length`。实测 `qwen3.7-flash` + `max_tokens=2000`
    思考要 2000~3100 tokens，流出来的 content 长度是 0。
    这种时候报"输出中没有找到 JSON 对象"会把人引去查模板、查模型，方向完全错。
    """
    return (
        "模型没有返回正文（本次 completion_tokens="
        f"{usage.completion_tokens}，额度可能被思考过程占满）。"
        "请把该模型的 max_tokens 调到 8000 以上，或关闭思考模式。"
    )


def _repair_hint(state: AgentState) -> str:
    if not state.get("plan_error"):
        return ""
    return (
        "## 上一版计划未通过校验，请只修正以下问题\n"
        f"{state.get('plan_error')}\n\n"
        "上一版计划：\n"
        f"{state.get('plan') or '无'}\n"
    )


def build_planner_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        writer = get_writer()
        # 口径假设拼进问题正文：计划必须按同一套口径拆步骤，否则 SQL 与报告会对不上
        question = render_question(
            state.get("canonical_query") or state.get("query", ""),
            state.get("assumptions") or "",
        )

        # NL2SQL-only：不调模型，直接构造单步计划（与原 Plan.nl2SqlPlan 行为一致）
        if state.get("nl2sql_only"):
            plan = nl2sql_plan(question)
            emit(writer, "token", node=NodeName.PLANNER, text=plan.model_dump_json(indent=2))
            return {"plan": plan.model_dump(), "total_steps": plan.total_steps, "plan_error": ""}

        prompt = await deps.prompt(
            state["agent_id"],
            MSG_PLANNER,
            question=question,
            schema=state.get("schema_text", ""),
            semantic_model="",
            evidence=state.get("evidence", ""),
            repair_hint=_repair_hint(state),
        )
        usage = LlmUsage()
        raw = await stream_and_emit(
            writer, NodeName.PLANNER, deps, state, to_messages(None, prompt), usage
        )
        if not raw.strip():
            # 空正文是"额度被思考吃光"这种配置问题，不是模板/模型选错，必须说清楚
            log.warning(
                "planner returned empty content: thread=%s agent=%s completion_tokens=%d",
                state.get("thread_id"),
                state.get("agent_id"),
                usage.completion_tokens,
            )
            return {
                "usage": [deps.usage_entry(NodeName.PLANNER, usage)],
                "plan_error": _empty_output_error(usage),
            }

        plan, error = parse_plan(raw)
        if plan is None and "{" in raw and not raw.rstrip().endswith("}"):
            # 半截 JSON 有两种形态：括号没闭合（rfind 找不到 "}"）或 json.loads 报错。
            # 两者都大概率是 max_tokens 用完，不点明的话只会看到"没有找到 JSON 对象"。
            error = f"{error}（输出在结尾前中断，可能被 max_tokens 截断）"
        out: dict[str, Any] = {"usage": [deps.usage_entry(NodeName.PLANNER, usage)]}
        if plan is None:
            # 解析失败不覆盖旧 plan：planner 重跑失败时，旧计划还能给上游做参考
            out["plan_error"] = error or "计划解析失败"
        else:
            out["plan"] = plan.model_dump()
            out["total_steps"] = plan.total_steps
            out["plan_error"] = ""
        return out

    return node

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""节点间共享的小工具（纯函数，便于单测）。

这里刻意只放"读状态 / 拼参数"这类无副作用的函数：
一旦某个工具函数里出现 HTTP 调用，checkpoint 重放时会把它再执行一遍。
"""

from __future__ import annotations

from typing import Any

from app.domain.gateway import SqlResult
from app.domain.plan import as_plan
from app.graph.parse import as_text
from app.graph.state import AgentState, StepResult

# 意图分类取值
ANALYSIS = "analysis"
CHITCHAT = "chitchat"
UNSUPPORTED = "unsupported"

# 结果集裁剪：给 UI 的行数与留给下游计算的行数分开控制
UI_ROWS = 50
SQL_MAX_ROWS = 200


def normalize_intent(raw: str) -> str:
    """模型输出的意图归一到三种取值之一。

    判不准就当 ANALYSIS：宁可多跑一次分析，也不要把用户的正经问题误拒掉
    （误拒是用户能感知的错误，多跑一次只是慢一点）。
    """
    text = (raw or "").strip().lower()
    for candidate in (ANALYSIS, CHITCHAT, UNSUPPORTED):
        if candidate in text:
            return candidate
    return ANALYSIS


def current_instruction(state: AgentState) -> str:
    """当前步骤的指令：plan 里有就用步骤的，没有就退回原始问题。"""
    plan = as_plan(state.get("plan"))
    if plan is None:
        return state.get("canonical_query") or state.get("query", "")
    step = plan.step_at(int(state.get("current_step") or 1))
    return step.tool_parameters.instruction if step else ""


def last_sql_result(state: AgentState) -> SqlResult | None:
    """state 里的 sql_result 是 dict（要能进 checkpoint），这里还原成对象方便用。"""
    payload = state.get("sql_result") or {}
    if not payload:
        return None
    return SqlResult(
        columns=list(payload.get("columns") or []),
        rows=list(payload.get("rows") or []),
        truncated=bool(payload.get("truncated")),
        elapsed_ms=int(payload.get("elapsedMs") or 0),
        error=payload.get("error"),
    )


def step_result(state: AgentState, **fields: Any) -> StepResult:
    """构造一条步骤结果。summary 必须截断——它会被拼进后续 prompt。"""
    return StepResult(
        step=int(state.get("current_step") or 0),
        node=str(fields.pop("node", "")),
        ok=bool(fields.pop("ok", True)),
        summary=as_text(fields.pop("summary", ""), 800),
        **fields,
    )

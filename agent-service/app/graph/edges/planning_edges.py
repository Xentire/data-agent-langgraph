# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Plan-and-Execute 主干的条件边：计划修复环 / HITL 分流 / 步骤分派。

三处跳转的语义要分清：

- `plan_validate` -> PLANNER：**机器自己发现**。计划通不过规则，让模型重写。
- `human_review` -> PLANNER：**人类否决**。修改意见已经在 `human_decision.content` 里。
- `executor` -> SQL/PYTHON/REPORT：**步骤分派**。这一步不判断对错，只按计划取指令。

两处"回 PLANNER"最终都要再过一次 `human_review`，
所以一次故意会话的等待次数上限就是 `max_plan_repair` + 人工拒绝次数。
"""

from __future__ import annotations

from app.domain.names import END, NodeName
from app.domain.plan import as_plan
from app.graph.state import AgentState

# 与 Settings.max_plan_repair 一致的重试上限（这里不用 deps 是因为它是纯状态判定函数）
MAX_HUMAN_REJECT = 3


def route_after_plan_validate(state: AgentState) -> str:
    if not state.get("plan_error"):
        return NodeName.HUMAN_REVIEW if state.get("human_review") else NodeName.EXECUTOR
    # 超过修复上限时 validate 已经写好 final_answer，直接收尾
    return END if state.get("final_answer") else NodeName.PLANNER


def route_after_human_review(state: AgentState) -> str:
    decision = state.get("human_decision") or {}
    if decision.get("approved"):
        return NodeName.EXECUTOR
    return END if int(state.get("plan_repair_count") or 0) > MAX_HUMAN_REJECT else NodeName.PLANNER


def route_from_executor(state: AgentState) -> str:
    """按当前步骤的工具类型分派。计划跑完返回 None -> END。"""
    plan = as_plan(state.get("plan"))
    if plan is None:
        return END
    node = plan.next_node(int(state.get("current_step") or 0))
    return node or END

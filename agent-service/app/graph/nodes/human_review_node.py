# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""人工确认（HITL）——整条链路里唯一会中断的节点。

用 `interrupt(payload)` 而不是 `interrupt_before(node)`：

- `interrupt_before` 是"进节点前暂停"，恢复时要靠图的位置判断恢复哪里，
  跨语言复刻（Java 那套 `HumanFeedbackNode`）极易写错，而且一个节点只能有一个暂停点。
- `interrupt()` 是**节点里的一个值**：图在此挂起，checkpoint 落 Redis，HTTP 连接可以安全关闭；
  恢复时 `Command(resume=...)` 的载荷直接成为 `interrupt()` 的返回值。
  语义是"这个函数返回什么由人类决定"，不需要理解 checkpoint 结构。

被拒绝时的处理：把用户的原话当作下一轮 planner 的修复建议。
这是 HITL 的价值所在——不是简单的"同意/放弃"，而是把人的判断重新灌回模型。
"""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt

from app.domain.plan import as_plan
from app.graph.deps import GraphDeps
from app.graph.state import AgentState

MAX_REPAIR_HINT = 800


def _normalize(decision: Any) -> tuple[bool, bool, str]:
    """把 resume 载荷归一到 (approved, rejected, content)。

    同时兼容两种写法（Java 侧目前发 `rejectedPlan`，历史版本发 `rejected_plan`），
    兼容成本很低，不值得为此做一次协议升级。
    """
    if isinstance(decision, dict):
        approved = bool(decision.get("approved", decision.get("feedback", True)))
        rejected = bool(decision.get("rejectedPlan") or decision.get("rejected_plan") or not approved)
        content = str(decision.get("content") or decision.get("feedback_content") or "")
    else:
        approved, rejected, content = bool(decision), not bool(decision), ""
    return approved, rejected, content[:MAX_REPAIR_HINT]


def build_human_review_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        if not state.get("human_review"):
            # 没开人工确认时不要挂起：保持 executor 前面的状态干净
            return {"human_decision": {"approved": True, "skipped": True}}

        plan = as_plan(state.get("plan"))
        payload = {
            "type": "plan_review",
            "threadId": state.get("thread_id"),
            "plan": plan.model_dump() if plan else {},
            "totalSteps": plan.total_steps if plan else 0,
            "thought": plan.thought_process if plan else "",
        }
        decision = interrupt(payload)
        approved, rejected, content = _normalize(decision)

        if approved and not rejected:
            return {"human_decision": {"approved": True, "content": content}}

        return {
            "human_decision": {"approved": False, "content": content},
            "plan_error": content or "计划被用户拒绝",
            "plan_repair_count": int(state.get("plan_repair_count") or 0) + 1,
            # 清空旧计划：下一轮 planner 要重新生成，留着会让 executor 走到已废弃的步骤
            "plan": {},
            "current_step": 0,
            "total_steps": 0,
        }

    return node

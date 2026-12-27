# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""计划推进器：整个图里最便宜的节点（不调模型、不碰 IO）。

它只做两件事：把步骤指针 +1、**给新步骤一份干净的重试预算**，然后让条件边决定下一步去哪。
把它单独拎出来是为了让"循环"显式可见——executor 是唯一的回边汇聚点，
SQL/Python 分支跑完都要回到这里，而不是各自 if/else 决定下一步。

为什么重试计数必须在每步重置：
`sql_retry` 是 reducer 之外的普通字段，只增不减。第 1 步把 3 次额度用完（最后一条 SQL
带着错误照样执行），第 2 步一进来 `sql_retry` 就是 3 —— `route_after_semantic` 与
`semantic_check` 的机械校验都会认为"已经没额度了"，于是**从第 2 步开始等于没有校验**。
表现为：只有第一个查询的同比口径被纠正，后面几个照样带着 `LAG(12)` 截窗口。
"""

from __future__ import annotations

from typing import Any

from app.domain.names import ToolName
from app.domain.plan import as_plan
from app.graph.deps import GraphDeps
from app.graph.state import AgentState


def build_executor_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        plan = as_plan(state.get("plan"))
        current = int(state.get("current_step") or 0) + 1
        if plan is None:
            return {"current_step": current}
        if not deps.settings.python_sandbox_enabled:
            # 沙箱不可用时整段跳过 Python 步骤（generate -> execute -> analyze 是一体的）。
            # 注意只推进指针，不改 plan：报告节点仍能看到原计划，只是没有 Python 产物。
            while (step := plan.step_at(current)) is not None \
                    and step.tool_to_use == ToolName.PYTHON_GENERATE:
                current += 1
        return {
            "current_step": current,
            "total_steps": plan.total_steps,
            # ---- 新步骤 = 新的重试预算（见模块注释） ----
            # `sql` 刻意**不清**：它是下一步 sql_generate 的 previous_sql，用来复用口径；
            # 清掉会让多步查询之间失去"上一步是怎么写的"这个上下文。
            "sql_error": "",
            "sql_retry": 0,
            "python_error": "",
            "python_retry": 0,
            "python_ok": False,
        }

    return node

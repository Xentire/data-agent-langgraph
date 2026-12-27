# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""计划校验：纯规则、不调模型（对应 Java 的 PlanValidateNode）。

这是整张图里最该有单测的地方——它决定"什么能被执行"。
规则故意保守：计划能不能跑，在进 executor 之前必须判死，
否则 executor 会在运行期抛错，前端只能看到一个莫名失败。
"""

from __future__ import annotations

from typing import Any

from app.domain.plan import as_plan
from app.graph.deps import GraphDeps
from app.graph.state import AgentState


def build_plan_validate_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        plan = as_plan(state.get("plan"))
        repair = int(state.get("plan_repair_count") or 0)
        errors = [state.get("plan_error") or "计划为空"] if plan is None else plan.validate()

        if not errors:
            return {"plan_error": "", "current_step": 0}

        new_repair = repair + 1
        out: dict[str, Any] = {"plan_error": "；".join(errors), "plan_repair_count": new_repair}
        if new_repair > deps.settings.max_plan_repair:
            out["final_answer"] = (
                "连续多次没能生成可执行的计划，先停下来。\n\n"
                f"最后一次的问题：{'；'.join(errors)}\n\n"
                "建议缩小问题范围，或者先确认数据源里有没有对应的表和字段。"
            )
        return out

    return node

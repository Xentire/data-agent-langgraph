# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""前置阶段的条件边：每一条都是一次"要不要继续"的判断。

条件边单独成文件的理由：**这是图里最容易写错、也最难调试的部分**。
一个路由函数返回错节点，表现出来的是"莫名其妙跑偏"或"死循环"，日志上却看不出来。
集中放在一起后，可以按阶段 review，也方便给每个分支写单测。

规则：返回值必须是 `build.py` 里显式声明过的节点常量 ——
LangGraph 的 path map 不完整时行为未定义，宁可在代码中写死。
"""

from __future__ import annotations

from app.domain.names import END, NodeName
from app.graph.deps import GraphDeps
from app.graph.nodes.common import ANALYSIS
from app.graph.state import AgentState


def route_after_intent(state: AgentState) -> str:
    """只有 analysis 才往下走；寒暄与超纲已经在节点里写好 final_answer。"""
    return NodeName.EVIDENCE if state.get("intent") == ANALYSIS else END


def build_route_after_relation(deps: GraphDeps):
    """关系校验失败 -> 回 schema_recall 扩大召回重试；次数用尽 -> 结束。"""

    def route(state: AgentState) -> str:
        if state.get("relation_ok"):
            return NodeName.FEASIBILITY
        if int(state.get("relation_retry") or 0) <= deps.settings.max_relation_retry:
            return NodeName.SCHEMA_RECALL
        return END

    return route


def route_after_feasibility(state: AgentState) -> str:
    return NodeName.PLANNER if state.get("feasible") else END

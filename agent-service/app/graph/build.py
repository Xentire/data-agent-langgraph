# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""图装配：**整个项目里唯一能看到全貌的地方**。

一张图 = 一次「理解 → 计划 → 人工确认 → 分步执行 → 报告」。
所有分支都在 `add_conditional_edges` 的 path map 里显式列出，**不用 lambda 拼字符串**：
这样 `graph.get_graph().draw_mermaid()` 能画出可读的分支，review 时一眼看出哪些地方成环。

环是刻意的（计划修复、SQL 重试、Python 重试、executor 回边），
所以必须在 config 里设 `recursion_limit`，否则一个 bug 就是无界循环。

这个文件只做装配，不含任何业务判断 —— 判断在 `edges/` 里，动作在 `nodes/` 里。
"""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.domain.names import END, NodeName
from app.graph.deps import GraphDeps
from app.graph.edges import execution_edges, planning_edges, prepare_edges
from app.graph.nodes import (
    build_evidence_node,
    build_executor_node,
    build_feasibility_node,
    build_human_review_node,
    build_intent_node,
    build_plan_validate_node,
    build_planner_node,
    build_python_analyze_node,
    build_python_execute_node,
    build_python_generate_node,
    build_query_enhance_node,
    build_report_node,
    build_schema_recall_node,
    build_semantic_check_node,
    build_sql_execute_node,
    build_sql_generate_node,
    build_table_relation_node,
)
from app.graph.state import AgentState

# 硬上限：一次 run 最多 60 个 superstep。
# 估算依据：8 步计划 × (SQL/Python 各 3 次重试 + analyze) + 计划修复环，
# 正常情况下远小于此，留足余量但不让它无限膨胀。
RECURSION_LIMIT = 60


def build_graph(deps: GraphDeps, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    g: StateGraph = StateGraph(AgentState)

    # ---------------- 阶段一：理解 ---------------- #
    g.add_node(NodeName.INTENT, build_intent_node(deps))
    g.add_node(NodeName.EVIDENCE, build_evidence_node(deps))
    g.add_node(NodeName.QUERY_ENHANCE, build_query_enhance_node(deps))
    g.add_node(NodeName.SCHEMA_RECALL, build_schema_recall_node(deps))
    g.add_node(NodeName.TABLE_RELATION, build_table_relation_node(deps))
    g.add_node(NodeName.FEASIBILITY, build_feasibility_node(deps))

    # ---------------- 阶段二：计划 ---------------- #
    g.add_node(NodeName.PLANNER, build_planner_node(deps))
    g.add_node(NodeName.PLAN_VALIDATE, build_plan_validate_node(deps))
    g.add_node(NodeName.HUMAN_REVIEW, build_human_review_node(deps))
    g.add_node(NodeName.EXECUTOR, build_executor_node(deps))

    # ---------------- 阶段三：执行 ---------------- #
    g.add_node(NodeName.SQL_GENERATE, build_sql_generate_node(deps))
    g.add_node(NodeName.SEMANTIC_CHECK, build_semantic_check_node(deps))
    g.add_node(NodeName.SQL_EXECUTE, build_sql_execute_node(deps))
    g.add_node(NodeName.PYTHON_GENERATE, build_python_generate_node(deps))
    g.add_node(NodeName.PYTHON_EXECUTE, build_python_execute_node(deps))
    g.add_node(NodeName.PYTHON_ANALYZE, build_python_analyze_node(deps))

    # ---------------- 阶段四：交付 ---------------- #
    g.add_node(NodeName.REPORT, build_report_node(deps))

    # ---------------- 边：理解 ---------------- #
    g.add_edge(START, NodeName.INTENT)
    g.add_conditional_edges(
        NodeName.INTENT, prepare_edges.route_after_intent, [NodeName.EVIDENCE, END]
    )
    g.add_edge(NodeName.EVIDENCE, NodeName.QUERY_ENHANCE)
    g.add_edge(NodeName.QUERY_ENHANCE, NodeName.SCHEMA_RECALL)
    g.add_edge(NodeName.SCHEMA_RECALL, NodeName.TABLE_RELATION)
    g.add_conditional_edges(
        NodeName.TABLE_RELATION,
        prepare_edges.build_route_after_relation(deps),
        [NodeName.SCHEMA_RECALL, NodeName.FEASIBILITY, END],
    )
    g.add_conditional_edges(
        NodeName.FEASIBILITY,
        prepare_edges.route_after_feasibility,
        [NodeName.PLANNER, END],
    )

    # ---------------- 边：计划与人工确认 ---------------- #
    g.add_edge(NodeName.PLANNER, NodeName.PLAN_VALIDATE)
    g.add_conditional_edges(
        NodeName.PLAN_VALIDATE,
        planning_edges.route_after_plan_validate,
        [NodeName.PLANNER, NodeName.HUMAN_REVIEW, NodeName.EXECUTOR, END],
    )
    g.add_conditional_edges(
        NodeName.HUMAN_REVIEW,
        planning_edges.route_after_human_review,
        [NodeName.PLANNER, NodeName.EXECUTOR, END],
    )

    # ---------------- 边：执行（executor 是唯一的回边汇聚点） ---------------- #
    g.add_conditional_edges(
        NodeName.EXECUTOR,
        planning_edges.route_from_executor,
        [NodeName.SQL_GENERATE, NodeName.PYTHON_GENERATE, NodeName.REPORT, END],
    )

    g.add_edge(NodeName.SQL_GENERATE, NodeName.SEMANTIC_CHECK)
    g.add_conditional_edges(
        NodeName.SEMANTIC_CHECK,
        execution_edges.build_route_after_semantic(deps),
        [NodeName.SQL_GENERATE, NodeName.SQL_EXECUTE, END],
    )
    g.add_conditional_edges(
        NodeName.SQL_EXECUTE,
        execution_edges.build_route_after_sql_execute(deps),
        [NodeName.SQL_GENERATE, NodeName.EXECUTOR],
    )

    g.add_edge(NodeName.PYTHON_GENERATE, NodeName.PYTHON_EXECUTE)
    g.add_conditional_edges(
        NodeName.PYTHON_EXECUTE,
        execution_edges.build_route_after_python_execute(deps),
        [NodeName.PYTHON_GENERATE, NodeName.PYTHON_ANALYZE],
    )
    g.add_edge(NodeName.PYTHON_ANALYZE, NodeName.EXECUTOR)

    g.add_edge(NodeName.REPORT, END)

    # interrupt() 需要 checkpointer 才能挂起/恢复；没有它编译会直接报错（这是好事，早失败）
    return g.compile(checkpointer=checkpointer)


def mermaid(deps: GraphDeps, checkpointer: BaseCheckpointSaver) -> str:
    """给文档/单测用的图结构导出。"""
    return build_graph(deps, checkpointer).get_graph().draw_mermaid()

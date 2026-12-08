# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""节点工厂汇总。

约定：**一个节点一个文件**，文件名 = 节点名 + `_node`。
每个文件只导出一个 `build_xxx_node(deps)` 工厂，内部闭包持有依赖。

为什么不直接写 async def 然后用 functools.partial：
工厂形式让"这个节点依赖什么"在 `build.py` 里一眼可见（依赖都集中在 GraphDeps），
而 partial 会让每个节点各自揣着不同的依赖，很快就没人知道哪些节点能碰 HTTP 了。

共享的纯函数放 `common.py`，不要塞进某个节点文件——那会造成奇怪的 import 方向。
"""

from __future__ import annotations

from app.graph.nodes.evidence_node import build_evidence_node
from app.graph.nodes.executor_node import build_executor_node
from app.graph.nodes.feasibility_node import build_feasibility_node
from app.graph.nodes.human_review_node import build_human_review_node
from app.graph.nodes.intent_node import build_intent_node
from app.graph.nodes.plan_validate_node import build_plan_validate_node
from app.graph.nodes.planner_node import build_planner_node
from app.graph.nodes.python_analyze_node import build_python_analyze_node
from app.graph.nodes.python_execute_node import build_python_execute_node
from app.graph.nodes.python_generate_node import build_python_generate_node
from app.graph.nodes.query_enhance_node import build_query_enhance_node
from app.graph.nodes.report_node import build_report_node
from app.graph.nodes.schema_recall_node import build_schema_recall_node
from app.graph.nodes.semantic_check_node import build_semantic_check_node
from app.graph.nodes.sql_execute_node import build_sql_execute_node
from app.graph.nodes.sql_generate_node import build_sql_generate_node
from app.graph.nodes.table_relation_node import build_table_relation_node

__all__ = [
    "build_evidence_node",
    "build_executor_node",
    "build_feasibility_node",
    "build_human_review_node",
    "build_intent_node",
    "build_plan_validate_node",
    "build_planner_node",
    "build_python_analyze_node",
    "build_python_execute_node",
    "build_python_generate_node",
    "build_query_enhance_node",
    "build_report_node",
    "build_schema_recall_node",
    "build_semantic_check_node",
    "build_sql_execute_node",
    "build_sql_generate_node",
    "build_table_relation_node",
]

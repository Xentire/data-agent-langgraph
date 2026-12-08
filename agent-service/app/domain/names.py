# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""节点 / 工具名常量（对应 Java 的 `constant/Constant.java`）。

这些名字同时也是**图节点名**，出现在 `node.output.node` 与 checkpoint 的 `next` 里，
所以必须与 Java 侧 `Constant` 的语义保持一致（不是字节一致，是两个大模型都能看懂的映射）。

放在 domain 而不是 graph：
`graph` 依赖 `domain`，反过来不行。节点名会被 service（状态快照）与 domain（计划调度）同时引用。
"""

from __future__ import annotations

from enum import StrEnum

START = "__start__"
END = "__end__"


class NodeName(StrEnum):
    INTENT = "intent"
    EVIDENCE = "evidence"
    QUERY_ENHANCE = "query_enhance"
    SCHEMA_RECALL = "schema_recall"
    TABLE_RELATION = "table_relation"
    FEASIBILITY = "feasibility"
    PLANNER = "planner"
    PLAN_VALIDATE = "plan_validate"
    HUMAN_REVIEW = "human_review"
    EXECUTOR = "executor"
    SQL_GENERATE = "sql_generate"
    SEMANTIC_CHECK = "semantic_check"
    SQL_EXECUTE = "sql_execute"
    PYTHON_GENERATE = "python_generate"
    PYTHON_EXECUTE = "python_execute"
    PYTHON_ANALYZE = "python_analyze"
    REPORT = "report"


class ToolName(StrEnum):
    """Planner 输出 `tool_to_use` 的取值，与 Java `Constant.*_NODE` 对齐。"""

    SQL_GENERATE = "SQL_GENERATE_NODE"
    PYTHON_GENERATE = "PYTHON_GENERATE_NODE"
    REPORT_GENERATOR = "REPORT_GENERATOR_NODE"


# Planner 的 tool_to_use -> 图节点
TOOL_TO_NODE: dict[str, str] = {
    ToolName.SQL_GENERATE: NodeName.SQL_GENERATE,
    ToolName.PYTHON_GENERATE: NodeName.PYTHON_GENERATE,
    ToolName.REPORT_GENERATOR: NodeName.REPORT,
}

# 终止性节点：执行完不需要回 executor
TERMINAL_STEPS = {NodeName.REPORT}

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""执行阶段的条件边：SQL 与 Python 的重试策略。

关键区别：

- **SQL 失败了就重新生成 SQL**（不是重跑同一条）：错误的 SQL 重跑一万次还是同样的错。
  所以 semantic_check / sql_execute 出错都回到 `sql_generate`，而不是回到自己。
- **Python 失败先重试生成**，重试用尽再进 `python_analyze` 降级：
  让分析师模型基于失败信息给结论。用户能接受"这步没算出来"，接受不了"页面没反应"。

两者都不允许无限重试：上限来自 Settings，超过就把失败写进 step_results 让报告说明原因，
而不是让图在这里打转。
"""

from __future__ import annotations

from app.domain.names import END, NodeName
from app.graph.deps import GraphDeps
from app.graph.state import AgentState


def build_route_after_semantic(deps: GraphDeps):
    def route(state: AgentState) -> str:
        if state.get("sql_error") and int(state.get("sql_retry") or 0) <= deps.settings.max_sql_retry:
            return NodeName.SQL_GENERATE
        return END if state.get("sql_error") else NodeName.SQL_EXECUTE

    return route


def build_route_after_sql_execute(deps: GraphDeps):
    def route(state: AgentState) -> str:
        if state.get("sql_error"):
            if int(state.get("sql_retry") or 0) <= deps.settings.max_sql_retry:
                return NodeName.SQL_GENERATE
            # 重试用尽：记录失败并回到 executor 继续下一步（让报告说明这一步为什么失败）
            return NodeName.EXECUTOR
        return NodeName.EXECUTOR

    return route


def build_route_after_python_execute(deps: GraphDeps):
    def route(state: AgentState) -> str:
        if state.get("python_ok"):
            return NodeName.PYTHON_ANALYZE
        if int(state.get("python_retry") or 0) <= deps.settings.max_python_retry:
            return NodeName.PYTHON_GENERATE
        return NodeName.PYTHON_ANALYZE  # 降级：仍然让分析师基于失败信息给结论

    return route

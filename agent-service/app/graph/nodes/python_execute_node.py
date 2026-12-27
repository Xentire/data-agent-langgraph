# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""沙箱执行 Python（对应 Java 的 PythonExecuteNode）。

数据通过 **stdin 传入**而不是让代码连库：沙箱里没有数据源连接串，
就算模型写出 `import socket` 也拿不到业务数据（网络策略在 Java 侧的沙箱里兜底）。

约定：代码只在 stdout 打一行 JSON。解析不出来也不算失败——
下游 `python_analyze` 会把 stdout 原文喂给模型去解读。
"""

from __future__ import annotations

import json
from typing import Any

from app.domain.gateway import GatewayError
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.nodes.common import last_sql_result
from app.graph.parse import json_object
from app.graph.state import AgentState

MAX_STDOUT = 4000
MAX_ERROR = 800


def build_python_execute_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        last = last_sql_result(state)
        stdin = json.dumps(
            {"columns": last.columns if last else [], "rows": last.rows if last else []},
            ensure_ascii=False,
            default=str,
        )
        try:
            result = await deps.gateway.execute_python(
                state["agent_id"], state.get("python_code", ""), stdin
            )
        except GatewayError as exc:
            return {
                "python_ok": False,
                "python_error": f"沙箱通道异常：{exc}",
                "python_retry": int(state.get("python_retry") or 0) + 1,
                "node_errors": [{"node": NodeName.PYTHON_EXECUTE, "error": exc.code}],
            }

        if not result.ok:
            return {
                "python_ok": False,
                "python_error": (result.error or result.stderr or "代码执行失败")[:MAX_ERROR],
                "python_retry": int(state.get("python_retry") or 0) + 1,
            }

        parsed = json_object(result.stdout)
        return {
            "python_ok": True,
            "python_retry": 0,
            "python_error": "",
            "python_result": {"raw": result.stdout[:MAX_STDOUT], "parsed": parsed or {}},
        }

    return node

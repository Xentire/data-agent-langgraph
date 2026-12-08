# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""表结构召回（对应 Java 的 SchemaRecallNode）。

召回走的是 Java 的向量/语义检索：表越多越要 top-k 截断，
把 500 张表的 DDL 全塞进 prompt 只会让模型找不到重点、还更贵。
失败时**记录 node_errors 而不是抛异常**：让链路走到关系校验，
由它给出"数据源没配好"的人话提示。
"""

from __future__ import annotations

from typing import Any

from app.domain.gateway import GatewayError
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.state import AgentState


def build_schema_recall_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        top_k = int(state.get("schema_top_k") or 10)
        try:
            schema_text = await deps.gateway.recall_schema(
                state["agent_id"], state.get("canonical_query") or state.get("query", ""), top_k
            )
        except GatewayError as exc:
            return {
                "schema_text": "",
                "node_errors": [{"node": NodeName.SCHEMA_RECALL, "error": exc.code}],
            }
        return {"schema_text": schema_text}

    return node

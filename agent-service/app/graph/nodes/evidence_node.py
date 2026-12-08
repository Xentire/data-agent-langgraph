# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""业务知识召回（对应 Java 的 KnowledgeRecallNode）。

召回到的"口径"直接决定 SQL 写得对不对（比如"营收"到底含不含税），
所以这一步失败**不做降级重试，但也不阻断**：没有业务知识也能出 SQL，只是口径风险高一些。
选择不阻断是刻意的：知识库没配置是常态，不该让整个 Agent 不可用。
"""

from __future__ import annotations

from typing import Any

from app.domain.gateway import GatewayError
from app.graph.deps import GraphDeps
from app.graph.state import AgentState


def build_evidence_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        try:
            evidence = await deps.gateway.recall_knowledge(
                state["agent_id"], state.get("canonical_query") or state.get("query", "")
            )
        except GatewayError:
            evidence = ""
        return {"evidence": evidence}

    return node

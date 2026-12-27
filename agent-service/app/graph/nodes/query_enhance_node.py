# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""多轮问题改写（对应 Java 的 QueryEnhanceNode）。

只在真的有历史时才调模型：单轮问答跑一次 LLM 改写纯属浪费，
而且改写偶尔会把用户的精确指令"润色"丢。
"""

from __future__ import annotations

from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.prompts import local
from app.graph.state import AgentState


def build_query_enhance_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        history = state.get("multi_turn_context") or ""
        query = state.get("query", "")
        if not history.strip():
            return {"canonical_query": query}

        usage = LlmUsage()
        raw = await deps.complete(
            state,
            to_messages(None, local("rewrite", history=history, query=query)),
            usage,
            temperature=0,
        )
        canonical = raw.strip().strip('"') or query
        return {
            "canonical_query": canonical,
            "usage": [deps.usage_entry(NodeName.QUERY_ENHANCE, usage)],
        }

    return node

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""意图识别：一次分析的第一个关口，决定"要不要往下跑"。

三种结局：
- analysis  -> 走完整链路
- chitchat  -> 直接流式回一句，不碰数据源
- unsupported -> 给固定话术，说明能力边界

这一步省下的不是时间，是钱：把寒暄和越界问题挡掉，后面的召回/计划/执行都不会发生。
"""

from __future__ import annotations

from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.emit import get_writer, stream_and_emit
from app.graph.nodes.common import ANALYSIS, UNSUPPORTED, normalize_intent
from app.graph.prompts import local
from app.graph.state import AgentState

_CHITCHAT_SYSTEM = "你是数据智能助手，用一两句话自然回应，不要提数据库和 SQL。"
_UNSUPPORTED_REPLY = "这个问题超出我的能力范围：我只做数据库查询与数据分析。可以换个和数据相关的问题试试。"


def build_intent_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        usage = LlmUsage()
        # 分类用 temperature=0：这是判定不是创作，要稳定
        raw = await deps.complete(
            state,
            to_messages(None, local("intent", query=state.get("query", ""))),
            usage,
            temperature=0,
        )
        intent = normalize_intent(raw)
        out: dict[str, Any] = {
            "intent": intent,
            "usage": [deps.usage_entry(NodeName.INTENT, usage)],
        }
        if intent != ANALYSIS:
            if intent == UNSUPPORTED:
                out["final_answer"] = _UNSUPPORTED_REPLY
                return out

            # 寒暄：直接流式回一句，让打字效果和其他节点一致
            writer = get_writer()
            reply_usage = LlmUsage()
            answer = await stream_and_emit(
                writer,
                NodeName.INTENT,
                deps,
                state,
                to_messages(_CHITCHAT_SYSTEM, state.get("query", "")),
                reply_usage,
            )
            out["final_answer"] = answer
            out["usage"].append(deps.usage_entry(NodeName.INTENT, reply_usage))
        return out

    return node

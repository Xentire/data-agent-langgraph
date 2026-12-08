# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""归因分析（对应 Java 的 PythonAnalyzeNode）：把冷冰冰的计算结果讲成人话。

这是唯一"可以和失败共存"的节点：Python 执行失败时也会走到这里（路由兜底），
让模型基于错误信息给结论 + 建议，而不是把整个 run 判死。
用户能接受"这一步算不出来"，接受不了"页面毫无反应"。

**流式下发**：这是结论性文字，用户要看着它长出来，而不是等整段生成完。
"""

from __future__ import annotations

from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.emit import get_writer, stream_and_emit
from app.graph.nodes.common import current_instruction, step_result
from app.graph.prompts import local
from app.graph.state import AgentState

MAX_OUTPUT_CHARS = 4000


def build_python_analyze_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        usage = LlmUsage()
        analysis = await stream_and_emit(
            get_writer(),
            NodeName.PYTHON_ANALYZE,
            deps,
            state,
            to_messages(
                None,
                local(
                    "python-analyze",
                    instruction=current_instruction(state),
                    output=(state.get("python_result") or {}).get("raw", "")[:MAX_OUTPUT_CHARS],
                ),
            ),
            usage,
        )
        step = step_result(
            state,
            node=NodeName.PYTHON_ANALYZE,
            ok=bool(state.get("python_ok")),
            summary=analysis,
            error=state.get("python_error") or "",
        )
        return {
            "analysis": analysis,
            "step_results": [step],
            "usage": [deps.usage_entry(NodeName.PYTHON_ANALYZE, usage)],
        }

    return node

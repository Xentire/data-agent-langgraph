# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Python 分析代码生成（对应 Java 的 PythonGenerateNode）。

要给模型"数据样例"而不仅是字段名：只给 schema 的话，模型猜不出列的实际取值形态
（`'2026-01'` 还是 `202601`？金额是分还是元？），生成的代码大概率在第一步就崩。

同样**不逐 token 下发**：代码要整体可读（理由同 SQL）。
"""

from __future__ import annotations

from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.domain.text_type import strip_code_fence
from app.graph.deps import GraphDeps
from app.graph.emit import emit, get_writer
from app.graph.nodes.common import current_instruction, last_sql_result
from app.graph.prompts import local
from app.graph.state import AgentState

NO_DATA_HINT = "（上一步没有可用的 SQL 结果）"


def build_python_generate_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        last = last_sql_result(state)
        sample = last.preview(5) if last else NO_DATA_HINT

        error_hint = ""
        if state.get("python_error"):
            error_hint = local(
                "python_error",
                error=state.get("python_error"),
                code=state.get("python_code") or "",
            )

        prompt = await deps.prompt(
            state["agent_id"],
            "python-generator",
            instruction=current_instruction(state),
            sample=sample,
            error_hint=error_hint,
        )
        usage = LlmUsage()
        parts: list[str] = []
        async for delta in deps.stream(
            state, to_messages(None, prompt), usage, temperature=0
        ):
            parts.append(delta)
        code = strip_code_fence("".join(parts)).strip()

        emit(get_writer(), "token", node=NodeName.PYTHON_GENERATE, text=code, final=True)
        return {
            "python_code": code,
            "python_error": "",
            "usage": [deps.usage_entry(NodeName.PYTHON_GENERATE, usage)],
        }

    return node

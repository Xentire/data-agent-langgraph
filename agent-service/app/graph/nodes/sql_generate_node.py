# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""SQL 生成（对应 Java 的 SqlGenerateNode）。

**刻意不逐 token 下发**：代码块的价值在于"完整可读"，逐字打字反而干扰阅读；
而且一次下发可以顺手清掉 ``` 围栏（半截围栏会让前端渲染错乱）和结尾分号。

失败后再进这个节点时 `error_hint` 会带上上一次的错误 SQL ——
这里不能用 `last_sql_result`，那条是成功的结果。
"""

from __future__ import annotations

from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.domain.text_type import strip_code_fence
from app.graph.deps import GraphDeps
from app.graph.emit import emit, get_writer
from app.graph.nodes.common import current_instruction
from app.graph.prompts import local
from app.graph.state import AgentState


def build_sql_generate_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        usage = LlmUsage()
        error_hint = ""
        if state.get("sql_error"):
            error_hint = local(
                "sql_error", error=state.get("sql_error"), failed_sql=state.get("sql") or ""
            )

        prompt = await deps.prompt(
            state["agent_id"],
            "sql-generator",
            dialect=state.get("dialect", "MySQL"),
            instruction=current_instruction(state),
            schema=state.get("schema_text", ""),
            previous_sql=state.get("sql") or "",
            error_hint=error_hint,
        )

        parts: list[str] = []
        async for delta in deps.stream(
            state, to_messages(None, prompt), usage, temperature=0
        ):
            parts.append(delta)
        # 统一剥掉结尾分号：有些执行端不接受，且拼接(CTE/UNION)时它一定多余
        sql = strip_code_fence("".join(parts)).rstrip(";").strip()

        emit(get_writer(), "token", node=NodeName.SQL_GENERATE, text=sql, final=True)
        return {
            "sql": sql,
            "sql_error": "",
            "usage": [deps.usage_entry(NodeName.SQL_GENERATE, usage)],
        }

    return node

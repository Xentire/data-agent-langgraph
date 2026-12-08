# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""表关系校验（对应 Java 的 TableRelationNode）。

回答一个问题：**召回到的这些表，能不能 join 起来回答问题？**
这一步挡的是"SQL 语法正确但语义荒谬"的经典失败——模型会硬拼一个笛卡尔积再自信地给结论。

没有 schema 时不调模型，直接判否：没有表可连是确定的事实，问模型也是同一个答案。
"""

from __future__ import annotations

from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.parse import as_bool, as_text, json_object
from app.graph.prompts import local
from app.graph.state import AgentState


def build_table_relation_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        schema_text = state.get("schema_text") or ""
        if not schema_text.strip():
            # 也要把 relation_retry 往上加：否则条件边看到 retry 永远是 0，
            # 会一直在 schema_recall <-> table_relation 之间打转，直到 recursion_limit 报错，
            # 用户看到的是一句 GraphRecursionError 而不是"你没绑数据源"。
            retry = int(state.get("relation_retry") or 0) + 1
            reason = "没有召回到可用的表结构，可能是该智能体还没有绑定数据源或语义模型"
            blocked: dict[str, Any] = {
                "relation_ok": False,
                "reject_reason": reason,
                "relation_retry": retry,
            }
            if retry > deps.settings.max_relation_retry:
                blocked["final_answer"] = f"这个问题暂时没法直接算出来：{reason}。"
            return blocked

        usage = LlmUsage()
        raw = await deps.complete(
            state,
            to_messages(
                None,
                local(
                    "relation",
                    query=state.get("canonical_query", ""),
                    schema=schema_text,
                ),
            ),
            usage,
            temperature=0,
        )
        data = json_object(raw) or {}
        ok = as_bool(data.get("relation_ok"), default=False)
        retry = int(state.get("relation_retry") or 0)
        reason = "" if ok else as_text(data.get("reason"), 300)
        out: dict[str, Any] = {
            "relation_ok": ok,
            "reject_reason": reason,
            # 成功时保留计数不清零：重试次数是这一轮的总账
            "relation_retry": retry if ok else retry + 1,
            "usage": [deps.usage_entry(NodeName.TABLE_RELATION, usage)],
        }
        # 重试用尽即 END：不补一句 final_answer，前端只能拿到兜底文案"没有生成有效结论"，
        # 用户不知道缺的是哪张表。这里和 feasibility 的失败保持同一种形态。
        if not ok and retry + 1 > deps.settings.max_relation_retry:
            out["final_answer"] = (
                f"这个问题暂时没法直接算出来：{reason or '召回到的表结构不足以回答'}\n\n"
                "可以把相关的表或字段告诉我，或者先让我看一下这个数据源里有哪些表。"
            )
        return out

    return node

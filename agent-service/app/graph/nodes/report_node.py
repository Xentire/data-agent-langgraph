# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""报告生成：整条链路唯一具有用户感知价值的最终产物（对应 Java 的 ReportGeneratorNode）。

做两件事：

1. **把所有步骤结果压成有界文本**（每步摘要 + 10 行样例 + SQL），
   防止把 200 行数据塞进 prompt——既贵又会让模型抓不住重点。
2. **流式输出 Markdown**，让用户看到报告在"长出来"，而不是等 20 秒突然出现整篇。

temperature 用 0.3（比其他节点高）：结论和措辞需要一点表达力，
但也不能太高，否则同一份数据两次问出不同口径的建议。
"""

from __future__ import annotations

import json
from typing import Any

from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.emit import get_writer, stream_and_emit
from app.graph.prompts import render_question
from app.graph.state import AgentState

PLAN_MAX_CHARS = 2000
RESULT_MAX_CHARS = 1200
# 行数少于这个阈值就整段给模型：月度/分组类聚合结果常常只有 20-30 行，
# 砍到 10 行会让模型误判"数据没返回全"，进而在报告里写出"无法确定区间"这种结论。
REPORT_FULL_ROWS = 60
REPORT_FULL_MAX_CHARS = 6000
REPORT_SAMPLE_ROWS = 10
NO_RESULT = "（没有执行结果）"


def render_results(state: AgentState) -> str:
    """步骤结果 -> 有界 Markdown。有界是硬要求：报告 prompt 里塞满数据只会稀释结论。

    但"有界"不等于"只给 10 行"：小结果集（≤ REPORT_FULL_ROWS）必须给全，
    否则模型看到 22 行里的 10 行，会把我们自己的裁剪当成数据缺失。
    """
    blocks: list[str] = []
    for item in state.get("step_results") or []:
        head = f"### 步骤 {item.get('step')} · {item.get('node')} · {'成功' if item.get('ok') else '失败'}"
        body_parts = [item.get("summary") or ""]
        if item.get("sql"):
            body_parts.append(f"SQL:\n{item['sql']}")
        if item.get("columns"):
            rows = item.get("rows") or []
            row_count = int(item.get("row_count") or len(rows))
            body_parts.append(
                f"结果列: {', '.join(map(str, item['columns']))}（{row_count} 行）"
            )
            if rows:
                full = json.dumps(rows, ensure_ascii=False, default=str)
                fits = (
                    row_count <= REPORT_FULL_ROWS
                    and len(rows) <= REPORT_FULL_ROWS
                    and len(full) <= REPORT_FULL_MAX_CHARS
                )
                if fits:
                    body_parts.append(f"完整数据（全部 {row_count} 行）:\n{full}")
                else:
                    body_parts.append(
                        f"数据样例（前 {REPORT_SAMPLE_ROWS} 行，共 {row_count} 行）:\n"
                        + json.dumps(rows[:REPORT_SAMPLE_ROWS], ensure_ascii=False, default=str)[
                            :RESULT_MAX_CHARS
                        ]
                    )
                    body_parts.append("注意：以上仅为样例，不足以判断总量或全量趋势，需要全量请再执行一次汇总 SQL。")
        if item.get("error"):
            body_parts.append(f"错误: {item['error']}")
        blocks.append(head + "\n" + "\n".join(p for p in body_parts if p))
    return "\n\n".join(blocks) or NO_RESULT


def build_report_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        usage = LlmUsage()
        plan = state.get("plan") or {}
        prompt = await deps.prompt(
            state["agent_id"],
            "report-generator",
            question=render_question(
                state.get("canonical_query") or state.get("query", ""),
                state.get("assumptions") or "",
            ),
            plan=json.dumps(plan, ensure_ascii=False, default=str)[:PLAN_MAX_CHARS],
            results=render_results(state),
            analysis=state.get("analysis") or "",
        )
        report = await stream_and_emit(
            get_writer(),
            NodeName.REPORT,
            deps,
            state,
            to_messages(None, prompt),
            usage,
            temperature=0.3,
        )
        return {
            "report": report,
            "final_answer": report,
            "usage": [deps.usage_entry(NodeName.REPORT, usage)],
        }

    return node

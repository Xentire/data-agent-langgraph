# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""可行性判断（对应 Java 的 FeasibilityNode）：最后一个"要不要开始"的闸门。

到这里为止的所有检查都是"能不能查"，这一层是"有没有东西可查"。

**关键区分**（曾经的 bug 就出在这里）：
- "表里没有这个数据" → 真不可执行，判否并说清楚缺什么；
- "用户没写时间范围/口径" → 可执行，按默认规则补全后照常分析，把补全内容记进 `assumptions`，
  报告里原样回显，用户看到结果再纠正一轮，比直接回一句"请补充信息"有用得多。

判否的文案必须是**人话**：把模型的 reason 拼进回复，让用户知道缺的是什么。
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.graph.deps import GraphDeps
from app.graph.parse import as_bool, as_text, json_object
from app.graph.prompts import local
from app.graph.state import AgentState

log = get_logger(__name__)

MAX_ASSUMPTIONS = 8
MAX_ASSUMPTION_CHARS = 600

_NOT_EXECUTABLE = (
    "这个问题用现有数据做不了：{reason}\n\n"
    "可以在语义模型里补上对应的表或字段，或者换个能落到现有数据上的问法。"
)


def _as_assumptions(value: Any) -> str:
    """模型可能给数组、也可能给一整段字符串，统一成"每行一条"的纯文本。

    上限是硬要求：这段文本会进 planner 和 report 的 prompt，放任增长会顶掉表结构。
    """
    items: list[str] = []
    if isinstance(value, (list, tuple)):
        items = [str(v).strip() for v in value]
    elif isinstance(value, str):
        raw = value.replace("\r", "\n")
        # 只按句读分隔：不能用"、"，那是口径正文内部的并列（"剔除已取消、已退款"）
        for sep in ("；", ";", "\n"):
            raw = raw.replace(sep, "\n")
        items = raw.split("\n")
    items = [i.lstrip("-•*· ").strip() for i in items]
    lines = [f"- {i}" for i in items if i][:MAX_ASSUMPTIONS]
    return "\n".join(lines)[:MAX_ASSUMPTION_CHARS]


def build_feasibility_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        usage = LlmUsage()
        raw = await deps.complete(
            state,
            to_messages(
                None,
                local(
                    "feasibility",
                    query=state.get("canonical_query", ""),
                    schema=state.get("schema_text", ""),
                    evidence=state.get("evidence", ""),
                ),
            ),
            usage,
            temperature=0,
        )
        data = json_object(raw) or {}
        feasible = as_bool(data.get("feasible"), default=True)
        reason = as_text(data.get("reason"), 300)
        assumptions = _as_assumptions(data.get("assumptions")) if feasible else ""

        if not feasible:
            # 这一步是"要不要开始执行"的闸门：判否就直接 END，前端只会看到一句 final_answer。
            # 不记这行日志的话，现象就是"跑到 feasibility 就没了"，排障时完全不知道模型说了什么。
            log.warning(
                "feasibility blocked the run: query=%r reason=%s",
                (state.get("canonical_query") or state.get("query") or "")[:120],
                reason or "<模型没给原因>",
            )
        elif assumptions:
            # 正常也要记：用户问"结论怎么和我想的不一样"时，先看这行就知道用的是什么口径。
            log.info(
                "feasibility assumptions applied: query=%r assumptions=%s",
                (state.get("canonical_query") or state.get("query") or "")[:120],
                assumptions.replace("\n", " | "),
            )

        out: dict[str, Any] = {
            "feasible": feasible,
            "assumptions": assumptions,
            "usage": [deps.usage_entry(NodeName.FEASIBILITY, usage)],
        }
        if not feasible:
            out["final_answer"] = _NOT_EXECUTABLE.format(
                reason=reason or "缺少必要的表或字段"
            )
        return out

    return node

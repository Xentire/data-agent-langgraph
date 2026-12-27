# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""节点内事件发射。

用 LangGraph 的 custom stream（`stream_mode="custom"`）而不是 `messages`：
- `messages` 模式会把**所有** chat model 调用（含子图、工具内部）的 token 都吐出来，
  同一段文本可能在两个节点各出现一次，前端会重复渲染。
- custom 模式下"哪个节点、什么文本类型"由我们自己决定，语义明确、可去重、可单测。

代价是自己管 token 循环——换来的是协议可控，值得。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.messages import BaseMessage
from langgraph.config import get_stream_writer

from app.core.logging import get_logger
from app.domain.llm import LlmUsage
from app.graph.deps import GraphDeps
from app.graph.state import AgentState

log = get_logger(__name__)


def _noop(_: Any) -> None:
    return None


def get_writer() -> Callable[[Any], None]:
    """`get_stream_writer()` 在非流式上下文（如单测 `ainvoke`）会抛错，这里兜底成空函数。"""
    try:
        return get_stream_writer()
    except Exception:  # noqa: BLE001
        return _noop


def emit(writer: Callable[[Any], None], kind: str, **payload: Any) -> None:
    writer({"kind": kind, **payload})


async def stream_and_emit(
    writer: Callable[[Any], None],
    node: str,
    deps: GraphDeps,
    state: AgentState,
    messages: Sequence[BaseMessage],
    usage: LlmUsage,
    *,
    temperature: float | None = None,
    step_id: str | None = None,
    attempt: int = 1,
) -> str:
    """边生成边下发，返回完整文本。

    走 `deps.stream` 而不是让调用方传模型对象：节点因此拿不到 ChatOpenAI 实例，
    也就没法绕过 GraphDeps 私自配端口、改超时、绕 API Key 管理。
    """
    parts: list[str] = []
    async for delta in deps.stream(state, messages, usage, temperature=temperature):
        parts.append(delta)
        emit(writer, "token", node=node, text=delta, stepId=step_id, attempt=attempt)
    return "".join(parts)

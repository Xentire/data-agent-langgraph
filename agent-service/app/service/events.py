# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""图内事件 -> `agent-wire/1` 帧的转换（对应 Java 里的 assembler）。

为什么要单独一个类：
这一层的正确性**同时被两侧依赖**——Python 的 SSE 输出和 Java 的 `SseProtocolAdapter` 解析。
原实现把转换逻辑写在流控类里，改一个字段要通读 300 行流控代码；抽出来之后，
这个模块的每一行都对应 `docs/refactor/02-protocol.md` 里的一行契约，评审时对着改就行。

seq 必须是**单 run 内严格递增**，token 帧和控制帧**共用同一条序列**：
网关按 ``seq <= lastSeq`` 丢重复帧、按跳号判丢帧。心跳不占序号
（它由 EventStream 的定时器独立产生，混进来会让"有没有丢业务帧"无法判断）。
"""

from __future__ import annotations

from typing import Any

from app.domain.text_type import resolve
from app.domain.wire import human_required, node_output, run_completed, run_failed, run_paused
from app.service.stream_service import EventStream


class RunEventBuilder:
    """把 LangGraph custom stream 的 payload 编码成 SSE 帧。"""

    def __init__(self, thread_id: str, stream: EventStream) -> None:
        self._thread_id = thread_id
        self._stream = stream
        self._seq = 0

    @property
    def seq(self) -> int:
        return self._seq

    def token(self, chunk: Any) -> None:
        """节点流式吐出的一个 token。"""
        if not isinstance(chunk, dict) or chunk.get("kind") != "token":
            return
        text = chunk.get("text") or ""
        if not text:
            return
        node = str(chunk.get("node") or "")
        self._seq += 1
        self._stream.put(
            node_output(
                seq=self._seq,
                node=node,
                text=text,
                # 类型由节点决定（无状态），而不是靠 $$$ 标记切换
                text_type=str(chunk.get("textType") or resolve(node)),
                step_id=chunk.get("stepId"),
                attempt=int(chunk.get("attempt") or 1),
            )
        )

    def paused(self, plan: dict[str, Any], interrupt_id: str) -> None:
        # 顺序很重要：前端要靠 human.required 拿到 threadId，再用它发起 resume
        # 两条帧各占一个序号：控制帧也参与去重，否则重放时前端会收到两次"已挂起"
        self._seq += 1
        self._stream.put(
            human_required(
                thread_id=self._thread_id, plan=plan, interrupt_id=interrupt_id, seq=self._seq
            )
        )
        self._seq += 1
        self._stream.put(run_paused(thread_id=self._thread_id, plan=plan, seq=self._seq))

    def completed(self, final_answer: str, *, usage: dict[str, Any] | None = None) -> None:
        # 兜底必须是非空串：空 finalAnswer 会让前端判定为刷新/重连，直接显示空屏
        self._seq += 1
        self._stream.put(
            run_completed(
                thread_id=self._thread_id,
                final_answer=final_answer or EMPTY_ANSWER,
                usage=usage,
                seq=self._seq,
            )
        )

    def failed(self, *, code: str, message: str, retryable: bool = True) -> None:
        self._seq += 1
        self._stream.put(
            run_failed(code=code, message=message, retryable=retryable, seq=self._seq)
        )


EMPTY_ANSWER = "分析已结束，但没有生成有效结论。可以换个问法，或补充时间范围和指标口径。"

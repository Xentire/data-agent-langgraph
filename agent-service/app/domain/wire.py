# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""`agent-wire/1` 线协议。

只做两件事：
1. 校验从网关进来的请求（camelCase，和 Java Jackson 默认序列化对齐）；
2. 生成出去的事件帧（`event: xxx\\ndata: {...}`）。

这里**不出现任何 `GraphNodeResponse` 的字段**（agentId/eventType/nodeName 是 A 层的东西），
A 层翻译由 Java 的 `SseProtocolAdapter` 独占，保证 Python 侧协议干净、可独立演进。
"""

from __future__ import annotations

import json
import time
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

PROTOCOL_VERSION = "agent-wire/1"
SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    # 关键：绕开 nginx / 网关的响应缓冲，否则 token 会被攒成一批才到浏览器
    "X-Accel-Buffering": "no",
}


class WireEvent(StrEnum):
    NODE_OUTPUT = "node.output"
    RUN_PAUSED = "run.paused"
    HUMAN_REQUIRED = "human.required"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"
    HEARTBEAT = "heartbeat"


class _Camel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class ResumePayload(_Camel):
    approved: bool = True
    content: str = ""
    rejected_plan: bool = False


class RunRequest(_Camel):
    protocol: Literal["agent-wire/1"] = PROTOCOL_VERSION
    agent_id: str
    conversation_id: str
    thread_id: str | None = None
    # 身份由网关注入，但浏览器 SSE（EventSource）无法携带自定义 header，
    # 网关侧很可能只给出 null / 干脆没有这两个字段。必须在入口容忍缺失，
    # 否则每一次对话都会在 FastAPI 校验层被 422 挡掉（见 test_wire_contract.py）。
    tenant_id: str = ""
    user_id: str = ""
    query: str = ""
    human_review: bool = False
    nl2sql_only: bool = False
    trace_id: str | None = None
    # 请求级幂等键：同一次用户意图的标识。缺省时不做幂等（老网关/手工 curl 兼容）。
    # 注意它**不是 ID**：不参与任何日志主键或关联，只是 `SETNX` 的 key 片段。
    client_request_id: str = ""
    # 仅 /resume 使用
    resume: ResumePayload | None = None

    @field_validator("tenant_id", "user_id", mode="before")
    @classmethod
    def _absent_identity_as_empty(cls, value: Any) -> Any:
        """Java 无条件 put 的 null 归一为空串，下游 state / 用量上报仍拿到 str。"""
        return "" if value is None else value

    @field_validator("client_request_id", mode="before")
    @classmethod
    def _absent_request_id_as_empty(cls, value: Any) -> Any:
        """`clientRequestId: null` 归一为空串：空串 = 不做幂等，而不是 422。

        幂等是优化，不能因为一个可选字段写成 null 就把整个请求挡在门外。
        """
        return "" if value is None else value

    @property
    def is_resume(self) -> bool:
        return self.resume is not None


class RunEnvelope(_Camel):
    """回给网关的 run 元信息（非流式接口用）。"""

    thread_id: str
    conversation_id: str
    status: Literal["running", "paused", "completed", "failed", "cancelled"]


class StateSnapshot(_Camel):
    """`GET /runs/{threadId}/state` 的返回，只暴露可运维信息，不 dump 全量 state。"""

    thread_id: str
    next_nodes: list[str] = Field(default_factory=list)
    paused: bool = False
    plan: dict[str, Any] | None = None
    current_step: int = 0
    total_steps: int = 0
    updated_at: float = Field(default_factory=time.time)


# --------------------------------------------------------------------------- #
# 事件帧构造
# --------------------------------------------------------------------------- #


def frame(event: WireEvent | str, payload: dict[str, Any]) -> str:
    body = json.dumps({"v": 1, **payload}, ensure_ascii=False)
    return f"event: {event}\ndata: {body}\n\n"


def _seq(payload: dict[str, Any], seq: int) -> dict[str, Any]:
    """把 ``seq`` 塞进帧体（只在 > 0 时写，保证旧调用点不传也不多出字段）。

    业务帧全带 seq，网关才能对**整条流**做 ``seq <= lastSeq`` 去重；
    只给 token 帧编号是不够的——上游重放时，重复的往往正是终态帧
    （``run.completed`` 发两遍，前端就会把最终答案渲染两次）。

    心跳不参与编号：它由定时器独立产生，混进同一条序列会让
    "到底有没有丢业务帧"变得无法判断。
    """
    if seq > 0:
        payload["seq"] = seq
    return payload


def node_output(
    *,
    seq: int,
    node: str,
    text: str,
    text_type: str,
    step_id: str | None = None,
    attempt: int = 1,
) -> str:
    return frame(
        WireEvent.NODE_OUTPUT,
        {
            "seq": seq,
            "node": node,
            "text": text,
            "textType": text_type,
            "stepId": step_id,
            "attempt": attempt,
            "ts": int(time.time() * 1000),
        },
    )


def human_required(*, thread_id: str, plan: dict[str, Any], interrupt_id: str, seq: int = 0) -> str:
    return frame(
        WireEvent.HUMAN_REQUIRED,
        _seq({"threadId": thread_id, "plan": plan, "interruptId": interrupt_id}, seq),
    )


def run_paused(*, thread_id: str, plan: dict[str, Any], seq: int = 0) -> str:
    return frame(
        WireEvent.RUN_PAUSED,
        _seq({"threadId": thread_id, "reason": "human_review", "plan": plan}, seq),
    )


def run_completed(
    *, thread_id: str, final_answer: str, usage: dict[str, Any] | None = None, seq: int = 0
) -> str:
    return frame(
        WireEvent.RUN_COMPLETED,
        _seq({"threadId": thread_id, "finalAnswer": final_answer, "usage": usage or {}}, seq),
    )


def run_failed(*, code: str, message: str, retryable: bool = True, seq: int = 0) -> str:
    return frame(
        WireEvent.RUN_FAILED, _seq({"code": code, "message": message, "retryable": retryable}, seq)
    )


def heartbeat() -> str:
    return frame(WireEvent.HEARTBEAT, {"ts": int(time.time())})


def comment(text: str = "ping") -> str:
    """SSE 注释帧：不进 onmessage，但能让中间设备认为连接活跃。"""
    return f": {text}\n\n"

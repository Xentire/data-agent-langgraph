# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""线协议契约测试。

这个文件的断言就是 Java `SseProtocolAdapter` 的输入契约：
改这里 = 改跨语言协议，必须同步改 Java 侧与 docs/refactor/02-protocol.md。
"""

from __future__ import annotations

import json

from app.domain import wire
from app.domain.text_type import TextType, resolve, strip_code_fence
from app.domain.wire import RunRequest


def _payload(frame: str) -> dict:
    lines = [line for line in frame.strip().split("\n") if line.startswith("data: ")]
    return json.loads(lines[0][len("data: ") :])


def test_node_output_frame_shape():
    frame = wire.node_output(seq=7, node="sql_generate", text="SELECT 1", text_type=TextType.SQL)
    assert frame.startswith("event: node.output\n")
    assert frame.endswith("\n\n")
    payload = _payload(frame)
    assert payload["v"] == 1
    assert payload["seq"] == 7
    assert payload["node"] == "sql_generate"
    assert payload["textType"] == "SQL"


def test_human_required_carries_thread_id():
    frame = wire.human_required(thread_id="t-1", plan={"execution_plan": []}, interrupt_id="i-1")
    payload = _payload(frame)
    assert frame.startswith("event: human.required\n")
    assert payload["threadId"] == "t-1"
    assert payload["interruptId"] == "i-1"


def test_run_completed_carries_final_answer():
    payload = _payload(wire.run_completed(thread_id="t-1", final_answer="结论", usage={"totalTokens": 10}))
    assert payload["finalAnswer"] == "结论"
    assert payload["usage"]["totalTokens"] == 10


def test_run_failed_carries_code():
    payload = _payload(wire.run_failed(code="AGENT_TIMEOUT", message="超时", retryable=True))
    assert payload["code"] == "AGENT_TIMEOUT"
    assert payload["retryable"] is True


def test_request_accepts_camel_case_from_java():
    req = RunRequest.model_validate(
        {
            "protocol": "agent-wire/1",
            "agentId": "12",
            "conversationId": "c1",
            "threadId": "t1",
            "tenantId": "tenant-01",
            "userId": "u1",
            "query": "查销售额",
            "humanReview": True,
            "nl2sqlOnly": False,
            "traceId": "abc",
        }
    )
    assert req.agent_id == "12"
    assert req.human_review is True
    assert req.is_resume is False


def test_request_accepts_null_identity_from_sse():
    """回归：浏览器 EventSource 带不了 X-Tenant-Id / X-User-Id，网关只给出 null。

    Java 曾无条件把 null 写进 body，旧版把身份声明为必填 str，
    于是每次对话都在首帧之前被 FastAPI 挡成 422。
    """
    req = RunRequest.model_validate(
        {
            "protocol": "agent-wire/1",
            "agentId": "2",
            "conversationId": "c1",
            "threadId": "t1",
            "tenantId": None,
            "userId": None,
            "query": "查销售额",
            "humanReview": False,
            "nl2sqlOnly": False,
            "traceId": None,
        }
    )
    assert req.tenant_id == ""
    assert req.user_id == ""
    assert req.trace_id is None


def test_request_accepts_missing_identity():
    """身份字段整个缺省（网关侧省略）也必须放行。"""
    req = RunRequest.model_validate({"agentId": "2", "conversationId": "c1", "query": "你好"})
    assert req.tenant_id == ""
    assert req.user_id == ""


def test_request_accepts_client_request_id():
    """`clientRequestId` 是请求级幂等键，camelCase 必须能进来——进不来幂等就静默不生效。"""
    req = RunRequest.model_validate(
        {"agentId": "2", "conversationId": "c1", "query": "查销售额", "clientRequestId": "a" * 32}
    )

    assert req.client_request_id == "a" * 32


def test_request_tolerates_absent_or_null_client_request_id():
    """缺省 / null 都归一为空串：空串 = 不做幂等，不能变成 422。"""
    missing = RunRequest.model_validate({"agentId": "2", "conversationId": "c1", "query": "x"})
    nulled = RunRequest.model_validate(
        {"agentId": "2", "conversationId": "c1", "query": "x", "clientRequestId": None}
    )

    assert missing.client_request_id == ""
    assert nulled.client_request_id == ""


def test_resume_payload_parsed():
    req = RunRequest.model_validate(
        {
            "agentId": "12",
            "conversationId": "c1",
            "threadId": "t1",
            "tenantId": "t",
            "userId": "u",
            "resume": {"approved": False, "content": "第二步不需要", "rejectedPlan": True},
        }
    )
    assert req.is_resume is True
    assert req.resume is not None
    assert req.resume.rejected_plan is True


def test_text_type_is_node_attribute_not_marker():
    # 关键回归：不再依赖 $$$ 标记
    assert resolve("planner") == TextType.JSON
    assert resolve("sql_generate") == TextType.SQL
    assert resolve("report") == TextType.MARK_DOWN
    assert resolve("unknown_node") == TextType.TEXT


def test_strip_code_fence_only_removes_fence():
    assert strip_code_fence("```sql\nSELECT 1\n```") == "SELECT 1"
    assert strip_code_fence("SELECT 1;\n").startswith("SELECT 1")
    inner = "```python\nprint(1)\n```\n说明文字"
    assert strip_code_fence(inner).startswith("print(1)")


def test_control_frames_carry_seq_when_given():
    """控制帧也要带 seq。

    回归：早期只给 node.output 编号，`run.completed` 被上游重放时网关无从判断重复，
    前端会把最终答案渲染两遍。现在 token 帧和控制帧共用一条递增序列。
    """
    payloads = [
        _payload(wire.human_required(thread_id="t-1", plan={}, interrupt_id="i-1", seq=1)),
        _payload(wire.run_paused(thread_id="t-1", plan={}, seq=2)),
        _payload(wire.run_completed(thread_id="t-1", final_answer="结论", seq=3)),
        _payload(wire.run_failed(code="X", message="y", seq=4)),
    ]
    assert [p["seq"] for p in payloads] == [1, 2, 3, 4]


def test_control_frames_omit_seq_when_absent():
    """不传 seq 时不写字段：旧调用点、旧网关都不会因为多一个字段而解析失败。"""
    assert "seq" not in _payload(wire.run_completed(thread_id="t-1", final_answer="结论"))
    assert "seq" not in _payload(wire.human_required(thread_id="t-1", plan={}, interrupt_id="i-1"))

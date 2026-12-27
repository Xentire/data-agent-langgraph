# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Service 层单元测试：SSE 传输 + 事件编码。

这两个类原先混在同一个 300 行的流控文件里，**没法单独测** ——
想验证"心跳会不会插入"就得跑一次完整的图。
拆开之后这里测的全是纯逻辑，毫秒级，而且覆盖的是真正容易出错的地方：

- 终止帧一定要能投递（否则 HTTP 连接挂死）
- 空 text 不能发射（否则前端拿到空白 chunk）
- 空 finalAnswer 必须有兜底（否则前端判定为断线重连）
"""

from __future__ import annotations

import asyncio

from app.domain.text_type import TextType
from app.service.events import EMPTY_ANSWER, RunEventBuilder
from app.service.stream_service import EventStream


def collect(stream: EventStream) -> list[str]:
    """同步排干队列：帧是 `put_nowait` 进来的，不需要真的跑事件循环。"""
    stream.close()
    frames: list[str] = []
    try:
        while True:
            frames.append(stream._queue.get_nowait())  # noqa: SLF001 - 测试就是要看内部队列
    except Exception:  # noqa: BLE001, S110 - QueueEmpty 是正常出口
        pass
    return [f for f in frames if f is not None]


def test_frames_stops_at_close_sentinel():
    stream = EventStream(heartbeat_interval=5)
    stream.put("a")
    stream.put("b")
    stream.close()
    assert collect(stream) == ["a", "b"]


def test_put_after_close_is_dropped():
    stream = EventStream(heartbeat_interval=5)
    stream.close()
    stream.put("late frame")
    assert collect(stream) == []


async def test_frames_emits_heartbeat_event_when_idle() -> None:
    stream = EventStream(heartbeat_interval=0.02)

    async def first_frame() -> str:
        async for frame in stream.frames():
            return frame
        return ""

    task = asyncio.create_task(first_frame())
    got = await asyncio.wait_for(task, timeout=1)
    # 必须是带 event/data 的正式帧：裸注释 `: ping` 在部分 SSE 解码器里会被忽略，
    # 网关的 idleTimeout 就喂不到，长耗时节点会被误判成「Agent 无响应」
    assert got.startswith("event: heartbeat\n")
    assert '"ts"' in got
    stream.close()


def test_token_increments_seq_and_resolves_text_type_from_node():
    stream = EventStream()
    builder = RunEventBuilder("t-1", stream)

    builder.token({"kind": "token", "node": "sql_generate", "text": "SELECT 1"})
    builder.token({"kind": "token", "node": "report", "text": "## 结论"})
    # 以下三种都应该被忽略：非 token 事件、空文本、未知节点也要有兜底类型
    builder.token({"kind": "step", "node": "executor", "text": "x"})
    builder.token({"kind": "token", "node": "executor", "text": ""})
    builder.token("not a dict")

    frames = collect(stream)
    assert len(frames) == 2
    assert 'event: node.output' in frames[0]
    # wire 帧是 json.dumps 标准输出（key 后有空格），断言按真实报文写
    assert '"seq": 1' in frames[0] and '"textType": "SQL"' in frames[0]
    assert '"seq": 2' in frames[1] and f'"textType": "{TextType.MARK_DOWN}"' in frames[1]
    assert builder.seq == 2


def test_paused_emits_human_required_before_run_paused():
    stream = EventStream()
    builder = RunEventBuilder("t-1", stream)

    builder.paused({"execution_plan": []}, "i-1")

    frames = collect(stream)
    # 顺序敏感：前端先靠 human.required 拿到 threadId 才能 resume
    assert frames[0].startswith("event: human.required\n")
    assert frames[1].startswith("event: run.paused\n")
    assert '"interruptId": "i-1"' in frames[0]


def test_completed_never_returns_empty_final_answer():
    stream = EventStream()
    builder = RunEventBuilder("t-1", stream)

    builder.completed("")

    frames = collect(stream)
    assert frames[0].startswith("event: run.completed\n")
    assert EMPTY_ANSWER in frames[0]


def test_failed_carries_retryable_flag():
    stream = EventStream()
    RunEventBuilder("t-1", stream).failed(code="AGENT_TIMEOUT", message="超时", retryable=True)
    assert '"retryable": true' in collect(stream)[0]

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""SSE 传输（只有传输，没有任何业务语义）。

这一段原来和业务编排混在一个类里，导致两件事都难测：想验证"心跳多久发一次"得先造一张图。
拆出来之后，`EventStream` 是纯 asyncio 队列，单测不需要 LangGraph。

它负责三件传输层的事：

1. **背压**：`asyncio.Queue` 天然限流，消费者慢了生产者就阻塞，不会无限堆内存。
2. **心跳**：空闲时吐 `heartbeat` 事件（协议见 `wire.heartbeat`），网关收到后转成 SSE 注释
   `: ping` 再下发给浏览器 —— 注释不进 `EventSource.onmessage`，不污染业务协议。
   注意**必须发带 `event:`/`data:` 的正式帧**：裸注释 `: ping` 在部分 SSE 解码器里会被直接
   忽略，网关的 idleTimeout 就永远收不到元素，长耗时节点会被误判成"Agent 无响应"。
3. **终止**：`close()` 投递一个 `None` 哨兵。哨兵**一定**要投递（哪怕已关闭），
   否则 `frames()` 会永远挂在 `Queue.get()` 上，HTTP 连接泄漏。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from app.domain.wire import heartbeat


class EventStream:
    """一条 SSE 连接的帧队列。非线程安全：只在单个 asyncio 任务内读写。"""

    def __init__(self, *, heartbeat_interval: float = 15.0) -> None:
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._heartbeat_interval = heartbeat_interval
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def put(self, frame: str) -> None:
        if self._closed:
            return
        self._queue.put_nowait(frame)

    def close(self) -> None:
        """幂等：客户端断连和业务正常结束都会走到这里。"""
        if self._closed:
            return
        self._closed = True
        self._queue.put_nowait(None)

    async def frames(self) -> AsyncIterator[str]:
        """持续产出 SSE 帧，直到收到哨兵。不要在这里做阻塞操作——它跑在事件循环上。"""
        while True:
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=self._heartbeat_interval)
            except TimeoutError:
                yield heartbeat()
                continue
            if item is None:
                return
            yield item

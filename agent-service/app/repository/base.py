# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Repository 公共能力：重试策略与熔断器（对应 Java 的 BaseRepository / AOP 切面）。

为什么单独抽出来：
原先重试散落在每个能力方法里（`retries=2` / `retries=0`），熔断只有网关有。
抽出来之后：

- **重试语义统一**：只有 GatewayError(retryable=True) 才退避重试；`execute_sql` 这类
  昂贵或有副作用的调用显式传 `retries=0`，规则集中在一处，后来者不容易误改。
- **熔断可复用**：LLM 供应商抖动和网关抖动需要一样的保护，不必复制一份状态机。

注意：熔断状态是**进程内**的（多副本各自独立）。这里刻意不用 Redis 存：
熔断是为了快速失败保护自己，跨实例同步反而会让"已恢复"的判断多一个网络往返。
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.domain.gateway import GatewayError

T = TypeVar("T")


@dataclass(slots=True)
class CircuitBreaker:
    """连续失败达到阈值后进入 open，窗口内直接失败；窗口结束后放行一次探测（半开）。"""

    threshold: int = 5
    open_seconds: float = 30.0
    failure_count: int = 0
    opened_at: float = 0.0

    @property
    def is_open(self) -> bool:
        if self.opened_at == 0.0:
            return False
        if time.monotonic() - self.opened_at >= self.open_seconds:
            # 半开：放行下一次调用去探测，成功即闭合
            self.opened_at = 0.0
            self.failure_count = 0
            return False
        return True

    def record_success(self) -> None:
        self.failure_count = 0
        self.opened_at = 0.0

    def record_failure(self) -> bool:
        """返回 True 表示本次失败**刚刚**触发熔断（调用方据此打日志/告警）。"""
        self.failure_count += 1
        if self.failure_count >= self.threshold and self.opened_at == 0.0:
            self.opened_at = time.monotonic()
            return True
        return False


@dataclass(slots=True)
class RetryPolicy:
    """退避重试。`jitter` 是刻意的：批量请求同时失败时，固定间隔会让它们在同一个时刻
    再次冲上来（重试风暴），加随机抖动能把重试摊平。
    """

    retries: int = 0
    base_delay: float = 0.2
    jitter: bool = True

    async def run(
        self,
        call: Callable[[], Awaitable[T]],
        *,
        breaker: CircuitBreaker | None = None,
        is_retryable: Callable[[Exception], bool] | None = None,
        on_opened: Callable[[], None] | None = None,
    ) -> T:
        attempt = 0
        while True:
            attempt += 1
            try:
                result = await call()
            except Exception as exc:  # noqa: BLE001 - 由 is_retryable 决定重试与否
                retryable = is_retryable(exc) if is_retryable else (
                    # 默认必须遵循 GatewayError.retryable：网关已经声明了哪些错值得重试，
                    # 这里若默认"凡是 GatewayError 都重试"，就等于把 4xx 也一起重试了，
                    # 而参数错/无权限重试一万次还是同一个结果，纯属放大故障。
                    isinstance(exc, GatewayError)
                    and exc.retryable
                )
                if not retryable or attempt > self.retries:
                    self._fail(breaker, on_opened)
                    raise
            else:
                if breaker:
                    breaker.record_success()
                return result

            delay = self.base_delay * attempt
            if self.jitter:
                delay *= 1 + random.random() * 0.5  # noqa: S311 - 退避抖动不需要密码学强度
            await asyncio.sleep(delay)

    @staticmethod
    def _fail(breaker: CircuitBreaker | None, on_opened: Callable[[], None] | None) -> None:
        if breaker and breaker.record_failure() and on_opened:
            on_opened()

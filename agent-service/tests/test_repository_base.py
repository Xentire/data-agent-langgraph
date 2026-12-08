# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Repository 公共能力：重试与熔断。

抽出来就是为了能被单独验证——原先这段逻辑藏在 HTTP 客户端的方法里，
想测熔断要在测试里连打 5 次真实请求。
"""

from __future__ import annotations

import time

import pytest

from app.domain.gateway import GatewayError
from app.repository.base import CircuitBreaker, RetryPolicy


def test_circuit_stays_closed_below_threshold():
    breaker = CircuitBreaker(threshold=3, open_seconds=10)
    for _ in range(2):
        assert breaker.record_failure() is False
    assert breaker.is_open is False


def test_circuit_opens_at_threshold_and_reports_once():
    breaker = CircuitBreaker(threshold=3, open_seconds=10)
    assert breaker.record_failure() is False
    assert breaker.record_failure() is False
    assert breaker.record_failure() is True  # 刚刚打开
    assert breaker.is_open is True
    # 已经打开之后再失败不应该重复告警
    assert breaker.record_failure() is False


def test_circuit_half_opens_after_window():
    breaker = CircuitBreaker(threshold=1, open_seconds=0.01)
    assert breaker.record_failure() is True
    assert breaker.is_open is True
    # 窗口过后：放行一次探测
    time.sleep(0.02)
    assert breaker.is_open is False
    assert breaker.failure_count == 0


async def test_retry_succeeds_after_transient_failure() -> None:
    attempts = 0

    async def call() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise GatewayError("GATEWAY_5XX", "boom", retryable=True)
        return "ok"

    result = await RetryPolicy(retries=3, base_delay=0.001, jitter=False).run(
        call, breaker=CircuitBreaker(), is_retryable=lambda exc: getattr(exc, "retryable", False)
    )
    assert result == "ok"
    assert attempts == 3


async def test_non_retryable_error_bypasses_retries_and_feeds_breaker() -> None:
    calls = 0

    async def call() -> str:
        nonlocal calls
        calls += 1
        raise GatewayError("GATEWAY_4XX", "bad request", retryable=False)

    breaker = CircuitBreaker(threshold=2, open_seconds=5)
    with pytest.raises(GatewayError) as info:
        # 不传 is_retryable：默认策略必须自己认出 retryable=False
        await RetryPolicy(retries=3, base_delay=0.001, jitter=False).run(call, breaker=breaker)
    assert info.value.retryable is False
    assert calls == 1  # 不可重试：只打一次
    assert breaker.failure_count == 1


async def test_open_callback_fires_exactly_once() -> None:
    """熔断期间每个请求都会失败，但告警只该打一次，否则日志会被同刷屏。"""
    alerts: list[int] = []

    async def call() -> str:
        raise GatewayError("GATEWAY_5XX", "boom", retryable=True)

    breaker = CircuitBreaker(threshold=2, open_seconds=5)
    for _ in range(4):
        with pytest.raises(GatewayError):
            await RetryPolicy(retries=0, base_delay=0.001, jitter=False).run(
                call, breaker=breaker, on_opened=lambda: alerts.append(1)
            )
    assert len(alerts) == 1


async def test_success_resets_breaker() -> None:
    breaker = CircuitBreaker(threshold=2, open_seconds=5)
    breaker.record_failure()

    async def call() -> str:
        return "ok"

    await RetryPolicy(retries=0, jitter=False).run(call, breaker=breaker)
    assert breaker.failure_count == 0
    assert breaker.is_open is False

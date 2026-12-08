# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""请求级幂等门（`clientRequestId` + SETNX）。

这里**故意不连真 Redis**：要验证的是语义（谁该被挡、谁会放行、故障怎么表现），
不是 Redis 本身。真实连接路径由 `IdempotencyRepository.open()` 负责，
它的失败分支是"降级 + 告警"，也被下面的用例覆盖到。
"""

from __future__ import annotations

from app.core.config import Settings
from app.repository.idempotency_repository import IdempotencyRepository


def _repo(**overrides) -> IdempotencyRepository:
    """构造一个不连 Redis 的仓库：`_redis` 为 None 时走进程内降级路径。"""
    return IdempotencyRepository(Settings(**{"idempotency_enabled": True, **overrides}))


async def test_second_acquire_is_rejected_and_reports_existing() -> None:
    repo = _repo()
    first, _ = await repo.acquire("idem:run:1:c1:r1", "t-1")
    second, existing = await repo.acquire("idem:run:1:c1:r1", "t-2")

    assert first is True
    assert second is False
    # 返回已有值，调用方才能在 409 里告诉用户"上一次的 threadId 是哪个"
    assert existing == "t-1"


async def test_release_allows_retry() -> None:
    """抢到但没真正开跑（比如并发打满 429）时必须能还回去，否则用户空等 60s。"""
    repo = _repo()
    key = "idem:run:1:c1:r1"
    await repo.acquire(key, "t-1")
    await repo.release(key)

    again, _ = await repo.acquire(key, "t-2")
    assert again is True


async def test_disabled_always_allows() -> None:
    repo = _repo(idempotency_enabled=False)
    assert (await repo.acquire("k"))[0] is True
    assert (await repo.acquire("k"))[0] is True


async def test_expired_window_allows_again() -> None:
    repo = _repo()
    key = "idem:run:1:c1:r1"
    # ttl=0：窗口立刻过期，模拟"61 秒后再问同一句"
    assert (await repo.acquire(key, "t-1", ttl=0))[0] is True
    assert (await repo.acquire(key, "t-1", ttl=0))[0] is True


class _BrokenRedis:
    """模拟 Redis 抖动：SETNX 抛连接异常。"""

    async def set(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise ConnectionError("redis is down")

    async def get(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise ConnectionError("redis is down")


async def test_redis_failure_is_fail_open() -> None:
    """幂等是优化不是正确性前提：Redis 挂了必须放行，只打 WARNING。

    反过来说，如果这里断言"拒绝"，线上 Redis 抖一下就会把所有人的提问挡在门外。
    """
    repo = _repo()
    repo._redis = _BrokenRedis()  # noqa: SLF001 - 测试里直接替换连接，避免起真 Redis

    ok, _ = await repo.acquire("k")
    assert ok is True


def test_run_key_includes_agent_and_conversation() -> None:
    """key 是跨端契约：Java 侧派生 clientRequestId，Python 侧拼进这个 key。

    少一段就会出现"换 agent 也被判重复"或"换个会话仍被挡"。
    """
    key = IdempotencyRepository.run_key("12", "c-1", "req-1")
    assert key == "idem:run:12:c-1:req-1"
    assert key != IdempotencyRepository.run_key("13", "c-1", "req-1")
    assert key != IdempotencyRepository.run_key("12", "c-2", "req-1")


def test_resume_key_scoped_by_request_id() -> None:
    """resume 不能只用 threadId：先否决、再改主意重新确认是两次不同意图。"""
    first = IdempotencyRepository.resume_key("t-1", "req-a")
    second = IdempotencyRepository.resume_key("t-1", "req-b")
    assert first != second


# --------------------------------------------------------------------------- #
# Redis 口令拼接：密码单独配，不能要求用户去改 URL
# --------------------------------------------------------------------------- #


def test_dsn_without_password_is_url_untouched() -> None:
    url = "redis://localhost:6379/0"
    assert Settings(redis_url=url, redis_password="").redis_dsn == url


def test_dsn_encodes_password_with_special_chars() -> None:
    """口令里有 `@` `:` `/` 时手拼 URL 会被拆错，症状是"串看着对，鉴权一直失败"。"""
    from urllib.parse import urlsplit

    dsn = Settings(redis_url="redis://localhost:6379/0", redis_password="p@ss:w/rd").redis_dsn
    parts = urlsplit(dsn)

    assert parts.hostname == "localhost"
    assert parts.port == 6379
    assert parts.path == "/0"
    # quote 后能原样解回来，且在 URL 里不再有裸的 @
    assert parts.password == "p%40ss%3Aw%2Frd"
    assert dsn.count("@") == 1


def test_dsn_prefers_password_already_in_url() -> None:
    """URL 里已经带了口令就以 URL 为准，避免两处口令打架。"""
    url = "redis://:in-url@localhost:6379/0"
    assert Settings(redis_url=url, redis_password="from-config").redis_dsn == url


def test_safe_url_strips_credentials() -> None:
    """日志会进 ELK 和容器 stdout：可打日志的串里不能有口令。"""
    safe = Settings(redis_url="redis://localhost:6379/0", redis_password="topsecret").redis_safe_url

    assert "topsecret" not in safe
    assert "@" not in safe
    assert safe == "redis://localhost:6379/0"

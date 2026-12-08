# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""请求级幂等门（`clientRequestId` + Redis `SETNX`）。

和帧级 `seq` 去重是两件事，别混：

| | 帧级去重 | 请求级幂等（本文件） |
| --- | --- | --- |
| 防什么 | 上游重放**同一帧** | 同一业务请求**跑两次图** |
| 在哪 | `SseProtocolAdapter.FrameDeduper` | `/runs`、`/resume` 入口 |
| 代价 | 多一帧 / 少一帧 | 两条并行 run、双倍 token、可能污染同一会话 |

**为什么必须是 Redis**：进程内字典在单 worker 下够用，但多副本时每台各记一份，
用户双击被负载均衡分到两台机器上，两边都放行——等于没做。
这也是它独立于 `checkpoint_backend` 的原因：checkpoint 本地可以用 `memory` 图省事，
幂等不行，本地没 Redis 就只能降级并明确告警。

**故障策略是 fail-open**：Redis 抖动时放行请求，只打 WARNING。
幂等是"优化"，不是"正确性前提"——为它把整个服务拒之门外是本末倒置。
真正兜底的是 `max_concurrent_runs` 与数据库侧的约束。
"""

from __future__ import annotations

import time
from typing import Any

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger(__name__)


class IdempotencyRepository:
    """一次请求一把锁：抢到就跑，抢不到就告诉调用方"重复了"。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._redis: Any = None
        # 降级实现：key -> (value, 过期 monotonic 时刻)
        self._local: dict[str, tuple[str, float]] = {}
        self._degraded = False

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #

    async def open(self) -> None:
        """建立连接。失败不抛：降级为进程内，并留下一条显眼的 WARNING。"""
        if not self._settings.idempotency_enabled:
            log.info("idempotency disabled by config (AGENT_IDEMPOTENCY_ENABLED=false)")
            return
        try:
            from redis.asyncio import Redis

            # protocol 显式给 2：redis-py 8 默认 RESP3，会先发 `HELLO 3`，
            # 老版本 Redis 直接报 unknown command，连接失败被 fail-open 吞掉，
            # 症状就是"服务能用，但 Redis 里永远没有 key"。
            client = Redis.from_url(
                self._settings.redis_dsn,
                decode_responses=True,
                protocol=self._settings.redis_protocol,
            )
            await client.ping()
            self._redis = client
            log.info("idempotency backend = redis")
        except Exception as exc:  # noqa: BLE001 - 幂等组件故障不能拦住启动
            self._degraded = True
            log.warning(
                "idempotency 降级为进程内（多副本下失效）：Redis 不可用 %s，"
                "请检查 AGENT_REDIS_URL / AGENT_REDIS_PASSWORD",
                exc,
            )

    async def aclose(self) -> None:
        if self._redis is not None:
            try:
                await self._redis.aclose()
            finally:
                self._redis = None

    @property
    def backend(self) -> str:
        if not self._settings.idempotency_enabled:
            return "disabled"
        return "redis" if self._redis is not None else "memory"

    # ------------------------------------------------------------------ #
    # 语义
    # ------------------------------------------------------------------ #

    async def acquire(self, key: str, value: str = "1", ttl: int | None = None) -> tuple[bool, str]:
        """抢占一次幂等窗口。

        @return ``(是否抢到, 窗口内已存在的值)``；抢到时第二项为空串。
        """
        if not self._settings.idempotency_enabled:
            return True, ""
        seconds = ttl if ttl is not None else self._settings.idempotency_ttl_seconds
        if seconds <= 0:
            # TTL <= 0 等于"不设窗口"：直接放行。
            # 不这么写的话，Redis 会对 `EX 0` 报 invalid expire，然后走 fail-open 放行——
            # 结果一样，但日志里多一条误导性的 WARNING。
            return True, ""

        if self._redis is not None:
            try:
                ok = await self._redis.set(key, value, nx=True, ex=seconds)
                if ok:
                    return True, ""
                existing = await self._redis.get(key)
                return False, str(existing or "")
            except Exception as exc:  # noqa: BLE001 - fail-open
                log.warning("idempotency SETNX 失败，本次放行：%s", exc)
                return True, ""

        return self._acquire_local(key, value, seconds)

    async def release(self, key: str) -> None:
        """放掉窗口。

        只在"抢到了但 run 没真正开跑"时调用（例如并发打满 429），
        否则会把用户锁在门外 60 秒——比重复提交更让人恼火。
        """
        if not self._settings.idempotency_enabled:
            return
        if self._redis is not None:
            try:
                await self._redis.delete(key)
            except Exception as exc:  # noqa: BLE001
                log.warning("idempotency release 失败（窗口会自然过期）：%s", exc)
            return
        self._local.pop(key, None)

    # ------------------------------------------------------------------ #
    # key 约定
    # ------------------------------------------------------------------ #

    @staticmethod
    def run_key(agent_id: str, conversation_id: str, client_request_id: str) -> str:
        """同一 agent + 同一会话 + 同一请求号 = 同一次意图。

        带上 `agentId` 是因为同一 `conversationId` 可以切到不同数据源的 agent 上。
        """
        return f"idem:run:{agent_id}:{conversation_id}:{client_request_id}"

    @staticmethod
    def resume_key(thread_id: str, client_request_id: str) -> str:
        """恢复的幂等键必须是"这一 thread 的这一次确认"。

        不能只用 `threadId`：用户可能先否决、再改主意重新确认，
        两次是不同的业务意图，共用一把锁会把第二次挡掉。
        """
        return f"idem:resume:{thread_id}:{client_request_id}"

    # ------------------------------------------------------------------ #

    def _acquire_local(self, key: str, value: str, ttl: int) -> tuple[bool, str]:
        if self._degraded is False:
            self._degraded = True
            log.warning("idempotency 使用进程内字典：重启即丢，多副本之间不共享")
        now = time.monotonic()
        # 顺手清过期项：长跑进程里"只加不删"的字典是内存泄漏的经典形态
        if len(self._local) > 1024:
            self._local = {k: v for k, v in self._local.items() if v[1] > now}
        hit = self._local.get(key)
        if hit is not None and hit[1] > now:
            return False, hit[0]
        self._local[key] = (value, now + ttl)
        return True, ""


__all__ = ["IdempotencyRepository"]

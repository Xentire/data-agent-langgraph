# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""编排态仓库（RedisCheckpointer）。

为什么是 Redis 而不是继续用 MySQL：
- **写入频率**：一次会话每个节点完成都写一次（10~20 次），MySQL 单行大字段更新会放大 binlog 与 undo；
- **TTL 语义**：会话态天生是"过期即弃"，Redis TTL 一条命令搞定，MySQL 要定时任务清理；
- **延迟**：HITL 恢复要在几百毫秒内读到快照，Redis 是内存读。

代价与对策：
1. `RedisSaver` 依赖 **RedisJSON + RediSearch**，必须是 `redis/redis-stack` 镜像，普通 Redis 会启动即报错。
2. Redis 不是"强一致账本"，所以 checkpoint 只放**编排中间态**，业务结果仍由 Java 落 MySQL。
3. 多副本下同一 thread 只能有一个写者 → 用网关的会话粘性路由保证（见 03-rollout）。

对外**只暴露 `GraphSnapshot`**：上层不该知道 LangGraph 内部 `StateSnapshot` 长什么样，
否则 `aget_state` 一升级引用 `task.interrupts` 的代码会散落在业务里。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger(__name__)


@dataclass(slots=True)
class GraphSnapshot:
    """一次 rebound 后的编排快照：够 service 判断"要不要等人、跑到第几步"。"""

    thread_id: str
    values: dict[str, Any] = field(default_factory=dict)
    next_nodes: list[str] = field(default_factory=list)
    interrupt_id: str = ""

    @property
    def paused(self) -> bool:
        """`next` 非空 == 图还没跑完。挂起（HITL）与"卡住"在这里同形，靠业务区分。"""
        return bool(self.next_nodes)


class CheckpointRepository:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._graph: CompiledStateGraph | None = None

    def attach(self, graph: CompiledStateGraph) -> None:
        """图编译完成后注入。LangGraph 的状态读取只能走 compiled graph，绕不开。"""
        self._graph = graph

    @asynccontextmanager
    async def open(self) -> AsyncIterator[BaseCheckpointSaver]:
        """产出 checkpointer，退出时释放 Redis 连接。"""
        if self._settings.checkpoint_backend == "memory":
            from langgraph.checkpoint.memory import InMemorySaver

            log.warning("checkpoint backend = memory：仅用于本地开发，重启即丢，且不支持多副本")
            yield InMemorySaver()
            return

        try:
            from langgraph.checkpoint.redis.aio import AsyncRedisSaver
        except ImportError as exc:  # pragma: no cover - 依赖缺失时的降级
            log.error("langgraph-checkpoint-redis 不可用，降级为内存 checkpoint: %s", exc)
            from langgraph.checkpoint.memory import InMemorySaver

            yield InMemorySaver()
            return

        async with AsyncRedisSaver.from_conn_string(
            self._settings.redis_dsn,
            # RESP2：redis-py 8 默认 RESP3，握手先发 `HELLO 3`，Redis < 6.0 不认这个命令
            connection_args={"protocol": self._settings.redis_protocol},
            # TTL 让"用户关掉页面就再也不回来"的会话自动消失，避免 Redis 无限膨胀
            ttl={
                "default_ttl": max(1, self._settings.checkpoint_ttl_seconds // 60),
                "refresh_on_read": True,
            },
        ) as saver:
            # 建索引（RediSearch）。不调用则第一次 put 会因索引缺失失败
            await saver.setup()
            log.info("redis checkpointer ready: %s", self._settings.redis_safe_url)
            yield saver

    async def ping(self) -> bool:
        """readiness 探针用：直连 Redis 探活，不依赖 LangGraph 内部对象。

        memory 后端返回 True —— 那是配置选择而不是故障，别让探针把本地开发拦在门外。
        """
        if self._settings.checkpoint_backend == "memory":
            return True
        try:
            from redis.asyncio import Redis

            client = Redis.from_url(self._settings.redis_dsn, protocol=self._settings.redis_protocol)
            try:
                await client.ping()
            finally:
                await client.aclose()
        except Exception:  # noqa: BLE001 - 探针就是要吞掉所有异常
            return False
        return True

    async def snapshot(self, thread_id: str) -> GraphSnapshot:
        if self._graph is None:  # pragma: no cover - 启动顺序保证
            raise RuntimeError("CheckpointRepository 尚未绑定 graph")
        snap = await self._graph.aget_state({"configurable": {"thread_id": thread_id}})
        return GraphSnapshot(
            thread_id=thread_id,
            values=dict(snap.values or {}),
            next_nodes=[str(n) for n in (getattr(snap, "next", ()) or ())],
            interrupt_id=self._interrupt_id(snap),
        )

    @staticmethod
    def _interrupt_id(snapshot: Any) -> str:
        """拿到本次挂起的 interrupt id，用于 resume 时对账。取不到就现生成一个。"""
        for task in getattr(snapshot, "tasks", ()) or ():
            for item in getattr(task, "interrupts", ()) or ():
                value = getattr(item, "id", None)
                if value:
                    return str(value)
        return str(uuid.uuid4())

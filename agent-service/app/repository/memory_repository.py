# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""多轮会话记忆持久化（跨 turn，独立于 checkpoint）。

为什么不用 LangGraph 的 `add_messages` 把历史塞进 state：
一次 run 的 state 会被反复 checkpoint，历史消息跟着一起写，越聊越慢。
这里把"对话摘要"单独存 Redis，每次 run 开始时拼成一段文本注入 prompt 即可。

`AgentState` 里能放的东西都受 checkpoint 大小约束，所以这里是**第二个存储**，
两者生命周期不同：checkpoint 跟 thread，记忆跟 conversation。
"""

from __future__ import annotations

import json
import time
from typing import Any

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger(__name__)

MAX_TURNS = 8
KEY_PREFIX = "agent:memory:"


class ConversationMemoryRepository:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._redis: Any | None = None
        self._local: dict[str, list[dict[str, str]]] = {}

    async def _client(self) -> Any | None:
        if self._redis is not None:
            return self._redis
        try:
            from redis.asyncio import Redis

            self._redis = Redis.from_url(
                self._settings.redis_dsn,
                decode_responses=True,
                protocol=self._settings.redis_protocol,
            )
            await self._redis.ping()
            return self._redis
        except Exception as exc:  # noqa: BLE001 - 本地无 Redis 时退化为进程内存
            log.warning("conversation memory falls back to in-process: %s", exc)
            self._redis = False  # type: ignore[assignment]
            return None

    async def ping(self) -> bool:
        """readiness 探针用。降级到进程内存时返回 True —— 那不是故障，只是不可扩展。"""
        client = await self._client()
        if client is False or client is None:  # type: ignore[comparison-overlap]
            return True
        try:
            await client.ping()
        except Exception:  # noqa: BLE001
            return False
        return True

    async def load(self, conversation_id: str) -> str:
        turns = await self._read(conversation_id)
        if not turns:
            return ""
        return "\n".join(f"{'用户' if t['role'] == 'user' else '助手'}：{t['content']}" for t in turns)

    async def append_turn(self, conversation_id: str, question: str, answer_summary: str) -> None:
        turns = await self._read(conversation_id)
        turns.append({"role": "user", "content": question[:500]})
        if answer_summary:
            turns.append({"role": "assistant", "content": answer_summary[:1000]})
        turns = turns[-MAX_TURNS * 2 :]
        await self._write(conversation_id, turns)

    async def clear(self, conversation_id: str) -> None:
        client = await self._client()
        if client:
            await client.delete(KEY_PREFIX + conversation_id)
        else:
            self._local.pop(conversation_id, None)

    # ------------------------------------------------------------------ #

    async def _read(self, conversation_id: str) -> list[dict[str, str]]:
        client = await self._client()
        if not client:
            return list(self._local.get(conversation_id, []))
        raw = await client.get(KEY_PREFIX + conversation_id)
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        # 写入的形状是 {"turns": [...], "updated_at": ...}，读取必须按同一个形状解。
        # 早期实现只认 list，导致"写得进去、永远读不出来"——多轮记忆实际上是空的，
        # 表现是 query_enhance 永远跳过、指代类问题被 feasibility 判成不可执行。
        if isinstance(data, dict):
            turns = data.get("turns")
            return turns if isinstance(turns, list) else []
        return data if isinstance(data, list) else []

    async def _write(self, conversation_id: str, turns: list[dict[str, str]]) -> None:
        client = await self._client()
        if not client:
            self._local[conversation_id] = turns
            return
        await client.set(
            KEY_PREFIX + conversation_id,
            json.dumps({"turns": turns, "updated_at": time.time()}, ensure_ascii=False),
            ex=self._settings.memory_ttl_seconds,
        )

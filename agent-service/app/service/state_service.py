# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""编排状态查询（运维排查用）。

单独一个 Service 而不是塞进 controller：
controller 的正确返回依赖两件业务判断 —— 「算出进行到第几步」和「认出这是挂起还是跑完」，
这两件事需要在别处复用（例如灰度时的状态对账），放 controller 里就只能靠复制。
"""

from __future__ import annotations

from app.domain.wire import StateSnapshot
from app.repository.checkpoint_repository import CheckpointRepository


class StateService:
    def __init__(self, checkpoints: CheckpointRepository) -> None:
        self._checkpoints = checkpoints

    async def snapshot(self, thread_id: str) -> StateSnapshot:
        snap = await self._checkpoints.snapshot(thread_id)
        return StateSnapshot(
            thread_id=thread_id,
            next_nodes=snap.next_nodes,
            paused=snap.paused,
            plan=snap.values.get("plan") or None,
            current_step=int(snap.values.get("current_step") or 0),
            total_steps=int(snap.values.get("total_steps") or 0),
        )

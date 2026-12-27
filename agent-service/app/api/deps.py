# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""路由层依赖注入把 `app.state` 里的单例取出来，交给 controller。

为什么不直接在 controller 里 `request.app.state.xxx`：
那样每个 handler 都重复一次判空 + 503，而且类型全丢（IDE 看不出是 GatewayRepository 还是别的）。
集中在这里之后，controller 的函数签名就是它的依赖清单，单测时换个 `dependency_overrides` 即可。
"""

from __future__ import annotations

from fastapi import Depends, Request

from app.repository.checkpoint_repository import CheckpointRepository
from app.repository.gateway_repository import GatewayRepository
from app.repository.idempotency_repository import IdempotencyRepository
from app.repository.memory_repository import ConversationMemoryRepository
from app.service.llm_capability_service import LlmCapabilityService
from app.service.run_service import RunService
from app.service.state_service import StateService


def _pick(request: Request, key: str, klass: type):  # noqa: ANN202 - 返回类型由调用处标注
    value = getattr(request.app.state, key, None)
    if value is None:  # pragma: no cover - 只在启动失败/生命周期外被调用时出现
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail=f"{klass.__name__} 尚未就绪")
    return value


def get_run_service(request: Request) -> RunService:
    return _pick(request, "run_service", RunService)


def get_state_service(request: Request) -> StateService:
    return _pick(request, "state_service", StateService)


def get_gateway(request: Request) -> GatewayRepository:
    return _pick(request, "gateway", GatewayRepository)


def get_memory(request: Request) -> ConversationMemoryRepository:
    return _pick(request, "memory", ConversationMemoryRepository)


def get_checkpoints(request: Request) -> CheckpointRepository:
    return _pick(request, "checkpoints", CheckpointRepository)


def get_llm_capability(request: Request) -> LlmCapabilityService:
    return _pick(request, "llm_capability", LlmCapabilityService)


def get_idempotency(request: Request) -> IdempotencyRepository:
    return _pick(request, "idempotency", IdempotencyRepository)


__all__ = [
    "Depends",
    "get_checkpoints",
    "get_gateway",
    "get_idempotency",
    "get_llm_capability",
    "get_memory",
    "get_run_service",
    "get_state_service",
]

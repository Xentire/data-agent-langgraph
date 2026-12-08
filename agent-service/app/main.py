# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""FastAPI 应用入口。

启动顺序（每一步失败都应该让进程直接退出，而不是带病运行）：
1. 日志
2. checkpointer（Redis 连接 + 建索引）
3. 依赖装配 + graph 编译（同时校验 `interrupt()` 是否具备 checkpointer）
4. service 就绪

这里不做任何业务：**只管生命周期与 HTTP 外壳**。
路由挂载见 `app/api/router.py`，依赖装配见 `app/core/container.py`。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.core.config import get_settings
from app.core.container import build_container
from app.core.logging import get_logger, setup_logging
from app.repository.checkpoint_repository import CheckpointRepository
from app.service.run_service import TooManyRuns

settings = get_settings()
setup_logging(settings.log_level)
log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    checkpoints = CheckpointRepository(settings)
    async with checkpoints.open() as saver:
        container = build_container(settings, saver, checkpoints)
        # 幂等的连接独立于 checkpointer：本地 checkpoint 可以用 memory，
        # 但幂等一旦多副本就必须共享 Redis，两者不能互相绑死
        await container.idempotency.open()

        # app.state 是 FastAPI 提供的进程级作用域；这里只放"别人的依赖"，不放业务状态
        app.state.settings = settings
        app.state.container = container
        app.state.graph = container.graph
        app.state.gateway = container.gateway
        app.state.memory = container.memory
        app.state.checkpoints = container.checkpoints
        app.state.idempotency = container.idempotency
        app.state.run_service = container.run_service
        app.state.state_service = container.state_service
        app.state.llm_capability = container.llm_capability
        log.info(
            "agent-service ready: env=%s checkpoint=%s idempotency=%s",
            settings.env,
            settings.checkpoint_backend,
            container.idempotency.backend,
        )
        try:
            yield
        finally:
            # 优雅停机：先掐活着的 run（协程），再关连接池，顺序不能反
            await container.run_service.shutdown()
            await container.idempotency.aclose()
            await container.gateway.aclose()
            log.info("agent-service stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title="DataAgent Agent Runtime",
        version="0.2.0",
        description="决策层：LangGraph StateGraph + RedisCheckpointer + HITL + Plan-and-Execute",
        lifespan=lifespan,
        docs_url="/docs" if settings.env != "prod" else None,
    )
    app.include_router(api_router)

    @app.exception_handler(TooManyRuns)
    async def _too_many(_: Request, exc: TooManyRuns) -> JSONResponse:
        # controller 已经处理过一处；这里是给未来新增路由兜底，避免漏试导致 500
        return JSONResponse(status_code=429, content={"code": "TOO_MANY_RUNS", "message": str(exc)})

    return app


app = create_app()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=settings.env == "dev")

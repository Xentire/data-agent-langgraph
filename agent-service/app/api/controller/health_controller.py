# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""探针与运行指标（对应 Java 的 Ops Controller）。

K8s 上三个探针的分工必须清楚，混用会在故障时把好实例杀掉：

- liveness：进程还在跑吗。**不查依赖** —— Redis 抖一下就重启实例是经典的"抖动放大"。
- readiness：现在能接流量吗。查网关、Redis 等下游连通性。
- startup：慢启动保护（加载图、建 checkpoint 索引）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import get_checkpoints, get_gateway
from app.repository.checkpoint_repository import CheckpointRepository
from app.repository.gateway_repository import GatewayRepository

router = APIRouter(tags=["ops"])


@router.get("/healthz", summary="liveness")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="readiness")
async def readyz(
    request: Request,
    response: Response,
    gateway: GatewayRepository = Depends(get_gateway),
    checkpoints: CheckpointRepository = Depends(get_checkpoints),
) -> dict[str, object]:
    checks: dict[str, bool] = {
        "graph": getattr(request.app.state, "graph", None) is not None,
        "gateway": await gateway.ping(),
        "checkpoint": await checkpoints.ping(),
    }
    ok = all(checks.values())
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"ready": ok, "checks": checks}


@router.get("/metrics", summary="Prometheus 指标（骨架）")
async def metrics(request: Request) -> Response:
    service = getattr(request.app.state, "run_service", None)
    active = getattr(service, "active", 0) if service else 0
    body = (
        "# HELP agent_active_runs 当前进程内活跃 run 数\n"
        "# TYPE agent_active_runs gauge\n"
        f"agent_active_runs {active}\n"
    )
    return Response(content=body, media_type="text/plain; version=0.0.4")

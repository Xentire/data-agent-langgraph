# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""HTTP 入口：run 的创建 / 恢复 / 取消 / 状态查询（对应 Java 的 Controller）。

Controller 只允许做三件事：参数校验、HTTP 状态码映射、调用一个 Service。
**没有任何业务语义**：不认识的 agentId 直接透传，权限由网关负责 ——
Agent 服务即使被内网其他系统直接调用，也拿不到任何业务数据（能力 API 会二次校验签名）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.api.deps import get_idempotency, get_run_service, get_state_service
from app.core.security import require_service_token
from app.domain.wire import SSE_HEADERS, RunRequest, StateSnapshot
from app.repository.idempotency_repository import IdempotencyRepository
from app.service.run_service import RunService, TooManyRuns
from app.service.state_service import StateService

router = APIRouter(
    prefix="/agent/v1",
    tags=["agent-runtime"],
    dependencies=[Depends(require_service_token)],
)


def _sse(frames: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        frames,
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
    )


@router.post("/runs", summary="新建一次分析 run（SSE 流式返回）")
async def create_run(
    req: RunRequest,
    service: RunService = Depends(get_run_service),
    idem: IdempotencyRepository = Depends(get_idempotency),
) -> StreamingResponse:
    if req.is_resume:
        raise HTTPException(status_code=400, detail="恢复请调用 /runs/{threadId}/resume")
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="query 不能为空")

    # 请求级幂等：同一 (agent, conversation, clientRequestId) 在窗口内只允许一个 run。
    # 缺 clientRequestId 时不做（老网关 / 手工 curl 兼容），走原来的路径。
    idem_key = (
        IdempotencyRepository.run_key(req.agent_id, req.conversation_id, req.client_request_id)
        if req.client_request_id
        else ""
    )
    if idem_key:
        acquired, existing = await idem.acquire(idem_key, req.thread_id or "")
        if not acquired:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"重复请求：同一问题已在分析中（threadId={existing or '-'}）",
            )

    try:
        session = service.create(req)
    except TooManyRuns as exc:
        # 没真正开跑：把窗口还回去，否则用户要空等 60s 才能重试
        if idem_key:
            await idem.release(idem_key)
        # 429 而不是排队：分析类请求等几十秒才开头，用户早走了，还会拖垮后续请求
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc

    return _sse(session.frames())


@router.post("/runs/{thread_id}/resume", summary="人工确认后恢复执行（HITL）")
async def resume_run(
    thread_id: str,
    req: RunRequest,
    service: RunService = Depends(get_run_service),
    idem: IdempotencyRepository = Depends(get_idempotency),
) -> StreamingResponse:
    if req.resume is None:
        raise HTTPException(status_code=400, detail="缺少 resume 载荷")
    req.thread_id = thread_id

    # 用 clientRequestId 而不是只用 threadId：用户可能先否决、再改主意重新确认，
    # 那是两次不同的业务意图，共用一把锁会把第二次挡掉
    idem_key = (
        IdempotencyRepository.resume_key(thread_id, req.client_request_id)
        if req.client_request_id
        else ""
    )
    if idem_key:
        acquired, _ = await idem.acquire(idem_key, "1")
        if not acquired:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="重复确认：这次人工确认已提交过")

    try:
        session = service.resume(req)
    except ValueError as exc:
        if idem_key:
            await idem.release(idem_key)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        if idem_key:
            await idem.release(idem_key)
        # 409：同一 thread 正在执行，客户端重复提交
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _sse(session.frames())


@router.post("/runs/{thread_id}/cancel", summary="取消正在执行的 run")
async def cancel_run(
    thread_id: str, service: RunService = Depends(get_run_service)
) -> dict[str, bool]:
    return {"cancelled": await service.cancel(thread_id)}


@router.get("/runs/{thread_id}/state", response_model=StateSnapshot, summary="运维排查用")
async def run_state(
    thread_id: str, service: StateService = Depends(get_state_service)
) -> StateSnapshot:
    return await service.snapshot(thread_id)

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""反向能力 HTTP 入口：Java 业务侧调用 Python 拿 LLM 推理结果。

复用与 `runs_controller` 同一套 `require_service_token` 鉴权：
Java 已经是这个服务的调用方，没必要为反向能力再引入一套凭证。

响应状态码的关键取舍 —— **LLM 失败返回 200 + error 字段，而不是 5xx**。
因为调用方是"会话标题生成"这类非关键路径：
它应该看到 `error` 后自己降级（用首句话截断当标题），
而不是触发 WebClient 的重试/熔断，那只会把一次标题失败放大成网关可用性问题。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_llm_capability
from app.core.security import require_service_token
from app.domain.capability import LlmCompleteRequest, LlmCompleteResponse
from app.service.llm_capability_service import LlmCapabilityService

router = APIRouter(
    prefix="/agent/v1/capabilities",
    tags=["capabilities"],
    dependencies=[Depends(require_service_token)],
)


@router.post(
    "/llm/complete",
    response_model=LlmCompleteResponse,
    summary="非流式 LLM 补全（供 Java 业务侧使用）",
)
async def llm_complete(
    req: LlmCompleteRequest,
    service: LlmCapabilityService = Depends(get_llm_capability),
) -> LlmCompleteResponse:
    return await service.complete(req)

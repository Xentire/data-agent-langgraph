# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""反向能力：把 LLM 推理能力借给 Java 的业务侧使用。

为什么这个 Service 存在，而不是让 Java 直接引 spring-ai：
一旦 Java 保留自己的 ChatModel，"模型在哪里"就有了两个答案。
运营改配置只改得动一边，故障排查时最先怀疑的永远不是这条隐性链路。

这里刻意**不做**三件事：

1. 不做超时控制 —— 由调用方（Java 的 WebClient）设。
   Python 侧再设一层会导致两层超时叠加，出问题时说不清是谁先掐的。
2. 不做重试 —— 重试策略属于调用方编排；这里是单次调用语义。
3. 不做会话记忆 —— 调用方需要多轮就自己带上下文，服务不隐式持有对方的状态。
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.capability import LlmCompleteRequest, LlmCompleteResponse
from app.domain.llm import LlmUsage
from app.repository.llm_repository import LlmRepository

log = get_logger(__name__)


class LlmCapabilityService:
    """进程级单例：无状态，只有 settings 与 LLM 仓库。"""

    def __init__(self, settings: Settings, llm: LlmRepository) -> None:
        self._settings = settings
        self._llm = llm

    async def complete(self, req: LlmCompleteRequest) -> LlmCompleteResponse:
        usage = LlmUsage()
        try:
            model = self._llm.build_model(
                req.model_spec,
                temperature=req.temperature,
            )
        except RuntimeError as exc:
            # 没配模型是**配置错误**，不是 5xx：Java 侧应记录告警并使用兜底策略
            log.warning("llm capability unavailable: %s", exc)
            return LlmCompleteResponse(text="", usage={}, error="MODEL_NOT_CONFIGURED")

        messages: list[Any] = []
        if req.system:
            messages.append(SystemMessage(content=req.system))
        messages.append(HumanMessage(content=req.user))

        try:
            text = await self._llm.complete(model, messages, usage)
        except Exception as exc:  # noqa: BLE001 - 反向能力出任何错都要给 Java 一个可判定的响应
            log.warning("llm capability call failed: %s", exc)
            return LlmCompleteResponse(text="", usage=usage.as_dict(), error="LLM_UPSTREAM_ERROR")

        return LlmCompleteResponse(text=text, usage=usage.as_dict())

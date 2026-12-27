# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""反向能力接口的契约模型（Java -> Python）。

方向要说清楚，否则后面一定会有人把两边搞反：

- **正向**：Python -> Java `/internal/agent/v1/**`，取"事实"（schema / 知识 / SQL / 沙箱）。
- **反向**：Java -> Python `/agent/v1/capabilities/**`，取"推理"（LLM）。

以前 Java 自己 `new OpenAiChatModel(...)` 生成会话标题，等于"业务侧也持有一份模型凭证"。
两条链路各配一份 key 的结果是：运营在管理端把模型切成 qwen-max，会话标题还停在 gpt-4o-mini，
而这种差异不会有任何报错 —— 它只是悄悄变蠢。

所以 Java 侧任何需要 LLM 的地方（当前只有会话标题，未来可能有实体识别、SQL 静态解释），
一律回到这里，模型配置的唯一来源仍然是网关下发的 `model_config`。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

__all__ = ["LlmCompleteRequest", "LlmCompleteResponse"]


class LlmCompleteRequest(BaseModel):
    """一次非流式补全请求。

    `model_spec` 允许 Java 把自己从 `model_config` 读到的配置带过来，
    这样"标题用的模型"和"分析用的模型"天然是同一个；
    不传则退回 Agent 服务的本地兜底配置。

    入站字段是 **camelCase**（`modelSpec` / `maxTokens`），与 Java Jackson 默认序列化
    及 `docs/refactor/02-protocol.md` 对齐；这里和 `domain/wire.py` 用同一套 alias 配置。
    之前漏了 alias_generator，Pydantic 会静默忽略 `modelSpec`（extra=ignore），
    导致 `model_spec` 恒为 None、每次调用都返回 `MODEL_NOT_CONFIGURED`。
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")

    user: str = Field(min_length=1, max_length=20_000, description="用户提示词")
    system: str = Field(default="", max_length=20_000, description="系统提示词，可为空")
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0, le=32_000)
    model_spec: dict[str, Any] | None = Field(default=None, description="模型配置，缺省用本地兜底")


class LlmCompleteResponse(BaseModel):
    text: str = ""
    usage: dict[str, int] = Field(default_factory=dict)
    # 模型侧故障与"网关未配模型"要区分开：前者 Java 可重试，后者重试一万次也没用
    error: str | None = None

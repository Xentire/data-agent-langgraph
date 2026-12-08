# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""LLM 供应商调用仓库（对应 Java 里对接外部服务的 Repository）。

两个刻意选择：

1. **模型配置由网关下发**（`model_config` 表是唯一来源）。Python 侧不读配置文件里的模型名，
   避免"Java 改了模型、Python 还在用旧的"这种灰度期经典事故。
2. **统一走 `astream`**。节点内部必须逐 token 拿，才能把 token 立刻推进 SSE；
   如果节点用 `ainvoke`，用户会盯着空白屏等到整段生成完。

不在这里做的结果缓存 / 断点续传：一次分析的成本主要在 SQL 执行，
缓存 LLM 输出省下的钱有限，却会引入"同样的问法给出不同的 SQL"这类排障噩梦。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.domain.llm import LlmUsage


class LlmRepository:
    """按 run 维度构建模型实例。

    不做跨请求缓存：模型配置可能在灰度期被运营改动，缓存会让改动延迟生效；
    `ChatOpenAI` 构造成本很低（只是包一层 http 客户端）。同一 run 内的复用交给 `GraphDeps`。
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def build_model(self, spec: dict[str, Any] | None, *, temperature: float | None = None) -> ChatOpenAI:
        spec = spec or {}
        base_url = str(spec.get("baseUrl") or self._settings.fallback_base_url or "").strip()
        api_key = str(spec.get("apiKey") or self._settings.fallback_api_key or "").strip()
        model = str(spec.get("model") or self._settings.fallback_model or "").strip()

        if not (base_url and api_key and model):
            raise RuntimeError("模型配置缺失：baseUrl / apiKey / model 必须由网关下发")

        return ChatOpenAI(
            model=model,
            base_url=base_url,
            api_key=api_key,  # type: ignore[arg-type]
            temperature=temperature if temperature is not None else self._settings.llm_temperature,
            max_tokens=int(spec.get("maxTokens") or self._settings.llm_max_tokens),
            timeout=self._settings.llm_timeout_seconds,
            max_retries=self._settings.llm_max_retries,
            streaming=True,
            # 让最后一帧带 usage 用于计量；部分网关不支持时静默忽略
            stream_usage=True,
        )

    async def stream(
        self,
        model: ChatOpenAI,
        messages: Sequence[BaseMessage],
        usage: LlmUsage | None = None,
    ) -> AsyncIterator[str]:
        # 必须是异步生成器（yield），写成 `return stream_tokens(...)` 会返回 coroutine，
        # 调用方 `async for` 会在运行时才炸 TypeError
        async for delta in stream_tokens(model, messages, usage):
            yield delta

    async def complete(
        self,
        model: ChatOpenAI,
        messages: Sequence[BaseMessage],
        usage: LlmUsage | None = None,
    ) -> str:
        return await complete_text(model, messages, usage)


def to_messages(system: str | None, user: str) -> list[BaseMessage]:
    """system 可选 + user 必填：绝大多数节点就是这两条消息，别让每个节点拼三遍列表。"""
    messages: list[BaseMessage] = []
    if system:
        messages.append(SystemMessage(content=system))
    messages.append(HumanMessage(content=user))
    return messages


def chunk_text(chunk: Any) -> str:
    """兼容不同版本/不同厂商的 chunk 结构（str content 或 block list）。"""
    content = getattr(chunk, "content", chunk)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text", "")))
            else:
                parts.append(str(part))
        return "".join(parts)
    return "" if content is None else str(content)


async def stream_tokens(
    model: ChatOpenAI,
    messages: Sequence[BaseMessage],
    usage: LlmUsage | None = None,
) -> AsyncIterator[str]:
    """逐 token 产出文本；同时把 usage 累加到 `usage`。"""
    if usage is not None:
        usage.calls += 1
    async for chunk in model.astream(list(messages)):
        text = chunk_text(chunk)
        if text:
            yield text
        if usage is not None:
            usage.merge_metadata(getattr(chunk, "usage_metadata", None))


async def complete_text(
    model: ChatOpenAI,
    messages: Sequence[BaseMessage],
    usage: LlmUsage | None = None,
) -> str:
    """需要完整结果再做结构化解析时使用（如关系校验、可行性判断）。"""
    if usage is not None:
        usage.calls += 1
    resp = await model.ainvoke(list(messages))
    if usage is not None:
        usage.merge_metadata(getattr(resp, "usage_metadata", None))
    return chunk_text(resp)

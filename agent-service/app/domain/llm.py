# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""单次 LLM 调用的用量累计。

放在 domain 而不是 repository：这张表最终要随 `usage` 汇总回传给 Java 计量，
service 与 graph 节点都会构造它，仓库层只负责把 provider 的 metadata 灌进来。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage


def to_messages(system: str | None, user: str) -> list[BaseMessage]:
    """system 可选 + user 必填：绝大多数节点就是这两条消息。

    放在 domain 而不是 repository，是因为节点组装消息时只敢依赖 domain ——
    一旦为了拿这个函数去 import repository，节点就能顺手调网关了。
    """
    messages: list[BaseMessage] = []
    if system:
        messages.append(SystemMessage(content=system))
    messages.append(HumanMessage(content=user))
    return messages


@dataclass(slots=True)
class LlmUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    def merge_metadata(self, metadata: dict[str, Any] | None) -> None:
        if not metadata:
            return
        self.prompt_tokens += int(metadata.get("input_tokens") or 0)
        self.completion_tokens += int(metadata.get("output_tokens") or 0)

    def as_dict(self) -> dict[str, int]:
        return {
            "promptTokens": self.prompt_tokens,
            "completionTokens": self.completion_tokens,
            "totalTokens": self.prompt_tokens + self.completion_tokens,
            "calls": self.calls,
        }

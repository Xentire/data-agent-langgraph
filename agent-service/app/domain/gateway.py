# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""网关能力 API 的返回模型（对应 Java 的 dto 包）。

为什么把 DTO 从 `GatewayRepository` 里拆出来：
Java 里 Repository 依赖 dto，dto 不依赖 Repository；如果混在一个文件，
上层（service / graph 节点）为了拿一个 `SqlResult` 就得连带 import HTTP 客户端。
拆开之后，单测 Fake 只需实现仓库接口，DTO 直接复用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class GatewayError(RuntimeError):
    """能力调用失败。**可重试性必须显式声明**，决定是否回到 LangGraph 的重试边。"""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(slots=True)
class AgentContext:
    """智能体运行上下文：由网关下发，Python 侧只读，不缓存跨请求。"""

    agent_id: str
    dialect: str = "MySQL"
    model: dict[str, Any] = field(default_factory=dict)
    max_sql_retry: int = 3
    max_python_retry: int = 5
    human_review_default: bool = False
    schema_top_k: int = 10


@dataclass(slots=True)
class SqlResult:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False
    elapsed_ms: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def preview(self, limit: int = 20) -> str:
        head = [", ".join(map(str, self.columns))]
        head += [" | ".join("" if v is None else str(v) for v in row) for row in self.rows[:limit]]
        more = "" if len(self.rows) <= limit else f"\n...(共 {len(self.rows)} 行，已省略)"
        return "\n".join(head) + more


@dataclass(slots=True)
class PythonResult:
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.exit_code == 0

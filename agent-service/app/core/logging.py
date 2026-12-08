# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""结构化日志：一行一个 JSON，便于 Loki/ES 直接按 threadId、node 检索。"""

from __future__ import annotations

import json
import logging
import sys
import time
from contextvars import ContextVar
from typing import Any

# 贯穿一次 run 的上下文：网关 traceId、threadId、agentId
# 用 None 作默认值，避免多个请求共享同一个可变 dict（ContextVar 的经典坑）
_trace_ctx: ContextVar[dict[str, Any] | None] = ContextVar("trace_ctx", default=None)


def _ctx() -> dict[str, Any]:
    value = _trace_ctx.get()
    if value is None:
        value = {}
        _trace_ctx.set(value)
    return value


def bind_trace(**kwargs: Any) -> None:
    ctx = dict(_ctx())
    ctx.update({k: v for k, v in kwargs.items() if v is not None})
    _trace_ctx.set(ctx)


def current_trace() -> dict[str, Any]:
    return dict(_ctx())


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update(current_trace())
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())
    # 降噪
    for noisy in ("httpx", "httpcore", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)

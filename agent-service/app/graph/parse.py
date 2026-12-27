# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""模型输出解析容错。

小模型经常输出：```json 围栏、前后带解释、结尾多余逗号。
这里集中处理，避免每个节点各写一遍正则。
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"```(?:json|JSON)?\s*|\s*```", re.MULTILINE)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def json_object(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = _FENCE.sub("", text).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    candidate = _TRAILING_COMMA.sub(r"\1", cleaned[start : end + 1])
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


_TRUE_WORDS = {"true", "yes", "y", "1", "ok", "是", "可以", "能", "可行", "可执行"}
_FALSE_WORDS = {"false", "no", "n", "0", "否", "不", "不能", "不可", "不可行", "不可执行"}


def as_bool(value: Any, default: bool = False) -> bool:
    """容错布尔：模型经常把布尔写成 `"true（因为…）"`、`"不可"`、`"可行，"` 这类带解释的串。

    认不出时回落 `default`，**不要一律当 False**：`feasibility` / `semantic_check` 是"能不能继续"的
    闸门，一个没见过的写法就把整次分析掐断，比放行让下游节点失败更难排查（下游至少有 error 帧）。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_WORDS:
            return True
        if text in _FALSE_WORDS:
            return False
        # 前缀兜底：先判"不可/不能"，再判"可"，否则"不可执行"会被"可"误判为 True
        if text.startswith(("false", "no", "否", "不可", "不能", "不")):
            return False
        if text.startswith(("true", "yes", "是", "可以", "可行", "可")):
            return True
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def as_text(value: Any, limit: int = 500) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text[:limit]

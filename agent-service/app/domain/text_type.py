# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""文本类型（对应 Java 的 `enums/TextType.java`）。

重构后**不再使用 `$$$sql` 这类有状态标记**。
原 Java 实现靠「逐 chunk 比对 marker 切换 TextType」，强依赖模型输出的分块边界：
一旦 `$$$` 和 `sql` 被拆到两个 chunk，类型就切错了。新协议把类型变成**节点属性**：
节点是什么类型，产出的 token 就是什么类型，无状态、可重放。

旧标记只保留在 `strip_code_fence()` 里用于清洗模型偶发输出的 ``` 围栏。
"""

from __future__ import annotations

import re
from enum import StrEnum


class TextType(StrEnum):
    """与前端 `app/services/graph/index.ts` 的 TextType 严格一致。"""

    JSON = "JSON"
    PYTHON = "PYTHON"
    SQL = "SQL"
    HTML = "HTML"
    MARK_DOWN = "MARK_DOWN"
    RESULT_SET = "RESULT_SET"
    TEXT = "TEXT"


# 节点 -> 文本类型。这是「无状态类型」的唯一事实来源。
NODE_TEXT_TYPE: dict[str, TextType] = {
    "intent": TextType.TEXT,
    "evidence": TextType.TEXT,
    "query_enhance": TextType.TEXT,
    "schema_recall": TextType.TEXT,
    "table_relation": TextType.TEXT,
    "feasibility": TextType.TEXT,
    "planner": TextType.JSON,
    "plan_validate": TextType.TEXT,
    "human_review": TextType.TEXT,
    "executor": TextType.TEXT,
    "sql_generate": TextType.SQL,
    "semantic_check": TextType.TEXT,
    "sql_execute": TextType.RESULT_SET,
    "python_generate": TextType.PYTHON,
    "python_execute": TextType.TEXT,
    "python_analyze": TextType.TEXT,
    "report": TextType.MARK_DOWN,
}

_FENCE = re.compile(r"^```[a-zA-Z0-9_+-]*\n?|```$", re.MULTILINE)


def strip_code_fence(text: str) -> str:
    """去掉模型爱加的 ``` 围栏（只清围栏，不动内容）。"""
    return _FENCE.sub("", text).strip()


def resolve(node: str) -> TextType:
    return NODE_TEXT_TYPE.get(node, TextType.TEXT)

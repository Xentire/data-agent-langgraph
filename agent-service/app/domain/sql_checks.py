# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""SQL 的机械校验：能一眼看出是错的，就不要浪费一次模型调用。

为什么需要这一层：`prompts.SQL_GENERATE` 第 5、6 条已经把"算同比必须先取基期"
"不要用 COALESCE 把 NULL 变 0"写成了硬性要求，但**提示词只能提高概率，不能保证**。
实测 qwen3 系列在"近 12 个月各渠道同比"这类问题上会稳定退回下面的写法：

    WHERE m >= DATE_FORMAT(DATE_SUB(基准, INTERVAL 12 MONTH), '%Y-%m')
    ... LAG(gmv, 12) OVER (ORDER BY m)

窗口只有 12 个月，`LAG(12)` 的基期永远落在窗口外 → 同比整列 NULL。
模型不会报错，执行器也不会报错，最后报告里出现的是
"同比因基期缺失不可用"——把**写法错误**说成了**数据缺失**，这比直接失败更难查。

设计约束（很重要）：

1. **高精度优先**：宁可漏，不可错杀。误判的代价是白重生成一次 SQL、多花一次模型调用；
   漏判的代价只是一次 LLM 语义校验兜底。所以这里只收「有明确静态证据」的规则。
2. **不做语法分析**：不引 sqlglot / sqlparse，不为校验引入依赖。用括号配对 + 正则足够，
   因为这些规则只关心"出现了哪几个关键字、数字是几"。
3. **纯函数、无状态**：不读 Settings、不打日志，方便单测与跨节点复用。

已知漏判（刻意不修）：用**字面量**而不是 `INTERVAL` 划窗口的写法（`WHERE m >= '2025-11'`）
不会被拦。因为最常见的正确写法恰好也是这个形状——先在 CTE 里对全历史算 `LAG(12)`，
再在外层按字面量筛展示区间；按字面量跨度判断会把它误杀。这类留给 LLM 语义校验兜底。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 同比/环比至少要「12 期展示 + 12 期基期」= 24 个月，否则基期一定被窗口切掉
REQUIRED_LOOKBACK_MONTHS = 24

# 只有 LAG/LEAD 的第二参数 >= 12 才算"跨年比较"；LAG(1) 是普通环比，不受此限制
MIN_YOY_OFFSET = 12

_INTERVAL = re.compile(r"\binterval\s+(\d+)\s+(month|year)s?\b", re.IGNORECASE)
_INTEGER = re.compile(r"\d+")


@dataclass(frozen=True)
class SqlIssue:
    """一条机械校验发现的问题。`rule` 用常量便于日志聚合与按规则断言。"""

    rule: str
    message: str


RULE_BASE_TRUNCATED = "YOY_BASE_TRUNCATED"
RULE_BASE_ZEROED = "YOY_BASE_ZEROED"


def check_sql(sql: str) -> tuple[SqlIssue, ...]:
    """返回所有命中的问题；空元组表示没看出问题（不代表一定对）。"""
    if not sql or not sql.strip():
        return ()

    issues: list[SqlIssue] = []
    lookback = _max_lookback_months(sql)

    for name in ("lag", "lead"):
        for args in _call_args(sql, name):
            offset = _offset_months(args)
            if offset is None or offset < MIN_YOY_OFFSET:
                continue
            # 没有 INTERVAL 就无法判断窗口大小：不猜，交给 LLM 语义校验
            if lookback is None or lookback >= REQUIRED_LOOKBACK_MONTHS:
                continue
            issues.append(
                SqlIssue(
                    RULE_BASE_TRUNCATED,
                    f"检测到按 {offset} 期做同比/环比，但取数窗口最多只有 {lookback} 个月，"
                    f"基期必然落在窗口外、比较结果整列为 NULL。请把取数窗口扩到至少 "
                    f"{REQUIRED_LOOKBACK_MONTHS} 个月（展示区间仍可只取最近 {offset} 个月），"
                    "或改用自连接对齐上年同月。",
                )
            )
            break

    for name in ("coalesce", "ifnull", "nvl"):
        for args in _call_args(sql, name):
            parts = _split_args(args)
            if len(parts) < 2:
                continue
            if not _mentions_lag(parts[0]):
                continue
            if not _INTEGER.fullmatch(parts[1].strip()):  # 只认 0，NULL 是正确写法
                continue
            if int(parts[1].strip()) != 0:
                continue
            issues.append(
                SqlIssue(
                    RULE_BASE_ZEROED,
                    "检测到用 COALESCE/IFNULL 把同比基期的 NULL 补成 0。"
                    "'无基期'会被下游读成'零增长'，请保留 NULL（用 NULLIF 防除零即可）。",
                )
            )
            break

    return _dedupe(issues)


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #


def _max_lookback_months(sql: str) -> int | None:
    """SQL 里最长的回溯窗口（按 `INTERVAL n MONTH/YEAR` 估算）。

    取 **最大值** 而不是最小值：正确写法通常是"基期子查询回溯 24 个月、展示层取 12 个月"，
    此时最小值是 12，若按最小值判断会把正确 SQL 误判成错的。
    """
    months = [
        int(amount) * (12 if unit.lower() == "year" else 1)
        for amount, unit in _INTERVAL.findall(sql)
    ]
    return max(months) if months else None


def _call_args(sql: str, name: str) -> list[str]:
    """找出所有 `name(...)` 调用的括号内文本。

    自己配对括号而不是用正则：`LAG(SUM(x), 12)` 这种嵌套用 `\\([^)]*\\)` 一定截错。
    """
    out: list[str] = []
    lowered = sql.lower()
    cursor = 0
    token = f"{name}("
    while True:
        start = lowered.find(token, cursor)
        if start < 0:
            return out
        # 避免匹配到 my_lag( / x_lag(
        if start > 0 and (lowered[start - 1].isalnum() or lowered[start - 1] == "_"):
            cursor = start + 1
            continue
        depth = 0
        for pos in range(start + len(name), len(sql)):
            char = sql[pos]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    out.append(sql[start + len(name) + 1 : pos])
                    cursor = pos + 1
                    break
        else:  # 括号没闭合（半截 SQL），不猜
            return out


def _split_args(args: str) -> list[str]:
    """按顶层逗号切参数，忽略括号内的逗号。"""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for char in args:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(char)
    parts.append("".join(buf).strip())
    return parts


def _offset_months(args: str) -> int | None:
    """LAG/LEAD 的第二参数；省略时默认 1（上一期）。

    返回 None 表示偏移是变量或表达式，静态看不出是多少 —— 不猜。
    """
    parts = _split_args(args)
    if len(parts) < 2:
        return 1
    raw = parts[1].strip()
    return int(raw) if _INTEGER.fullmatch(raw) else None


def _mentions_lag(expr: str) -> bool:
    lowered = expr.lower()
    return "lag(" in lowered or "lead(" in lowered


def _dedupe(issues: list[SqlIssue]) -> tuple[SqlIssue, ...]:
    """同一规则只说一次：重复 12 次同样的告警只会把 prompt 撑大。"""
    seen: dict[str, SqlIssue] = {}
    for issue in issues:
        seen.setdefault(issue.rule, issue)
    return tuple(seen.values())

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""图状态定义。

设计要点：
1. **只放"决策需要的东西"**：不放连接串、不放权限、不放完整结果集（大对象只放摘要 + 前 N 行）。
2. **累加型字段用 reducer**：`step_results` / `usage` 用 `operator.add`，节点只 append，
   LangGraph 负责合并；否则并发节点会互相覆盖。
3. **所有字段 `total=False`**：图在不同分支下只填一部分字段，避免每加一个节点就要改全量初始化。
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class StepResult(TypedDict, total=False):
    """单步执行结果：给下游节点和报告用，**不是**给人看的全量数据。"""

    step: int
    node: str
    ok: bool
    summary: str
    sql: str
    columns: list[str]
    rows: list[list[Any]]      # 已裁剪到 max_rows
    row_count: int
    truncated: bool
    elapsed_ms: int
    error: str


class AgentState(TypedDict, total=False):
    # ---------------- 入参（网关授权后的事实，只透传） ----------------
    agent_id: str
    conversation_id: str
    thread_id: str
    tenant_id: str
    user_id: str
    trace_id: str
    query: str
    human_review: bool
    nl2sql_only: bool

    # ---------------- 运行时上下文 ----------------
    multi_turn_context: str
    dialect: str                 # MySQL / PostgreSQL / ...
    model: dict[str, Any]       # 网关下发的模型配置（不含日志）
    schema_top_k: int

    # ---------------- 前置理解 ----------------
    intent: str                  # analysis | chitchat | unsupported
    canonical_query: str
    evidence: str                # RAG 召回的业务知识 + 智能体知识
    schema_text: str             # 表/字段/语义模型拼装后的文本
    relation_ok: bool
    relation_retry: int
    feasible: bool
    reject_reason: str
    # 口径假设：问题里没写清的时间范围/指标字段/过滤条件，由 feasibility 按默认规则补全。
    # 存成纯文本（每行一条），planner 与 report 直接拼进 prompt，报告里也要原样回显。
    assumptions: str

    # ---------------- Plan-and-Execute ----------------
    plan: dict[str, Any]
    plan_error: str
    plan_repair_count: int
    human_decision: dict[str, Any]
    current_step: int
    total_steps: int

    # ---------------- 执行 ----------------
    step_results: Annotated[list[StepResult], operator.add]
    sql: str
    sql_error: str
    sql_retry: int
    sql_result: dict[str, Any]
    python_code: str
    python_error: str
    python_retry: int
    python_ok: bool
    python_result: dict[str, Any]
    analysis: str

    # ---------------- 输出 ----------------
    report: str
    final_answer: str

    # ---------------- 观测 ----------------
    usage: Annotated[list[dict[str, Any]], operator.add]
    node_errors: Annotated[list[dict[str, Any]], operator.add]


# 会话级（跨 turn）上下文，存 Redis，不进 checkpoint
class ConversationMemory(TypedDict, total=False):
    conversation_id: str
    turns: list[dict[str, str]]   # [{"role": "user"/"assistant", "content": ...}]
    last_plan_summary: str
    updated_at: float

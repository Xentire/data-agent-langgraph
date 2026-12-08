# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""多轮隔离：同一个 thread 上的第二轮问答，不能继承第一轮的任何结论。

真实翻车现场（2026-11-05）：同一个会话先问了一次"分析一下近一年的销售增长情况"，
那一轮 schema 没召回到，落了一句"没有召回到可用的表结构"。
用户再问一次时，日志里 `schema recalled: tables=6, ddlLength=1631`，
relation / feasibility / planner 全部通过，用户收到的却还是上一轮那句话。

根因不在图，在收尾：`_finish()` 读的是 `snapshot.values["final_answer"]`，
而 checkpoint 是整个 thread 的累积状态，上一轮的回答就冒充了本轮。
`_TURN_RESET` 与"只认本轮答案"两处修复都由这个用例兜住。

顺带覆盖：`plan` / `relation_retry` / `usage` 这类字段如果不清，
第二轮会跑第一轮的计划、重试计数从 2 起跳、token 统计跨轮累加。
"""

from __future__ import annotations

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.core.config import Settings
from app.domain.gateway import AgentContext, PythonResult, SqlResult
from app.domain.wire import RunRequest
from app.graph.build import build_graph
from app.graph.deps import GraphDeps
from app.repository.checkpoint_repository import CheckpointRepository
from app.repository.llm_repository import chunk_text
from app.service.run_service import RunSession

STALE = "没有召回到可用的表结构"

PLAN_JSON = (
    '{"thought_process":"按月汇总销售额并给出同比环比",'
    '"execution_plan":['
    '{"step":1,"tool_to_use":"SQL_GENERATE_NODE","tool_parameters":{"instruction":"按月汇总销售额"}},'
    '{"step":2,"tool_to_use":"REPORT_GENERATOR_NODE",'
    '"tool_parameters":{"summary_and_recommendations":"结论与建议"}}]}'
)

# 第一轮：schema 召回为空 -> 只会调 1 次模型（intent）
# 第二轮：完整 7 次调用 -> intent / relation / feasibility / planner / sql / semantic / report
REPLIES = [
    "analysis",
    "analysis",
    '{"relation_ok": true, "reason": ""}',
    '{"feasible": true, "reason": ""}',
    PLAN_JSON,
    "SELECT DATE_FORMAT(order_date,'%Y-%m') m, SUM(total_amount) amt FROM orders GROUP BY m",
    '{"consistent": true, "reason": ""}',
    "## 结论\n\n近一年销售额逐月上升。",
]


class FakeGateway:
    def __init__(self, schema: str) -> None:
        self.schema = schema
        self.sql_calls = 0

    async def resolve_context(self, agent_id: str, *, query: str = "") -> AgentContext:
        return AgentContext(agent_id=agent_id)

    async def recall_knowledge(self, agent_id: str, query: str) -> str:
        return ""

    async def recall_schema(self, agent_id: str, query: str, top_k: int = 10) -> str:
        return self.schema

    async def execute_sql(self, agent_id: str, sql: str, *, max_rows: int = 200, timeout_ms: int = 30_000):
        self.sql_calls += 1
        return SqlResult(columns=["m", "amt"], rows=[["2026-09", 100], ["2026-10", 120]], elapsed_ms=7)

    async def execute_python(self, agent_id: str, code: str, stdin: str = "", *, timeout_ms: int = 90_000):
        return PythonResult(stdout="{}", exit_code=0)

    async def render_prompt(self, agent_id: str, prompt_type: str, variables: dict) -> str | None:
        return None

    async def report_usage(self, payload: dict) -> None:
        return None


class FakeMemory:
    """刻意返回空历史：本用例测的是 checkpoint 状态隔离，不是跨轮记忆。"""

    def __init__(self) -> None:
        self.turns: list[tuple[str, str]] = []

    async def load(self, conversation_id: str) -> str:
        return ""

    async def append_turn(self, conversation_id: str, question: str, answer_summary: str) -> None:
        self.turns.append((question, answer_summary))


class FakeLlmRepository:
    def __init__(self, replies: list[str]) -> None:
        self.model = GenericFakeChatModel(messages=iter([AIMessage(content=r) for r in replies]))

    def build_model(self, spec, *, temperature=None):
        return self.model

    async def complete(self, model, messages, usage=None) -> str:
        return chunk_text(await model.ainvoke(list(messages)))

    async def stream(self, model, messages, usage=None):  # noqa: ANN201
        async for chunk in model.astream(list(messages)):
            text = chunk_text(chunk)
            if text:
                yield text


def _payload(frames: list[str], event: str) -> list[dict]:
    out: list[dict] = []
    for frame in frames:
        if frame.startswith(f"event: {event}\n"):
            out.append(json.loads(frame.split("data: ", 1)[1].strip()))
    return out


async def _run_turn(
    graph, deps: GraphDeps, checkpoints, gateway, settings, query: str
) -> list[str]:
    req = RunRequest(
        agentId="2",
        conversationId="c-turn",
        threadId="t-turn",
        query=query,
        humanReview=False,
    )
    session = RunSession(
        req=req,
        thread_id="t-turn",
        graph=graph,
        deps=deps,
        settings=settings,
        gateway=gateway,  # type: ignore[arg-type]
        memory=FakeMemory(),  # type: ignore[arg-type]
        checkpoints=checkpoints,
    )
    return [frame async for frame in session.frames()]


@pytest.mark.asyncio
async def test_second_turn_on_same_thread_does_not_reuse_first_turn_answer():
    settings = Settings(checkpoint_backend="memory", human_review_default=False)
    gateway = FakeGateway(schema="")  # 第一轮：召回不到表结构
    deps = GraphDeps(
        settings=settings,
        gateway=gateway,  # type: ignore[arg-type]
        llm=FakeLlmRepository(REPLIES),  # type: ignore[arg-type]
    )
    graph = build_graph(deps, InMemorySaver())
    checkpoints = CheckpointRepository(settings)
    checkpoints.attach(graph)

    # ---- 第一轮：确实应该以"没有召回到表结构"收尾 ----
    frames1 = await _run_turn(graph, deps, checkpoints, gateway, settings, "分析一下近一年的销售增长情况")
    completed1 = _payload(frames1, "run.completed")
    assert completed1, "第一轮应该正常收尾"
    assert STALE in completed1[0]["finalAnswer"]

    # ---- 第二轮：同一 thread，schema 恢复正常 ----
    gateway.schema = "orders(id, order_date, status, total_amount)"
    frames2 = await _run_turn(graph, deps, checkpoints, gateway, settings, "再分析一次近一年的销售增长")

    completed2 = _payload(frames2, "run.completed")
    assert completed2, "第二轮应该正常收尾"
    answer = completed2[0]["finalAnswer"]
    assert "结论" in answer, f"第二轮应该给出本轮的结论，实际是：{answer}"
    assert STALE not in answer, "第二轮把上一轮的回答当成了本轮答案（state 未按轮隔离）"
    assert gateway.sql_calls == 1, "第二轮应正常执行 SQL"

    # ---- state 也被清干净了：不能带着上一轮的重试计数/计划/产物继续跑 ----
    snapshot = await checkpoints.snapshot("t-turn")
    assert int(snapshot.values.get("relation_retry") or 0) == 0, "relation_retry 应归零而不是累加"
    assert snapshot.values.get("schema_text"), "第二轮应重新召回 schema"
    assert snapshot.values.get("plan"), "第二轮应使用本轮生成的新计划"

    # usage 用 Overwrite 清空：不跨轮累加
    usage = snapshot.values.get("usage") or []
    assert len(usage) == 7, f"本轮应是 7 次模型调用，实际 {len(usage)}（跨轮累加说明 Overwrite 没生效）"


# 第 1 步用了不存在的工具名 -> plan.validate() 必定报错
INVALID_PLAN_JSON = (
    '{"thought_process":"先算再说",'
    '"execution_plan":['
    '{"step":1,"tool_to_use":"MAGIC_NODE","tool_parameters":{"instruction":"随便算算"}}]}'
)


@pytest.mark.asyncio
async def test_broken_plan_repairs_instead_of_ending_with_stale_answer():
    """线上那条路径的精确复现。

    第二轮 planner 吐出的计划没通过 `plan.validate()`，`plan_validate` 只花了 1ms 就返回。
    此时 `route_after_plan_validate` 读的是 `state["final_answer"]`：
    上一轮残留的答案会让它判定"该收尾了"，直接 END —— 既不修计划，也不执行，
    最后再把上一轮那句话发出去。用户看到的就是"schema 明明召回到 6 张表却说没表结构"。
    """
    settings = Settings(checkpoint_backend="memory", human_review_default=False)
    gateway = FakeGateway(schema="")
    replies = [
        "analysis",  # 第一轮 intent（schema 为空，relation 不调模型）
        "analysis",  # 第二轮 intent
        '{"relation_ok": true, "reason": ""}',
        '{"feasible": true, "reason": ""}',
        INVALID_PLAN_JSON,  # 第一次计划：非法
        PLAN_JSON,  # 修复后的计划：合法
        "SELECT DATE_FORMAT(order_date,'%Y-%m') m, SUM(total_amount) amt FROM orders GROUP BY m",
        '{"consistent": true, "reason": ""}',
        "## 结论\n\n修好计划后正常出结论。",
    ]
    deps = GraphDeps(
        settings=settings,
        gateway=gateway,  # type: ignore[arg-type]
        llm=FakeLlmRepository(replies),  # type: ignore[arg-type]
    )
    graph = build_graph(deps, InMemorySaver())
    checkpoints = CheckpointRepository(settings)
    checkpoints.attach(graph)

    frames1 = await _run_turn(graph, deps, checkpoints, gateway, settings, "分析一下近一年的销售增长情况")
    assert STALE in _payload(frames1, "run.completed")[0]["finalAnswer"]

    gateway.schema = "orders(id, order_date, status, total_amount)"
    frames2 = await _run_turn(graph, deps, checkpoints, gateway, settings, "再分析一次近一年的销售增长")
    answer = _payload(frames2, "run.completed")[0]["finalAnswer"]

    assert STALE not in answer, "计划校验失败时被上一轮的答案骗成了 END"
    assert "结论" in answer, f"应该走完修复环并产出本轮结论，实际是：{answer}"

    snapshot = await checkpoints.snapshot("t-turn")
    assert int(snapshot.values.get("plan_repair_count") or 0) == 1, "应该有一次计划修复"
    assert gateway.sql_calls == 1, "修好计划后应正常执行 SQL"

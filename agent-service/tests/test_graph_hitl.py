# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""图编排验证：HITL 挂起 → 恢复 → 跑完并产出报告。

这是整个骨架里唯一"必须真跑一次"的测试：
`interrupt()` + checkpointer + `Command(resume=)` 的三者配合，光看代码看不出对错。

不依赖网络：模型用 `GenericFakeChatModel` 按脚本回话，网关用 FakeGateway。
"""

from __future__ import annotations

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.core.config import Settings
from app.domain.gateway import AgentContext, PythonResult, SqlResult
from app.graph.build import build_graph
from app.graph.deps import GraphDeps
from app.repository.llm_repository import chunk_text

PLAN_JSON = (
    '{"thought_process":"先查 orders 表按品类汇总营收，再出报告",'
    '"execution_plan":['
    '{"step":1,"tool_to_use":"SQL_GENERATE_NODE","tool_parameters":{"instruction":"按品类统计营收"}},'
    '{"step":2,"tool_to_use":"REPORT_GENERATOR_NODE",'
    '"tool_parameters":{"summary_and_recommendations":"结论与建议"}}]}'
)

REPLIES = [
    "analysis",
    '{"relation_ok": true, "reason": ""}',
    '{"feasible": true, "reason": ""}',
    PLAN_JSON,
    "SELECT category, SUM(revenue) AS revenue FROM orders GROUP BY category LIMIT 10",
    '{"consistent": true, "reason": ""}',
    "## 结论\n\n华东区营收集中在 A 品类。",
]


class FakeGateway:
    """只实现节点真正会调的方法；不在接口列表里的方法忘了实现会立刻 AttributeError。"""

    def __init__(self) -> None:
        self.sql_calls = 0
        self.usage_reports = 0

    async def resolve_context(self, agent_id: str, *, query: str = "") -> AgentContext:
        return AgentContext(agent_id=agent_id)

    async def recall_knowledge(self, agent_id: str, query: str) -> str:
        return "口径：营收 = SUM(revenue)"

    async def recall_schema(self, agent_id: str, query: str, top_k: int = 10) -> str:
        return "orders(id, dt, category, revenue, cost)"

    async def execute_sql(self, agent_id: str, sql: str, *, max_rows: int = 200, timeout_ms: int = 30_000):
        self.sql_calls += 1
        return SqlResult(columns=["category", "revenue"], rows=[["A", 100], ["B", 60]], elapsed_ms=7)

    async def execute_python(self, agent_id: str, code: str, stdin: str = "", *, timeout_ms: int = 90_000):
        return PythonResult(stdout='{"delta": 0.1}', exit_code=0)

    async def render_prompt(self, agent_id: str, prompt_type: str, variables: dict) -> str | None:
        return None  # 走本地模板

    async def report_usage(self, payload: dict) -> None:
        self.usage_reports += 1


class FakeLlmRepository:
    """把若干次模型的回答串成一条脚本，按顺序消费。

    注意用 `iter()` 而不是列表索引：脚本一旦对不上（多了或少了调用），
    这里会立刻 StopIteration，比"第 5 次调用返回第 3 条回答"这种静默错位好排查得多。
    """

    def __init__(self, replies: list[str]) -> None:
        self.model = GenericFakeChatModel(messages=iter([AIMessage(content=r) for r in replies]))

    def build_model(self, spec, *, temperature=None):
        return self.model

    async def complete(self, model, messages, usage=None) -> str:
        return chunk_text(await model.ainvoke(list(messages)))

    async def stream(self, model, messages, usage=None):  # noqa: ANN201 - 异步生成器不好标注
        async for chunk in model.astream(list(messages)):
            text = chunk_text(chunk)
            if text:
                yield text


def _deps(gateway: FakeGateway, replies: list[str]) -> GraphDeps:
    settings = Settings(checkpoint_backend="memory", human_review_default=False)
    return GraphDeps(
        settings=settings,
        gateway=gateway,  # type: ignore[arg-type]
        llm=FakeLlmRepository(replies),  # type: ignore[arg-type]
    )


def _initial_state(**overrides) -> dict:
    state = {
        "agent_id": "12",
        "conversation_id": "c-1",
        "thread_id": "t-1",
        "tenant_id": "tenant-01",
        "user_id": "u-1",
        "query": "对比各品类营收",
        "human_review": True,
        "nl2sql_only": False,
        "multi_turn_context": "",
        "dialect": "MySQL",
        "model": {"baseUrl": "http://fake", "apiKey": "k", "model": "m"},
        "schema_top_k": 10,
        "current_step": 0,
        "plan_repair_count": 0,
        "sql_retry": 0,
        "python_retry": 0,
        "relation_retry": 0,
        "step_results": [],
        "usage": [],
        "node_errors": [],
    }
    state.update(overrides)
    return state


@pytest.mark.asyncio
async def test_pauses_at_human_review_then_resumes_to_report():
    gateway = FakeGateway()
    graph = build_graph(_deps(gateway, REPLIES), InMemorySaver())
    config = {"configurable": {"thread_id": "t-1"}, "recursion_limit": 60}

    # ---- 第一次：跑到计划出来，挂在 human_review ----
    async for _mode, _chunk in graph.astream(_initial_state(), config, stream_mode=["custom", "updates"]):
        pass

    snapshot = await graph.aget_state(config)
    assert snapshot.next, "图应该在 human_review 处挂起"
    plan = snapshot.values.get("plan") or {}
    assert len(plan.get("execution_plan", [])) == 2
    assert gateway.sql_calls == 0, "人工确认之前不允许执行 SQL"

    # ---- 第二次：人工同意后恢复 ----
    async for _mode, _chunk in graph.astream(
        Command(resume={"approved": True, "content": ""}), config, stream_mode=["custom", "updates"]
    ):
        pass

    final = await graph.aget_state(config)
    assert not final.next, "恢复后应该跑完"
    assert "结论" in (final.values.get("final_answer") or "")
    assert gateway.sql_calls == 1
    assert final.values.get("report")


@pytest.mark.asyncio
async def test_rejected_plan_loops_back_to_planner():
    gateway = FakeGateway()
    # 第二版计划：拒绝后 planner 会再调一次模型
    replies = [
        "analysis",
        '{"relation_ok": true, "reason": ""}',
        '{"feasible": true, "reason": ""}',
        PLAN_JSON,
        PLAN_JSON,
        "SELECT category, SUM(revenue) FROM orders GROUP BY category LIMIT 10",
        '{"consistent": true, "reason": ""}',
        "## 结论\n\n已按新计划执行。",
    ]
    graph = build_graph(_deps(gateway, replies), InMemorySaver())
    config = {"configurable": {"thread_id": "t-2"}, "recursion_limit": 60}

    async for _mode, _chunk in graph.astream(
        _initial_state(thread_id="t-2"), config, stream_mode=["custom", "updates"]
    ):
        pass
    assert (await graph.aget_state(config)).next

    async for _mode, _chunk in graph.astream(
        Command(resume={"approved": False, "content": "第二步不需要，改成按季度拆分", "rejectedPlan": True}),
        config,
        stream_mode=["custom", "updates"],
    ):
        pass

    snapshot = await graph.aget_state(config)
    # 重规划后再次停在人工确认，且修复计数 +1
    assert snapshot.next
    assert int(snapshot.values.get("plan_repair_count") or 0) == 1
    assert gateway.sql_calls == 0


@pytest.mark.asyncio
async def test_chitchat_ends_without_touching_schema():
    gateway = FakeGateway()
    graph = build_graph(_deps(gateway, ["chitchat", "你好，我可以帮你查数据。"]), InMemorySaver())
    config = {"configurable": {"thread_id": "t-3"}, "recursion_limit": 60}

    async for _mode, _chunk in graph.astream(
        _initial_state(thread_id="t-3", query="你好", human_review=False), config, stream_mode=["custom", "updates"]
    ):
        pass

    snapshot = await graph.aget_state(config)
    assert not snapshot.next
    assert snapshot.values.get("intent") == "chitchat"
    assert gateway.sql_calls == 0

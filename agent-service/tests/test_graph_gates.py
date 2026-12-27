# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""三个"闸门"的行为：布尔解析、表关系重试、会话记忆读取。

这三处都有同一个失败模式——**错得很安静**：图不会报错，只是在某一节点后面就结束，
前端只拿到一句兜底文案，日志里也看不出原因。所以单独锁死。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.core.config import Settings
from app.graph.nodes.feasibility_node import build_feasibility_node
from app.graph.nodes.table_relation_node import build_table_relation_node
from app.graph.parse import as_bool
from app.repository.memory_repository import ConversationMemoryRepository


# --------------------------------------------------------------------------- #
# as_bool：模型爱输出带解释的"布尔"
# --------------------------------------------------------------------------- #
def test_as_bool_accepts_plain_and_chinese_values():
    assert as_bool(True) is True
    assert as_bool("true") is True
    assert as_bool("TRUE") is True
    assert as_bool("是") is True
    assert as_bool("可行") is True
    assert as_bool("false") is False
    assert as_bool("不可执行") is False  # 不能被"可"误判成 True


def test_as_bool_falls_back_to_default_for_unknown_text():
    # 认不出的写法回落 default；闸门上默认放行，让下游节点给出具体错误
    assert as_bool("看情况", default=True) is True
    assert as_bool(None, default=True) is True
    assert as_bool("看情况", default=False) is False


# --------------------------------------------------------------------------- #
# table_relation：schema 为空时必须自增 retry，否则死循环到 recursion_limit
# --------------------------------------------------------------------------- #
async def test_relation_node_increments_retry_when_schema_missing():
    deps = SimpleNamespace(settings=Settings(max_relation_retry=2))
    node = build_table_relation_node(deps)

    first = await node({"schema_text": "", "relation_retry": 0})  # type: ignore[arg-type]
    assert first["relation_ok"] is False
    assert first["relation_retry"] == 1
    # 还没到上限：不写 final_answer，交给条件边回 schema_recall 再扩召回
    assert "final_answer" not in first

    last = await node({"schema_text": "", "relation_retry": 2})  # type: ignore[arg-type]
    assert last["relation_retry"] == 3
    # 到上限：必须给人话，而不是让前端显示"没有生成有效结论"
    assert "没有召回到可用的表结构" in last["final_answer"]


# --------------------------------------------------------------------------- #
# 会话记忆：写入是 dict，读取必须按 dict 解
# --------------------------------------------------------------------------- #
class _FakeRedis:
    def __init__(self, raw: str | None) -> None:
        self._raw = raw

    async def get(self, _key: str) -> str | None:
        return self._raw


async def test_memory_load_reads_the_shape_it_writes():
    payload = json.dumps(
        {"turns": [{"role": "user", "content": "上个月 GMV 是多少"}], "updated_at": 1.0},
        ensure_ascii=False,
    )
    repo = ConversationMemoryRepository(Settings())
    repo._redis = _FakeRedis(payload)  # type: ignore[assignment]

    loaded = await repo.load("c1")
    assert "上个月 GMV 是多少" in loaded


async def test_memory_load_tolerates_broken_payload():
    repo = ConversationMemoryRepository(Settings())
    repo._redis = _FakeRedis("not-json")  # type: ignore[assignment]
    assert await repo.load("c1") == ""


# --------------------------------------------------------------------------- #
# feasibility：口径不明 ≠ 不可执行
#
# 真实事故：用户问"分析一下近一年的销售增长情况"，模型因为"没说时间范围/指标口径"判不可执行，
# 直接 END，用户只拿到一句"请补充口径"。判定必须区分"表里没数据"和"用户没写清"。
# --------------------------------------------------------------------------- #
class _FakeDeps:
    def __init__(self, answer: str) -> None:
        self._answer = answer

    async def complete(self, _state, _messages, _usage, *, temperature=None):  # noqa: ARG002
        return self._answer

    def usage_entry(self, node, usage):  # noqa: ARG002
        return {"node": str(node)}


async def _run_feasibility(answer: str, state: dict | None = None) -> dict:
    node = build_feasibility_node(_FakeDeps(answer))  # type: ignore[arg-type]
    payload = {"canonical_query": "近一年的销售增长情况", "schema_text": "orders(...)"}
    payload.update(state or {})
    return await node(payload)  # type: ignore[arg-type]


def test_assumptions_accepts_array_and_string():
    from app.graph.nodes.feasibility_node import _as_assumptions

    assert _as_assumptions(["按月聚合", "剔除已取消订单"]) == "- 按月聚合\n- 剔除已取消订单"
    # 中英分号都要能切；"、" 是口径内部的并列，不能切
    assert _as_assumptions("按月聚合；剔除已取消、已退款订单") == "- 按月聚合\n- 剔除已取消、已退款订单"
    assert _as_assumptions(None) == ""
    assert _as_assumptions([]) == ""
    # 上限：这段文本会进 planner/report 的 prompt，不能无限长
    many = [f"假设{i}" for i in range(20)]
    assert len(_as_assumptions(many).splitlines()) == 8


async def test_ambiguous_question_proceeds_with_assumptions():
    """口径没写清时继续跑，并把补全的口径存进 state。"""
    out = await _run_feasibility(
        '{"feasible": true, "assumptions": ["时间范围：最新数据日期倒推 12 个月", "按月聚合"], '
        '"reason": "orders 表含金额与时间字段"}'
    )
    assert out["feasible"] is True
    assert "final_answer" not in out
    assert "倒推 12 个月" in out["assumptions"]


async def test_missing_field_still_blocks_with_human_readable_reason():
    out = await _run_feasibility(
        '{"feasible": false, "reason": "没有任何退货/退款字段"}'
    )
    assert out["feasible"] is False
    assert "没有任何退货/退款字段" in out["final_answer"]
    assert out["assumptions"] == ""


def test_render_question_appends_assumptions_only_when_present():
    from app.graph.prompts import ASSUMPTION_HEADER, render_question

    assert render_question("问题", "") == "问题"
    assert render_question("问题", "   ") == "问题"
    merged = render_question("问题", "- 按月")
    assert merged.startswith("问题")
    assert ASSUMPTION_HEADER in merged and "- 按月" in merged


def test_feasibility_prompt_forbids_rejecting_on_vague_scope():
    """提示词本身也要锁住：这条规则被删掉，判定就会退回"问一句答一句"。"""
    from app.graph.prompts import local

    prompt = local("feasibility", query="q", schema="s", evidence="")
    assert "不算不可执行" in prompt
    assert "assumptions" in prompt


# --------------------------------------------------------------------------- #
# 报告侧结果裁剪：小结果集必须整段给模型
#
# 真实事故：月度明细 22 行，报告 prompt 只喂了前 10 行，模型于是写"只返回 10 行"、
# "无法确定区间"，把系统自己的裁剪当成了数据缺失。
# --------------------------------------------------------------------------- #
def test_render_results_gives_all_rows_when_set_is_small():
    from app.graph.nodes.report_node import render_results

    rows = [[f"2025-{i:02d}", i * 100] for i in range(1, 23)]
    step = {
        "step": 1,
        "node": "sql_execute",
        "ok": True,
        "columns": ["month", "amount"],
        "rows": rows,
        "row_count": 22,
    }
    text = render_results({"step_results": [step]})  # type: ignore[arg-type]
    assert "完整数据（全部 22 行）" in text
    assert "2025-22" in text  # 最后一行确实进了 prompt


def test_render_results_samples_large_sets_and_says_so():
    from app.graph.nodes.report_node import render_results

    rows = [[i] for i in range(200)]
    step = {
        "step": 1,
        "node": "sql_execute",
        "ok": True,
        "columns": ["x"],
        "rows": rows,
        "row_count": 200,
    }
    text = render_results({"step_results": [step]})  # type: ignore[arg-type]
    assert "数据样例" in text
    assert "共 200 行" in text
    assert "不足以判断总量" in text

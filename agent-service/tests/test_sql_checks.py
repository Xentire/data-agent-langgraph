# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""SQL 机械校验：把"一定算不出同比"的写法挡在执行之前。

2026-11-06 的真实报告：电商智能体被问"近12个月各渠道 GMV/转化率及同比环比"，
生成的 SQL 先把窗口截成 12 个月、再写 `LAG(gmv, 12)` —— 基期永远在窗口外，
同比整列 NULL。执行成功、模型语义校验还答了 consistent=true，
最后报告里写的是"同比因基期缺失不可用"，把**写法错误**说成了**数据缺失**。

这里锁三件事：
1. 规则命中要准：窗口 < 24 个月 + 跨 12 期比较才算错，别把正确写法（回溯 24 个月）误杀。
2. 规则不猜：没有 `INTERVAL`、偏移是变量时一律放行，交给模型语义校验。
3. 机械命中不再问模型；重试用尽则放行执行，避免整轮变成"没有生成有效结论"。
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.domain.sql_checks import (
    RULE_BASE_TRUNCATED,
    RULE_BASE_ZEROED,
    check_sql,
)
from app.graph.deps import GraphDeps
from app.graph.nodes.semantic_check_node import build_semantic_check_node

# 真实形态：窗口 12 个月 + LAG(12)
BAD_YOY_SQL = """
SELECT m, channel, gmv,
       LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m) AS prev_year
FROM (SELECT DATE_FORMAT(order_date, '%Y-%m') AS m, channel, SUM(total_amount) AS gmv
      FROM orders
      WHERE status = 'completed'
        AND order_date >= DATE_SUB('2026-10-31', INTERVAL 12 MONTH)
      GROUP BY 1, 2) t
"""

# 正确形态：基期回溯 24 个月，展示层再筛 12 个月
GOOD_YOY_SQL = """
SELECT m, channel, gmv,
       LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m) AS prev_year
FROM (SELECT DATE_FORMAT(order_date, '%Y-%m') AS m, channel, SUM(total_amount) AS gmv
      FROM orders
      WHERE status = 'completed'
        AND order_date >= DATE_SUB('2026-10-31', INTERVAL 24 MONTH)
      GROUP BY 1, 2) t
"""


class CountingLlm:
    """只用来数调用次数：机械命中时它应该一次都不被调用。"""

    def __init__(self, reply: str = '{"consistent": true, "reason": ""}') -> None:
        self.calls = 0
        self._reply = reply

    def build_model(self, spec, *, temperature=None):
        return object()

    async def stream(self, model, messages, usage=None):  # pragma: no cover
        if False:
            yield ""

    async def complete(self, model, messages, usage=None):
        self.calls += 1
        if usage is not None:
            usage.calls += 1
        return self._reply


class NoPromptGateway:
    async def render_prompt(self, agent_id, prompt_type, variables):
        return None


def _deps(llm) -> GraphDeps:
    return GraphDeps(
        settings=Settings(checkpoint_backend="memory"),
        gateway=NoPromptGateway(),  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )


def _state(sql: str, retry: int = 0) -> dict:
    return {
        "agent_id": "1",
        "thread_id": "t-sql-check",
        "query": "近12个月各渠道GMV及同比",
        "canonical_query": "近12个月各渠道GMV及同比",
        "sql": sql,
        "sql_retry": retry,
    }


# --------------------------------------------------------------------------- #
# 规则层
# --------------------------------------------------------------------------- #


def test_truncated_window_with_lag12_is_flagged():
    issues = check_sql(BAD_YOY_SQL)

    assert [issue.rule for issue in issues] == [RULE_BASE_TRUNCATED]
    assert "24" in issues[0].message, "要直接告诉模型该把窗口扩到多少"
    assert "NULL" in issues[0].message, "要把后果说清楚，否则模型只会加个 COALESCE"


def test_24_month_window_passes():
    assert check_sql(GOOD_YOY_SQL) == ()


def test_unknown_window_is_not_guessed():
    # 没有 INTERVAL 就无法静态判断窗口大小 —— 不能靠"我觉得"去否掉一条 SQL
    assert check_sql("SELECT m, LAG(gmv, 12) OVER (ORDER BY m) FROM wide_table") == ()


def test_lag_one_is_plain_mom_not_yoy():
    sql = BAD_YOY_SQL.replace("LAG(gmv, 12)", "LAG(gmv, 1)")
    assert check_sql(sql) == ()


def test_nested_aggregate_offset_is_parsed():
    sql = BAD_YOY_SQL.replace("LAG(gmv, 12)", "LAG(SUM(total_amount), 12)")
    assert [issue.rule for issue in check_sql(sql)] == [RULE_BASE_TRUNCATED]


def test_coalesce_zero_is_flagged_even_with_wide_window():
    sql = GOOD_YOY_SQL.replace(
        "LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m)",
        "COALESCE(LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m), 0)",
    )
    assert [issue.rule for issue in check_sql(sql)] == [RULE_BASE_ZEROED]


def test_coalesce_zero_without_lag_is_fine():
    # COALESCE 本身不是错，只有"把基期补成 0"才是错
    assert check_sql("SELECT COALESCE(refund_amount, 0) FROM orders") == ()
    assert check_sql("SELECT gmv / NULLIF(base_gmv, 0) FROM t") == ()


def test_same_rule_is_reported_once():
    sql = BAD_YOY_SQL.replace(
        "LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m) AS prev_year",
        "LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m) AS p1, "
        "LAG(gmv, 12) OVER (PARTITION BY channel ORDER BY m) AS p2",
    )
    assert len(check_sql(sql)) == 1


def test_empty_sql_is_ignored():
    assert check_sql("") == ()
    assert check_sql("   ") == ()


# --------------------------------------------------------------------------- #
# 节点层
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_mechanical_hit_skips_model_and_requests_regeneration():
    llm = CountingLlm()
    out = await build_semantic_check_node(_deps(llm))(_state(BAD_YOY_SQL))

    assert llm.calls == 0, "机械规则已经确定它算不出同比，不必再问模型"
    assert out["sql_retry"] == 1, "要累加 sql_retry，否则 route_after_semantic 不会回 sql_generate"
    assert "机械校验" in out["sql_error"]
    assert "24" in out["sql_error"]


@pytest.mark.asyncio
async def test_last_attempt_passes_through_instead_of_ending_the_run():
    # 重试用尽还拦，会把整轮推成 END（用户只看到"没有生成有效结论"），
    # 而这条 SQL 往往只有同比一列是错的 —— 让报告如实说明比整轮失败更有用。
    llm = CountingLlm()
    out = await build_semantic_check_node(_deps(llm))(_state(BAD_YOY_SQL, retry=3))

    assert llm.calls == 1, "最后一次要放行给语义校验"
    assert not out.get("sql_error"), "放行时不能留下错误，否则路由还会再回 sql_generate"


@pytest.mark.asyncio
async def test_clean_sql_still_goes_through_model_check():
    llm = CountingLlm()
    out = await build_semantic_check_node(_deps(llm))(_state(GOOD_YOY_SQL))

    assert llm.calls == 1
    assert not out.get("sql_error")
    assert out["usage"], "正常路径仍要记 usage"


# --------------------------------------------------------------------------- #
# 重试预算：每步一份，否则从第 2 步开始校验等于不存在
# --------------------------------------------------------------------------- #

MULTI_STEP_PLAN = {
    "thought_process": "",
    "execution_plan": [
        {"step": 1, "tool_to_use": "SQL_GENERATE_NODE", "tool_parameters": {"instruction": "渠道 GMV"}},
        {"step": 2, "tool_to_use": "SQL_GENERATE_NODE", "tool_parameters": {"instruction": "渠道转化率"}},
        {
            "step": 3,
            "tool_to_use": "REPORT_GENERATOR_NODE",
            "tool_parameters": {"summary_and_recommendations": "结论"},
        },
    ],
}


@pytest.mark.asyncio
async def test_executor_gives_each_step_a_fresh_retry_budget():
    from app.graph.nodes.executor_node import build_executor_node

    state = {
        "agent_id": "1",
        "thread_id": "t-exec",
        "plan": MULTI_STEP_PLAN,
        "current_step": 1,
        "sql": "SELECT 1",
        "sql_error": "上一步重试用尽留下的错误",
        "sql_retry": 3,
        "python_retry": 5,
        "python_ok": True,
    }

    out = await build_executor_node(_deps(CountingLlm()))(state)

    assert out["current_step"] == 2
    assert out["sql_retry"] == 0, "不重置的话第 2 步一进来就'没额度'，机械校验直接失效"
    assert out["sql_error"] == "", "残留的错误会被当成上一步的失败原因塞进提示词"
    assert out["python_retry"] == 0
    assert out["python_ok"] is False
    assert "sql" not in out, "上一步的 SQL 要留着做 previous_sql，用于复用口径"

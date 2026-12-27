# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""计划校验：纯规则，不调模型。这是最该有单测的地方——它决定"什么能被执行"。"""

from __future__ import annotations

import json

from app.domain.names import ToolName
from app.domain.plan import Plan, nl2sql_plan, parse_plan


def _step(step: int, tool: str, instruction: str = "统计销售额", **kwargs) -> dict:
    params = {"instruction": instruction}
    params.update(kwargs)
    return {"step": step, "tool_to_use": tool, "tool_parameters": params}


def test_valid_plan_passes():
    plan = Plan(
        thought_process="检查了 orders 与 product 表",
        execution_plan=[
            _step(1, ToolName.SQL_GENERATE),
            _step(2, ToolName.PYTHON_GENERATE, "按品类算毛利率"),
            {
                "step": 3,
                "tool_to_use": ToolName.REPORT_GENERATOR,
                "tool_parameters": {"instruction": "", "summary_and_recommendations": "结论+建议"},
            },
        ],
    )
    assert plan.validate() == []
    assert plan.total_steps == 3


def test_empty_plan_rejected():
    assert Plan(execution_plan=[]).validate() == ["execution_plan 不能为空"]


def test_step_numbers_must_be_consecutive():
    plan = Plan(
        execution_plan=[
            _step(1, ToolName.SQL_GENERATE),
            _step(3, ToolName.SQL_GENERATE),
        ]
    )
    errors = plan.validate()
    assert any("连续递增" in e for e in errors)


def test_unknown_tool_rejected():
    plan = Plan(execution_plan=[_step(1, "DROP_TABLE_NODE")])
    assert any("未支持的工具" in e for e in plan.validate())


def test_report_must_be_last():
    plan = Plan(
        execution_plan=[
            {
                "step": 1,
                "tool_to_use": ToolName.REPORT_GENERATOR,
                "tool_parameters": {"summary_and_recommendations": "结论"},
            },
            _step(2, ToolName.SQL_GENERATE),
        ]
    )
    assert any("必须是最后一步" in e for e in plan.validate())


def test_report_cannot_repeat():
    plan = Plan(
        execution_plan=[
            {
                "step": 1,
                "tool_to_use": ToolName.REPORT_GENERATOR,
                "tool_parameters": {"summary_and_recommendations": "a"},
            },
            {
                "step": 2,
                "tool_to_use": ToolName.REPORT_GENERATOR,
                "tool_parameters": {"summary_and_recommendations": "b"},
            },
        ]
    )
    assert any("只能出现一次" in e for e in plan.validate())


def test_sql_step_requires_instruction():
    plan = Plan(execution_plan=[_step(1, ToolName.SQL_GENERATE, "")])
    assert any("instruction 为空" in e for e in plan.validate())


def test_parse_plan_tolerates_fence_and_noise():
    raw = '这是计划：\n```json\n{"thought_process":"ok","execution_plan":[{"step":1,'
    raw += '"tool_to_use":"SQL_GENERATE_NODE","tool_parameters":{"instruction":"查销售额"}}]}\n```'
    plan, error = parse_plan(raw)
    assert error is None
    assert plan is not None
    assert plan.execution_plan[0].tool_parameters.instruction == "查销售额"


def test_parse_plan_rejects_garbage():
    plan, error = parse_plan("我不确定该怎么查")
    assert plan is None
    assert error is not None


def test_nl2sql_plan_is_single_sql_step():
    plan = nl2sql_plan("查一下昨天的订单量")
    assert plan.total_steps == 1
    assert plan.execution_plan[0].tool_to_use == ToolName.SQL_GENERATE
    assert json.loads(plan.model_dump_json())["execution_plan"][0]["step"] == 1

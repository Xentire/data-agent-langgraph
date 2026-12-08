# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Plan-and-Execute 的计划模型。

字段名与 Java `dto/planner/Plan.java`、`ExecutionStep.java` 的 `@JsonProperty` 完全一致，
这样 Planner 的 prompt 与输出格式可以整段复用，不需要重新调教模型。
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.domain.names import TOOL_TO_NODE, ToolName


class ToolParameters(BaseModel):
    # SQL_GENERATE_NODE -> 详细 SQL 需求；PYTHON_GENERATE_NODE -> 详细编程需求
    instruction: str = ""
    # 仅 REPORT_GENERATOR_NODE 使用
    summary_and_recommendations: str | None = None
    # 运行态字段：Planner 不填，sql_generate 执行后回填，供下游 & 报告引用
    sql_query: str | None = None


class ExecutionStep(BaseModel):
    step: int
    tool_to_use: str
    tool_parameters: ToolParameters = Field(default_factory=ToolParameters)


class Plan(BaseModel):
    thought_process: str = ""
    execution_plan: list[ExecutionStep] = Field(default_factory=list)

    # ---------------- 校验 ---------------- #

    def validate(self) -> list[str]:
        """返回错误列表，空表示通过。

        这里的规则故意保守：计划能不能跑，在进 executor 之前就必须判死，
        否则 executor 会在运行期抛错，前端只能看到一个莫名失败。
        """
        errors: list[str] = []
        if not self.execution_plan:
            errors.append("execution_plan 不能为空")
            return errors
        if len(self.execution_plan) > 8:
            errors.append(f"execution_plan 过长（{len(self.execution_plan)} 步，上限 8 步）")

        seen_steps: set[int] = set()
        for idx, step in enumerate(self.execution_plan, start=1):
            if step.step in seen_steps:
                errors.append(f"步骤号重复：{step.step}")
            seen_steps.add(step.step)
            if step.step != idx:
                errors.append(f"步骤号必须从 1 连续递增，第 {idx} 个步骤号是 {step.step}")

            tool = step.tool_to_use
            if tool not in TOOL_TO_NODE:
                errors.append(f"第 {idx} 步使用了未支持的工具：{tool}")
                continue
            params = step.tool_parameters
            if tool == ToolName.SQL_GENERATE and not params.instruction.strip():
                errors.append(f"第 {idx} 步是 SQL 生成，但 instruction 为空")
            if tool == ToolName.PYTHON_GENERATE and not params.instruction.strip():
                errors.append(f"第 {idx} 步是 Python 分析，但 instruction 为空")
            if tool == ToolName.REPORT_GENERATOR and not (
                params.summary_and_recommendations or params.instruction
            ):
                errors.append(f"第 {idx} 步是报告生成，但缺少 summary_and_recommendations")

        # 报告必须是最后一步，且只能有一个
        report_steps = [s for s in self.execution_plan if s.tool_to_use == ToolName.REPORT_GENERATOR]
        if len(report_steps) > 1:
            errors.append("REPORT_GENERATOR_NODE 只能出现一次")
        if report_steps and self.execution_plan[-1].tool_to_use != ToolName.REPORT_GENERATOR:
            errors.append("REPORT_GENERATOR_NODE 必须是最后一步")
        return errors

    def next_node(self, current_step: int) -> str | None:
        """当前步骤（1-based）对应的图节点；越界返回 None，表示计划已跑完。"""
        step = self.step_at(current_step)
        if step is None:
            return None
        return TOOL_TO_NODE.get(step.tool_to_use)

    def step_at(self, current_step: int) -> ExecutionStep | None:
        if 1 <= current_step <= len(self.execution_plan):
            return self.execution_plan[current_step - 1]
        return None

    def _has_report(self) -> bool:
        return any(s.tool_to_use == ToolName.REPORT_GENERATOR for s in self.execution_plan)

    @property
    def total_steps(self) -> int:
        return len(self.execution_plan)

    @property
    def summary(self) -> str:
        """给多轮上下文用的极简摘要（不塞全量 JSON，控制 token）。"""
        lines = [f"- {s.step}. {s.tool_to_use}: {s.tool_parameters.instruction[:80]}" for s in self.execution_plan]
        return "\n".join(lines)


def nl2sql_plan(instruction: str) -> Plan:
    """NL2SQL-only 模式：单步 SQL，与 Java `Plan.nl2SqlPlan` 等价。"""
    return Plan(
        thought_process="根据问题生成SQL",
        execution_plan=[
            ExecutionStep(
                step=1,
                tool_to_use=ToolName.SQL_GENERATE,
                tool_parameters=ToolParameters(instruction=instruction),
            )
        ],
    )


def parse_plan(raw: str) -> tuple[Plan | None, str | None]:
    """容错解析：模型偶尔会包 ```json 或前置解释文字。"""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None, "模型输出中没有找到 JSON 对象"
    try:
        data: dict[str, Any] = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        return None, f"计划 JSON 解析失败：{exc.msg} (pos={exc.pos})"
    try:
        return Plan.model_validate(data), None
    except Exception as exc:  # noqa: BLE001 - pydantic 校验错误统一转成可读文本
        return None, f"计划结构不合法：{exc}"


PlanLike = Plan | dict[str, Any]


def as_plan(value: PlanLike | None) -> Plan | None:
    if value is None:
        return None
    if isinstance(value, Plan):
        return value
    try:
        return Plan.model_validate(value)
    except Exception:  # noqa: BLE001
        return None


__all__ = [
    "ExecutionStep",
    "Plan",
    "ToolParameters",
    "as_plan",
    "nl2sql_plan",
    "parse_plan",
]

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""无沙箱降级：关掉 python 步骤后，executor 必须越过 PYTHON_GENERATE。

背景：Windows 上 Docker Desktop 缺「虚拟机平台」组件时，Python 沙箱连 Docker 会空等约 3 分钟
才失败，很容易把 600s 整轮预算烧光。这个开关让纯 SQL 链路不依赖 Docker 也能出报告。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.domain.names import END, NodeName, ToolName
from app.domain.plan import Plan
from app.graph.edges.planning_edges import route_from_executor
from app.graph.nodes.executor_node import build_executor_node


def _deps(enabled: bool):
    return SimpleNamespace(settings=SimpleNamespace(python_sandbox_enabled=enabled))


def _plan(*tools: str) -> Plan:
    return Plan(execution_plan=[
        {"step": i, "tool_to_use": tool, "tool_parameters": {"instruction": ""}}
        for i, tool in enumerate(tools, start=1)
    ])


def _advance(enabled: bool, plan: Plan | None, current_step: int) -> dict:
    state = {"plan": plan, "current_step": current_step}
    return asyncio.run(build_executor_node(_deps(enabled))(state))


def test_sandbox_enabled_keeps_python_step():
    """默认行为不变：正常走进 Python 步骤。"""
    plan = _plan(ToolName.SQL_GENERATE, ToolName.PYTHON_GENERATE, ToolName.REPORT_GENERATOR)
    out = _advance(True, plan, 1)

    assert out["current_step"] == 2
    assert route_from_executor({**out, "plan": plan}) == NodeName.PYTHON_GENERATE


def test_sandbox_disabled_skips_python_and_lands_on_report():
    """关掉后跳过 Python，直接落到报告。"""
    plan = _plan(ToolName.SQL_GENERATE, ToolName.PYTHON_GENERATE, ToolName.REPORT_GENERATOR)
    out = _advance(False, plan, 1)

    assert out["current_step"] == 3
    assert route_from_executor({**out, "plan": plan}) == NodeName.REPORT


def test_sandbox_disabled_skips_consecutive_python_steps():
    plan = _plan(
        ToolName.SQL_GENERATE,
        ToolName.PYTHON_GENERATE,
        ToolName.PYTHON_GENERATE,
        ToolName.REPORT_GENERATOR,
    )
    out = _advance(False, plan, 1)

    assert out["current_step"] == 4
    assert route_from_executor({**out, "plan": plan}) == NodeName.REPORT


def test_sandbox_disabled_with_trailing_python_ends_the_plan():
    """Python 是最后一步时，跳过后计划指针越界 -> END，不会卡在死循环。"""
    plan = _plan(ToolName.SQL_GENERATE, ToolName.PYTHON_GENERATE)
    out = _advance(False, plan, 1)

    assert out["current_step"] == 3
    assert route_from_executor({**out, "plan": plan}) == END


def test_no_plan_is_still_safe():
    assert _advance(False, None, 0) == {"current_step": 1}

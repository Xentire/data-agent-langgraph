# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""planner 的输出失败要能自我解释。

2026-11-05 的翻车：管理端把对话模型换成 `qwen3.7-flash`（思考型），`max_tokens` 还是 2000。
思考过程实测要 2000~3100 tokens，额度用尽后正文长度是 **0**，`finish_reason=length`。
当时 `parse_plan("")` 只回一句"模型输出中没有找到 JSON 对象"，
再叠加 `plan` 被重置成 `{}`，最终用户看到的是"execution_plan 不能为空"——
一句话把人引去查表结构和提示词，而真正该改的是 max_tokens。

这里锁住两件事：
1. 正文为空 -> 明确说"额度可能被思考过程占满"，并给出 completion_tokens。
2. 半截 JSON -> 在解析错误后补一句"可能被 max_tokens 截断"。
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.graph.deps import GraphDeps
from app.graph.nodes.planner_node import build_planner_node

PLAN_PREFIX = '{"thought_process":"检查了 orders 表","execution_plan":[{"step":1,'


class _BaseLlm:
    """deps.stream 会先 build_model 再调 stream，两个都得有。"""

    def build_model(self, spec, *, temperature=None):
        return object()

    async def complete(self, model, messages, usage=None):  # pragma: no cover
        return ""


class SilentLlm(_BaseLlm):
    """一个字都不吐：模拟思考把 max_tokens 吃光。"""

    async def stream(self, model, messages, usage=None):
        usage.calls += 1
        usage.completion_tokens = 2000
        if False:  # pragma: no cover - 只是为了让这个函数成为异步生成器
            yield ""


class TruncatedLlm(_BaseLlm):
    """吐半截 JSON 就断：模拟正文被 max_tokens 截断。"""

    def __init__(self, text: str) -> None:
        self._text = text

    async def stream(self, model, messages, usage=None):
        usage.calls += 1
        yield self._text


class NoPromptGateway:
    async def render_prompt(self, agent_id, prompt_type, variables):
        return None  # 走本地模板


def _deps(llm) -> GraphDeps:
    return GraphDeps(
        settings=Settings(checkpoint_backend="memory"),
        gateway=NoPromptGateway(),  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )


def _state() -> dict:
    return {
        "agent_id": "2",
        "thread_id": "t-plan",
        "query": "分析一下近一年的销售增长情况",
        "canonical_query": "分析一下近一年的销售增长情况",
        "schema_text": "orders(id, order_date, status, total_amount)",
        "evidence": "",
        "assumptions": "",
    }


@pytest.mark.asyncio
async def test_empty_model_output_blames_max_tokens_not_the_template():
    out = await build_planner_node(_deps(SilentLlm()))(_state())

    assert "plan" not in out, "解析失败时不能写 plan，否则会覆盖成空计划"
    error = out["plan_error"]
    assert "max_tokens" in error, f"必须指向真正的配置项，实际：{error}"
    assert "2000" in error, "要把本次 completion_tokens 带上，方便判断是不是刚好撞上限"
    assert "思考" in error


@pytest.mark.asyncio
async def test_truncated_json_is_reported_as_truncation():
    out = await build_planner_node(_deps(TruncatedLlm(PLAN_PREFIX)))(_state())

    assert "plan" not in out
    error = out["plan_error"]
    assert "截断" in error, f"半截 JSON 要提示截断，实际：{error}"

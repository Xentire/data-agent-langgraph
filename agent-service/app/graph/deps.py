# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""节点依赖容器（对应 Java 里注入到 `@Component` 的依赖集合）。

为什么不把依赖塞进 `state`：state 会被 checkpoint 序列化到 Redis，
把 `httpx.AsyncClient`、`ChatOpenAI` 放进去会直接序列化失败（而且每次 checkpoint 都拷贝一遍）。
依赖通过闭包注入节点函数，state 只留纯数据。

这里也是**节点能看到的东西的上限**：只有网关仓库、LLM 仓库和配置。
节点里面出现任何别的东西，都应该先问一句"这是不是该放在 service 层"。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.domain.gateway import GatewayError
from app.domain.llm import LlmUsage
from app.graph import prompts
from app.graph.state import AgentState
from app.repository.gateway_repository import GatewayRepository
from app.repository.llm_repository import LlmRepository


@dataclass(slots=True)
class GraphDeps:
    settings: Settings
    gateway: GatewayRepository
    llm: LlmRepository
    # 由 runtime 注入：把节点级 usage 汇总给网关计量
    usage_sink: Any | None = None
    _model_cache: dict[int, ChatOpenAI] = field(default_factory=dict)

    def model_for(self, state: AgentState, *, temperature: float | None = None) -> ChatOpenAI:
        """同一个 run 内复用模型实例；run 之间不共享（模型配置可能被运营改动）。"""
        spec = state.get("model") or {}
        key = hash((spec.get("model"), spec.get("baseUrl"), temperature))
        cached = self._model_cache.get(key)
        if cached is not None:
            return cached
        model = self.llm.build_model(spec, temperature=temperature)
        self._model_cache[key] = model
        return model

    # ------------------------------------------------------------------ #
    # LLM：统一的两个出口
    #
    # 节点**不应该**自己去 import repository —— 那样每个节点都能直連 LLM，
    # GraphDeps 就形同虚设。所有模型调用必须经由这两个方法，
    # 将来要做 per-run 限流、成本录像，改这里一处即可。
    # ------------------------------------------------------------------ #

    async def complete(
        self,
        state: AgentState,
        messages: Sequence[BaseMessage],
        usage: LlmUsage | None = None,
        *,
        temperature: float | None = None,
    ) -> str:
        return await self.llm.complete(self.model_for(state, temperature=temperature), messages, usage)

    async def stream(
        self,
        state: AgentState,
        messages: Sequence[BaseMessage],
        usage: LlmUsage | None = None,
        *,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        # 同样是异步生成器：上层直接 `async for`，不允许 Returns 协程
        async for delta in self.llm.stream(self.model_for(state, temperature=temperature), messages, usage):
            yield delta

    async def prompt(self, agent_id: str, name: str, **variables: Any) -> str:
        """网关配置优先，本地模板兜底。网关失败不阻塞主流程。"""
        flat = {k: "" if v is None else str(v) for k, v in variables.items()}
        try:
            remote = await self.gateway.render_prompt(agent_id, name, flat)
        except GatewayError:
            remote = None
        if remote:
            return remote
        return prompts.local(name, **flat)

    def thread_key(self, state: AgentState) -> dict[str, Any]:
        return {
            "thread_id": state.get("thread_id"),
            "agent_id": state.get("agent_id"),
            "trace_id": state.get("trace_id"),
        }

    def usage_entry(self, node: str, usage: LlmUsage) -> dict[str, Any]:
        # 必须落成 str：`NodeName` 是 StrEnum，直接塞进 state 会被 checkpoint 的 msgpack 判为
        # "unregistered type"（当前只 warn，未来版本直接拒绝反序列化），而且 state 里本就不该有枚举。
        return {"node": str(node), **usage.as_dict()}

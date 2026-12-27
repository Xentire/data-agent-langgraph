# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""依赖装配（对应 Java 的 `@Configuration` + `@Bean`）。

把"谁依赖谁"集中在一处有三个好处：

1. **单一注入点**：`main.py` 的 lifespan 只管生命周期，不再关心构造顺序。
2. **可测性**：单测可以直接构造自己想要的组合，不用走 FastAPI 的依赖覆盖。
3. **约束可见**： reviewer 一眼能看到 service 只拿得到 repository，拿不到 LLM 细节以外的东西。

层次规则（单向依赖，不允许反向）：

    api(controller)  ->  service  ->  repository  ->  domain
                            |
                            +-------->  graph(编排) -> domain

特别注意：**graph 依赖 service 是被禁止的**。节点只能看到 `GraphDeps` 暴露的能力，
一旦节点里出现 HTTP/ORM 调用，LangGraph 的重放（checkpoint 恢复）就会重复副作用。
"""

from __future__ import annotations

from dataclasses import dataclass

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings
from app.graph.build import build_graph
from app.graph.deps import GraphDeps
from app.repository.checkpoint_repository import CheckpointRepository
from app.repository.gateway_repository import GatewayRepository
from app.repository.idempotency_repository import IdempotencyRepository
from app.repository.llm_repository import LlmRepository
from app.repository.memory_repository import ConversationMemoryRepository
from app.service.llm_capability_service import LlmCapabilityService
from app.service.run_service import RunService
from app.service.state_service import StateService


@dataclass(slots=True)
class Container:
    """进程级单例集合。构造与销毁都发生在 `main.py` 的 lifespan 里。"""

    settings: Settings
    graph: CompiledStateGraph
    deps: GraphDeps
    gateway: GatewayRepository
    memory: ConversationMemoryRepository
    checkpoints: CheckpointRepository
    idempotency: IdempotencyRepository
    llm_capability: LlmCapabilityService
    run_service: RunService
    state_service: StateService


def build_container(
    settings: Settings,
    checkpointer: BaseCheckpointSaver,
    checkpoints: CheckpointRepository,
) -> Container:
    """按 `repository -> graph -> service` 的顺序装配。

    `checkpoint` 的生命周期比 container 长（连接要先建、后关），
    所以由调用方持有仓库、把 saver 传进来，而不是在这里自己开连接。
    """
    gateway = GatewayRepository(settings)
    memory = ConversationMemoryRepository(settings)

    deps = GraphDeps(settings=settings, gateway=gateway, llm=LlmRepository(settings))
    graph = build_graph(deps, checkpointer)
    checkpoints.attach(graph)

    return Container(
        settings=settings,
        graph=graph,
        deps=deps,
        gateway=gateway,
        memory=memory,
        checkpoints=checkpoints,
        # 连接在 lifespan 里 open()：构造期不碰网络，单测才能直接 new 出来
        idempotency=IdempotencyRepository(settings),
        # 反向能力：Java 侧需要 LLM 时回调这里，不再自己持有 ChatModel
        llm_capability=LlmCapabilityService(settings=settings, llm=deps.llm),
        run_service=RunService(
            graph=graph,
            deps=deps,
            settings=settings,
            gateway=gateway,
            memory=memory,
            checkpoints=checkpoints,
        ),
        state_service=StateService(checkpoints),
    )


__all__ = ["Container", "build_container"]

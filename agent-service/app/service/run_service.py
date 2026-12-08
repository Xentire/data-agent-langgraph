# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""一次 run 的业务编排（对应 Java 的 Service 层）。

这里管的是"一次分析会话怎么跑完"：拼初始状态、驱动图、把图事件翻译成协议帧、
处理暂停/完成/失败/取消四条终止路径。它**不碰** HTTP 分帧（那是 `stream_service`）、
也不关心 Redis 怎么连（那是 `repository`）。

核心设计：**生产者/消费者解耦**。
`graph.astream()` 跑在独立 asyncio task 里，把事件转成帧塞进 `EventStream`；
HTTP 层的生成器只负责 `await` 队列里的帧。

1. 客户端断连（`GeneratorExit`）时能干净地 `task.cancel()`，不留孤儿 run 一直烧额度。
2. 队列空闲由 `EventStream` 补心跳，防止中间设备按静默超时掐连接。
3. 取消 / 超时 / 异常三条终止路径收敛到一处，语义统一。

HITL 的恢复用 `Command(resume=...)`：暂停点是 `human_review` 节点里的一个值，
恢复时直接成为 `interrupt()` 的返回值 —— **不依赖 checkpoint 的内部结构**。
这点很关键：老链路的 `interruptBefore` 要读 checkpoint 的 next 才能恢复，跨语言复刻极易写错。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, Overwrite

from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.gateway import GatewayError
from app.domain.wire import RunRequest
from app.graph.build import RECURSION_LIMIT
from app.graph.deps import GraphDeps
from app.repository.checkpoint_repository import CheckpointRepository
from app.repository.gateway_repository import GatewayRepository
from app.repository.memory_repository import ConversationMemoryRepository
from app.service.events import RunEventBuilder
from app.service.stream_service import EventStream

log = get_logger(__name__)


class TooManyRuns(RuntimeError):
    """并发配额用尽。网关据此返回 429，或降级到老链路。"""


# 一轮 = 一个独立问题，但**同一个 thread 会承载多轮**（conversationId 就是 threadId），
# checkpoint 里上一轮留下的字段会被原样继承。不清空会踩三个坑：
#
# 1. `final_answer` 残留 → 本轮没产出结论时，收尾会把上一轮的回答当成这一轮发出去。
#    真实翻车：schema 召回到 6 张表、feasibility 补了口径、planner 也出了计划，
#    用户收到的却是上一轮的"没有召回到可用的表结构"，而且连发两轮一模一样。
# 2. `plan` / `current_step` 残留 → executor 可能执行上一轮已经废弃的计划。
# 3. `route_after_plan_validate` 用 `final_answer` 判断"该收尾了"，
#    残留会让计划校验失败时直接 END，而不是回 planner 重写。
#
# 带 reducer 的字段（step_results/usage/node_errors）必须用 `Overwrite`：
# 普通赋值会被 `operator.add` 当成"追加"，清不掉，还会让 token 统计跨轮累加。
_TURN_RESET: dict[str, Any] = {
    # 理解层
    "intent": "",
    "canonical_query": "",
    "evidence": "",
    "schema_text": "",
    "relation_ok": False,
    "relation_retry": 0,
    "feasible": False,
    "reject_reason": "",
    "assumptions": "",
    # 计划层
    # `plan` 必须置 None 而不是 {}：`as_plan({})` 会得到一个"合法但为空"的计划，
    # 把 planner 的解析失败伪装成 "execution_plan 不能为空"，真正原因被吃掉。
    "plan": None,
    "plan_error": "",
    "plan_repair_count": 0,
    "human_decision": {},
    "current_step": 0,
    "total_steps": 0,
    # 执行层
    "sql": "",
    "sql_error": "",
    "sql_retry": 0,
    "sql_result": {},
    "python_code": "",
    "python_error": "",
    "python_retry": 0,
    "python_ok": False,
    "python_result": {},
    "analysis": "",
    # 输出
    "report": "",
    "final_answer": "",
    # 观测（带 reducer，必须 Overwrite 才清得掉）
    "step_results": Overwrite([]),
    "usage": Overwrite([]),
    "node_errors": Overwrite([]),
}


@dataclass
class RunSession:
    """单个 thread 的一次执行。生命周期 ≤ 一次 HTTP 连接（长期状态在 Redis）。"""

    req: RunRequest
    thread_id: str
    graph: CompiledStateGraph
    deps: GraphDeps
    settings: Settings
    gateway: GatewayRepository
    memory: ConversationMemoryRepository
    checkpoints: CheckpointRepository
    started_at: float = field(default_factory=time.time)

    # 运行时状态：全部 init=False，由 frames()/stop() 管理
    _stream: EventStream = field(default_factory=EventStream, init=False, repr=False)
    _events: RunEventBuilder = field(init=False, repr=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _cancelled: bool = field(default=False, init=False, repr=False)
    _final_answer: str = field(default="", init=False, repr=False)
    # 上一个节点完成时刻；只用于排障日志（下一次长静默时能看出是哪个节点在跑）
    _last_node_at: float = field(default=0.0, init=False, repr=False)

    # ------------------------------------------------------------------ #
    # 对外
    # ------------------------------------------------------------------ #

    @property
    def stream(self) -> EventStream:
        return self._stream

    @property
    def alive(self) -> bool:
        return self._task is not None and not self._task.done()

    async def frames(self) -> AsyncIterator[str]:
        """SSE 帧生成器，直接喂给 StreamingResponse。"""
        self._events = RunEventBuilder(self.thread_id, self._stream)
        self._task = asyncio.create_task(self._produce(), name=f"run-{self.thread_id}")
        try:
            async for frame in self._stream.frames():
                yield frame
        finally:
            # 生成器退出 = 客户端走了。无论是否正常结束，都要把图任务收干净
            await self.stop()

    async def stop(self) -> None:
        """幂等停止：`cancel` API 与客户端断连都会走到这里。"""
        self._cancelled = True
        self._stream.close()
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    # ------------------------------------------------------------------ #
    # 生产者
    # ------------------------------------------------------------------ #

    async def _produce(self) -> None:
        config = {
            "configurable": {"thread_id": self.thread_id},
            "recursion_limit": RECURSION_LIMIT,
        }
        try:
            payload = await self._build_payload()
            async with asyncio.timeout(self.settings.run_timeout_seconds):
                async for mode, chunk in self.graph.astream(
                    payload, config, stream_mode=["custom", "updates"]
                ):
                    if self._cancelled:
                        break
                    if mode == "custom":
                        self._events.token(chunk)
                    elif mode == "updates":
                        self._on_updates(chunk)
            if not self._cancelled:
                await self._finish()
        except asyncio.CancelledError:
            log.info("run cancelled, thread_id=%s", self.thread_id)
            raise
        except GatewayError as exc:
            self._events.failed(code=exc.code, message=str(exc), retryable=exc.retryable)
        except TimeoutError:
            self._events.failed(
                code="AGENT_TIMEOUT", message="分析超时，请缩小问题范围后重试", retryable=True
            )
        except Exception as exc:  # noqa: BLE001 - 任何未捕获异常都必须变成可读的失败帧
            log.exception("run failed, thread_id=%s", self.thread_id)
            self._events.failed(code="INTERNAL", message=f"服务内部错误：{exc}", retryable=True)
        finally:
            self._stream.close()

    async def _build_payload(self) -> dict[str, Any] | Command:
        if self.req.is_resume:
            resume = self.req.resume
            assert resume is not None
            return Command(
                resume={
                    "approved": resume.approved,
                    "content": resume.content,
                    "rejectedPlan": resume.rejected_plan,
                }
            )

        ctx = await self.gateway.resolve_context(self.req.agent_id, query=self.req.query)
        history = await self.memory.load(self.req.conversation_id)
        human_review = self.req.human_review or ctx.human_review_default
        return {
            # 每轮重置上一轮的残留（见 _TURN_RESET）
            **_TURN_RESET,
            "agent_id": self.req.agent_id,
            "conversation_id": self.req.conversation_id,
            "thread_id": self.thread_id,
            "tenant_id": self.req.tenant_id,
            "user_id": self.req.user_id,
            "trace_id": self.req.trace_id or "",
            "query": self.req.query,
            # NL2SQL-only 是一次性 SQL 生成，中间插一道人工确认纯属打扰
            "human_review": human_review and not self.req.nl2sql_only,
            "nl2sql_only": self.req.nl2sql_only,
            "multi_turn_context": history,
            "dialect": ctx.dialect,
            "model": ctx.model,
            "schema_top_k": ctx.schema_top_k,
        }

    def _on_updates(self, chunk: Any) -> None:
        """`updates` 模式只用来捞未流式下发的 final_answer（多数节点已经在逐 token 打字）。

        顺带打一条节点耗时日志：网关判"空闲超时"时只知道自己 45s 没收到帧，
        查不出是哪个节点在跑。有了这行，看最后一条 `node done` 就知道卡点的下一个节点是谁。
        """
        if not isinstance(chunk, dict):
            return
        now = time.time()
        for node, delta in chunk.items():
            prev = self._last_node_at or self.started_at
            self._last_node_at = now
            log.info(
                "node done: %s, nodeMs=%d, totalMs=%d",
                node,
                int((now - prev) * 1000),
                int((now - self.started_at) * 1000),
            )
            if isinstance(delta, dict) and delta.get("final_answer"):
                self._final_answer = str(delta["final_answer"])

    # ------------------------------------------------------------------ #
    # 收尾
    # ------------------------------------------------------------------ #

    async def _finish(self) -> None:
        snapshot = await self.checkpoints.snapshot(self.thread_id)

        # **只认本轮产生的答案**：snapshot.values 是整个 thread 的累积状态，读它等于
        # 允许上一轮的回答冒充这一轮（见 _TURN_RESET 的第 1 条）。
        # 本轮确实没产出时宁可为空，让前端显示"没有生成有效结论"——
        # 给出一个错的答案比承认没答案更糟，用户会以为数据源没绑好。
        final = self._final_answer

        if snapshot.paused:
            # 挂起：把 interruptId 交给前端，它 resume 时要带回 threadId
            self._events.paused(snapshot.values.get("plan") or {}, snapshot.interrupt_id)
            return

        self._events.completed(final, usage=self._collect_usage(snapshot.values))

        # 多轮记忆：只存"问题 + 结论摘要"，不存全量结果（ checkpoint 已经够大了）
        await self.memory.append_turn(
            self.req.conversation_id, self.req.query or "", final[:800]
        )
        await self._report_usage(snapshot.values)

    @staticmethod
    def _collect_usage(values: dict[str, Any]) -> dict[str, Any]:
        usage = values.get("usage") or []
        if not usage:
            return {}
        total = sum(int(item.get("totalTokens") or 0) for item in usage if isinstance(item, dict))
        return {"calls": len(usage), "totalTokens": total}

    async def _report_usage(self, values: dict[str, Any]) -> None:
        if not values.get("usage"):
            return
        await self.gateway.report_usage(
            {
                "threadId": self.thread_id,
                "agentId": self.req.agent_id,
                "tenantId": self.req.tenant_id,
                "usage": values.get("usage"),
                "elapsedMs": int((time.time() - self.started_at) * 1000),
            }
        )


class RunService:
    """进程内的 run 注册表：只管"活的 run"，长期状态在 Redis。

    为什么会话表在进程内：**取消需要精确杀死那个协程**，跨实例做不到。
    代价是不能多 worker，扩容靠多副本 + 网关侧 `sessionAffinity`（见 03-rollout.md）。
    """

    def __init__(
        self,
        graph: CompiledStateGraph,
        deps: GraphDeps,
        settings: Settings,
        gateway: GatewayRepository,
        memory: ConversationMemoryRepository,
        checkpoints: CheckpointRepository,
    ) -> None:
        self._graph = graph
        self._deps = deps
        self._settings = settings
        self._gateway = gateway
        self._memory = memory
        self._checkpoints = checkpoints
        self._sessions: dict[str, RunSession] = {}

    @property
    def active(self) -> int:
        return sum(1 for s in self._sessions.values() if s.alive)

    @property
    def active_threads(self) -> list[str]:
        """优雅停机用：交给 supervisior 逐个 cancel，不要去读私有字段。"""
        return list(self._sessions)

    def create(self, req: RunRequest) -> RunSession:
        if self.active >= self._settings.max_concurrent_runs:
            raise TooManyRuns(f"并发已达上限 {self._settings.max_concurrent_runs}")
        thread_id = req.thread_id or str(uuid.uuid4())
        session = self._spawn(req, thread_id)
        return session

    def resume(self, req: RunRequest) -> RunSession:
        if not req.thread_id:
            raise ValueError("resume 必须带 threadId")
        existing = self._sessions.get(req.thread_id)
        if existing and existing.alive:
            # 同一个 thread 并发 resume 会让 checkpoint 写冲突，掐掉第二次
            raise RuntimeError("该 thread 正在执行中，不能并发 resume")
        return self._spawn(req, req.thread_id)

    async def cancel(self, thread_id: str) -> bool:
        session = self._sessions.pop(thread_id, None)
        if not session:
            return False
        await session.stop()
        return True

    async def shutdown(self) -> None:
        for thread_id in self.active_threads:
            await self.cancel(thread_id)

    def forget(self, thread_id: str) -> None:
        self._sessions.pop(thread_id, None)

    # ------------------------------------------------------------------ #

    def _spawn(self, req: RunRequest, thread_id: str) -> RunSession:
        session = RunSession(
            req=req,
            thread_id=thread_id,
            graph=self._graph,
            deps=self._deps,
            settings=self._settings,
            gateway=self._gateway,
            memory=self._memory,
            checkpoints=self._checkpoints,
        )
        self._sessions[thread_id] = session
        return session

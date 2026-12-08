# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""网关能力回调（对应 Java 的 Mapper / 外部服务 Repository）。

Agent 侧**唯一的业务数据出口**：所有"事实"都通过这里回调 Java。
设计约束：

- 幂等读（context / recall / prompt）允许重试；有副作用或有成本的（SQL、Python 执行）**禁止重试**——
  一条 SELECT 重试两次就是三倍数据库压力，而且用户会看到两份结果。
- 连续失败触发熔断，避免下游抖动时把链路拖垮。
- 所有请求带 HMAC 签名；`tenantId` 只透传，不做任何本地授权判断（见 01-boundary.md）。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.security import sign_outbound
from app.domain.gateway import AgentContext, GatewayError, PythonResult, SqlResult
from app.repository.base import CircuitBreaker, RetryPolicy

log = get_logger(__name__)

PREFIX = "/internal/agent/v1"


class GatewayRepository:
    """协程安全：单实例复用 `httpx.AsyncClient`（连接池）。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.gateway_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.gateway_timeout_ms / 1000),
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        )
        self._breaker = CircuitBreaker(threshold=5, open_seconds=30)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def ping(self) -> bool:
        """readiness 探针用：不抛异常，只回答"能不能通"。"""
        try:
            resp = await self._client.get("/actuator/health", timeout=2)
        except Exception:  # noqa: BLE001 - 探针就是要吞掉所有异常
            return False
        return resp.status_code < 500

    # ------------------------------------------------------------------ #
    # 底层
    # ------------------------------------------------------------------ #

    async def _post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        retries: int = 0,
        timeout: float | None = None,  # noqa: ASYNC109 - 单次请求超时，不是取消信号
    ) -> dict[str, Any]:
        if self._breaker.is_open:
            raise GatewayError("GATEWAY_CIRCUIT_OPEN", "网关能力接口熔断中", retryable=True)

        full_path = PREFIX + path
        # 签名必须覆盖"原始 body 字节"：先序列化一次，重试时复用同一份体，
        # 否则每次重试重算 JSON 可能因 key 顺序变化导致签名与 body 不一致。
        body = httpx.Request(
            "POST", self._settings.gateway_base_url.rstrip("/") + full_path, json=payload
        ).content
        headers = sign_outbound(self._settings.gateway_hmac_secret, "POST", full_path, body)
        headers["Content-Type"] = "application/json"

        async def send() -> dict[str, Any]:
            try:
                resp = await self._client.post(
                    full_path,
                    content=body,
                    headers=headers,
                    timeout=timeout or self._settings.gateway_timeout_ms / 1000,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise GatewayError("GATEWAY_UNREACHABLE", f"网关不可达：{exc}", retryable=True) from exc
            if resp.status_code >= 500:
                raise GatewayError("GATEWAY_5XX", f"网关返回 {resp.status_code}", retryable=True)
            if resp.status_code >= 400:
                # 4xx 是"我传错了"或"没权限"，重试一万次也一样，判定不可重试
                raise GatewayError(
                    "GATEWAY_4XX",
                    f"网关拒绝请求 {resp.status_code}: {resp.text[:300]}",
                    retryable=False,
                )
            data = resp.json()
            return data if isinstance(data, dict) else {"data": data}

        return await RetryPolicy(retries=retries).run(
            send,
            breaker=self._breaker,
            is_retryable=lambda exc: isinstance(exc, GatewayError) and exc.retryable,
            on_opened=self._on_circuit_open,
        )

    def _on_circuit_open(self) -> None:
        log.warning(
            "gateway circuit opened",
            extra={"extra_fields": {"streak": self._breaker.failure_count}},
        )

    # ------------------------------------------------------------------ #
    # 能力
    # ------------------------------------------------------------------ #

    async def resolve_context(self, agent_id: str, *, query: str = "") -> AgentContext:
        data = await self._post(
            "/context", {"agentId": agent_id, "query": query}, retries=2, timeout=5
        )
        return AgentContext(
            agent_id=agent_id,
            dialect=data.get("dialect") or "MySQL",
            model=data.get("model") or {},
            max_sql_retry=int(data.get("maxSqlRetry") or self._settings.max_sql_retry),
            max_python_retry=int(data.get("maxPythonRetry") or self._settings.max_python_retry),
            human_review_default=bool(data.get("humanReviewDefault", False)),
            schema_top_k=int(data.get("schemaTopK") or 10),
        )

    async def recall_schema(self, agent_id: str, query: str, top_k: int = 10) -> str:
        data = await self._post(
            "/schema/recall", {"agentId": agent_id, "query": query, "topK": top_k}, retries=2
        )
        return str(data.get("schemaText") or "")

    async def recall_knowledge(self, agent_id: str, query: str) -> str:
        data = await self._post("/knowledge/recall", {"agentId": agent_id, "query": query}, retries=2)
        return str(data.get("evidence") or "")

    async def execute_sql(
        self, agent_id: str, sql: str, *, max_rows: int = 200, timeout_ms: int = 30_000
    ) -> SqlResult:
        """注意：retries=0。SQL 执行既贵又有副作用，失败交给 LangGraph 的重试边重生成 SQL。"""
        data = await self._post(
            "/sql/execute",
            {"agentId": agent_id, "sql": sql, "maxRows": max_rows, "timeoutMs": timeout_ms},
            retries=0,
            timeout=timeout_ms / 1000 + 5,
        )
        return SqlResult(
            columns=[str(c) for c in data.get("columns") or []],
            rows=list(data.get("rows") or []),
            truncated=bool(data.get("truncated", False)),
            elapsed_ms=int(data.get("elapsedMs") or 0),
            error=data.get("error"),
        )

    async def execute_python(
        self, agent_id: str, code: str, stdin: str = "", *, timeout_ms: int = 90_000
    ) -> PythonResult:
        data = await self._post(
            "/python/execute",
            {"agentId": agent_id, "code": code, "stdin": stdin, "timeoutMs": timeout_ms},
            retries=0,
            timeout=timeout_ms / 1000 + 10,
        )
        return PythonResult(
            stdout=str(data.get("stdout") or ""),
            stderr=str(data.get("stderr") or ""),
            exit_code=int(data.get("exitCode") or 0),
            error=data.get("error"),
        )

    async def render_prompt(self, agent_id: str, prompt_type: str, variables: dict[str, Any]) -> str | None:
        """优先用 Java 侧 `user_prompt_config` 的已启用配置；没有配置返回 None，走本地模板。"""
        data = await self._post(
            "/prompt/render",
            {"agentId": agent_id, "type": prompt_type, "variables": variables},
            retries=1,
            timeout=5,
        )
        text = data.get("prompt")
        return str(text) if text else None

    async def report_usage(self, payload: dict[str, Any]) -> None:
        """计量上报：失败不影响主流程。"""
        if not self._settings.usage_report_enabled:
            return
        try:
            await self._post("/usage", payload, retries=0, timeout=3)
        except Exception as exc:  # noqa: BLE001 - 计量失败绝不影响用户请求
            log.debug("usage report failed: %s", exc)

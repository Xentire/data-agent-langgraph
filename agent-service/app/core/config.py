# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Agent 服务全局配置。

原则：所有可变行为都要能通过环境变量覆盖（容器化 + 灰度需要）。
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal
from urllib.parse import quote, urlsplit, urlunsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---------- 服务 ----------
    app_name: str = "dataagent-agent-service"
    env: Literal["dev", "staging", "prod"] = "dev"
    host: str = "0.0.0.0"
    port: int = 8090
    log_level: str = "INFO"
    # 单实例最大并发 run 数，超过直接 429，保护 LLM 配额与 Redis 连接
    max_concurrent_runs: int = 64

    # ---------- 网关（Java） ----------
    gateway_base_url: str = "http://data-agent-backend:8065"
    gateway_timeout_ms: int = 30_000
    # 网关 -> Agent 的静态服务令牌（K8s 内网 + NetworkPolicy，等价于 mTLS 的轻量替代）
    gateway_service_token: str = "change-me-in-prod"
    # Agent -> 网关能力 API 的 HMAC 密钥
    gateway_hmac_secret: str = "change-me-in-prod"

    # ---------- Checkpoint ----------
    checkpoint_backend: Literal["redis", "memory"] = "redis"
    redis_url: str = "redis://redis-agent:6379/0"
    # 单独给密码，避免把口令写进 redis_url 后被打进日志/镜像层。
    # 非空时由 `redis_dsn` 拼进 URL；redis_url 里已经带了 `:pass@` 则以 URL 为准。
    redis_password: str = ""
    # RESP 协议版本，默认 2 而不是 3。
    # 原因：redis-py 8.x 默认走 RESP3，建连时先发 `HELLO 3`；而 Redis < 6.0
    # （Windows 上的老移植版尤其常见）不认 HELLO，报 "unknown command 'HELLO'"。
    # 这个错误被 fail-open 吞掉后，症状是"服务能起、但 Redis 里永远没数据"——
    # 排查成本远高于收益。RESP2 在所有版本都支持，这里不做自动探测。
    redis_protocol: int = 2
    # 会话态保留 24h：够用户第二天接着看，也不至于把 Redis 撑爆
    checkpoint_ttl_seconds: int = 86_400
    # 多轮上下文（用户问题 + 计划摘要）保留时长
    memory_ttl_seconds: int = 86_400

    # ---------- 请求级幂等 ----------
    # 关闭后不拦重复提交（联调时想连着问同一句可以关掉）
    idempotency_enabled: bool = True
    # 窗口取 60s：覆盖"用户双击 + 网络重试"的典型间隔，又不至于把正常重问当成重复
    idempotency_ttl_seconds: int = 60

    # ---------- 编排参数 ----------
    max_plan_repair: int = 3          # 与现有 HumanFeedbackNode 的 3 次一致
    max_sql_retry: int = 3
    max_python_retry: int = 5         # 与 code-executor.python-max-tries-count 一致
    max_relation_retry: int = 2
    human_review_default: bool = False
    heartbeat_seconds: int = 15
    run_timeout_seconds: int = 600    # 整图硬超时，防僵尸 run
    node_timeout_seconds: int = 180
    # Python 沙箱（Docker）总开关，默认 true = 保持完整计算能力。
    # 本机 Docker 起不来时设 false（AGENT_PYTHON_SANDBOX_ENABLED=false）：
    # 规划出的 PYTHON_GENERATE 步骤整体跳过，图直接基于 SQL 结果出报告，
    # 避免每次连 Docker 空等约 3 分钟、把 600s 整轮预算烧光。
    python_sandbox_enabled: bool = True

    # ---------- LLM ----------
    llm_timeout_seconds: int = 120
    llm_max_retries: int = 2
    llm_max_tokens: int = 4096
    llm_temperature: float = 0.2
    # 本地兜底模型（网关不可用时用于降级，不对外暴露）
    fallback_model: str = ""
    fallback_base_url: str = ""
    fallback_api_key: str = Field(default_factory=lambda: os.getenv("DASHSCOPE_API_KEY", ""))

    # ---------- 可观测 ----------
    otel_enabled: bool = False
    otel_endpoint: str = ""
    usage_report_enabled: bool = True

    @property
    def redis_dsn(self) -> str:
        """带密码的 Redis URL。

        优先级：`redis_url` 里已带 `:pass@` > `redis_password` > 无密码。
        用 `urlsplit` 拼而不是字符串替换——密码里出现 `@` `/` `:` 时，
        手拼会把 URL 拆错，症状是"连接串看着对，鉴权一直失败"。

        协议版本不在这里拼：各客户端显式传 `protocol=settings.redis_protocol`。
        """
        if not self.redis_password:
            return self.redis_url
        parts = urlsplit(self.redis_url)
        if parts.password is not None:
            return self.redis_url
        netloc = f":{quote(self.redis_password, safe='')}@{parts.hostname}"
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))

    @property
    def redis_safe_url(self) -> str:
        """可安全打日志的连接串：去掉用户名和口令，只留 host/port/db。

        日志会进 ELK 和容器 stdout，把密码写进去等于把口令抄在所有能看日志的人手里。
        """
        parts = urlsplit(self.redis_dsn)
        netloc = parts.hostname or ""
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))

    @property
    def heartbeat_interval(self) -> float:
        return float(max(5, self.heartbeat_seconds))


@lru_cache
def get_settings() -> Settings:
    return Settings()

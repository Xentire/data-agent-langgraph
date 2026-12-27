# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""双向鉴权。

- 网关 -> Agent：静态服务令牌（内网 + NetworkPolicy 兜底；上生产可平滑换成 mTLS）
- Agent -> 网关：HMAC-SHA256 请求签名，防重放（ts + nonce）

为什么 Agent 不解析用户 JWT：`EventSource` 不能带自定义 header，浏览器身份只在网关可见。
Agent 收到的 `tenantId/userId` 是网关算好的事实，只能透传，不能据此做授权判定。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import Header, HTTPException, Request, status

from app.core.config import Settings

_TS_TOLERANCE_SECONDS = 300

SERVICE_TOKEN_HEADER = "X-Agent-Service-Token"
SIG_HEADER = "X-Agent-Signature"
TS_HEADER = "X-Agent-Timestamp"
NONCE_HEADER = "X-Agent-Nonce"


def _safe_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


async def require_service_token(
    request: Request,
    x_agent_service_token: str | None = Header(default=None, alias=SERVICE_TOKEN_HEADER),
) -> None:
    """FastAPI 依赖：校验网关身份。"""
    settings: Settings = request.app.state.settings
    if not x_agent_service_token or not _safe_equals(x_agent_service_token, settings.gateway_service_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid service token")


def _canonical(method: str, path: str, body: bytes, ts: str, nonce: str) -> str:
    body_hash = hashlib.sha256(body).hexdigest()
    return "\n".join([ts, nonce, method.upper(), path, body_hash])


def sign_outbound(secret: str, method: str, path: str, body: bytes) -> dict[str, str]:
    """生成调用网关能力 API 的签名头。"""
    ts = str(int(time.time()))
    nonce = secrets.token_hex(8)
    mac = hmac.new(
        secret.encode("utf-8"),
        _canonical(method, path, body, ts, nonce).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return {TS_HEADER: ts, NONCE_HEADER: nonce, SIG_HEADER: mac}


def verify_inbound_signature(secret: str, method: str, path: str, body: bytes, headers: dict[str, str]) -> bool:
    """网关侧校验（Java 的 `InternalAuthFilter` 与此实现等价，见单测 test_signature.py）。"""
    ts = headers.get(TS_HEADER.lower(), "")
    nonce = headers.get(NONCE_HEADER.lower(), "")
    sig = headers.get(SIG_HEADER.lower(), "")
    if not (ts and nonce and sig):
        return False
    if abs(int(time.time()) - int(ts)) > _TS_TOLERANCE_SECONDS:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        _canonical(method, path, body, ts, nonce).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return _safe_equals(sig, expected)

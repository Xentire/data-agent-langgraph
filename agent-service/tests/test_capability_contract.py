# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""反向能力接口（Java -> Python）的契约测试。

Java `LlmCapabilityClient` 发的是 camelCase（`modelSpec` / `maxTokens`），
见 docs/refactor/02-protocol.md。之前 capability.py 没配 alias_generator，
Pydantic 以 extra=ignore 静默丢掉了 `modelSpec`，`model_spec` 恒为 None，
于是每次请求都返回 `MODEL_NOT_CONFIGURED`，且不会有任何解析报错。
"""

from __future__ import annotations

from unittest.mock import Mock

from app.domain.capability import LlmCompleteRequest
from app.service.llm_capability_service import LlmCapabilityService


def test_llm_request_accepts_camel_case_from_java():
    req = LlmCompleteRequest.model_validate(
        {
            "system": "",
            "user": "Hello",
            "maxTokens": 32,
            "modelSpec": {
                "baseUrl": "https://api.example.com/v1",
                "apiKey": "sk-test",
                "model": "test-model",
                "maxTokens": 2000,
            },
        }
    )
    assert req.max_tokens == 32
    assert req.model_spec is not None
    assert req.model_spec["baseUrl"] == "https://api.example.com/v1"
    assert req.model_spec["apiKey"] == "sk-test"
    assert req.model_spec["model"] == "test-model"


def test_llm_request_still_accepts_snake_case_internally():
    req = LlmCompleteRequest(user="Hello", model_spec={"baseUrl": "x", "apiKey": "k", "model": "m"})
    assert req.model_spec is not None
    assert req.model_spec["model"] == "m"


def test_llm_request_without_model_spec_is_allowed():
    req = LlmCompleteRequest.model_validate({"user": "Hello"})
    assert req.model_spec is None


async def test_capability_service_uses_gateway_model_spec():
    captured: dict = {}

    class StubLlm:
        def build_model(self, spec, *, temperature=None):
            captured["spec"] = spec
            return object()

        async def complete(self, model, messages, usage):
            return "上月GMV分析"

    service = LlmCapabilityService(settings=Mock(), llm=StubLlm())
    raw = {
        "user": "上个月 GMV 是多少",
        "modelSpec": {"baseUrl": "https://api.example.com/v1", "apiKey": "sk", "model": "m"},
    }

    response = await service.complete(LlmCompleteRequest.model_validate(raw))

    assert response.error is None
    assert response.text == "上月GMV分析"
    assert captured["spec"]["model"] == "m"

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""路由聚合（对应 Java 里 Controller 挂载到 `@RequestMapping` 的根路径）。

`main.py` 只 include 这一个 router：加新模块时改这里，不用碰应用入口。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.controller import capability_controller, health_controller, runs_controller

api_router = APIRouter()
api_router.include_router(runs_controller.router)
api_router.include_router(capability_controller.router)
api_router.include_router(health_controller.router)

__all__ = ["api_router"]

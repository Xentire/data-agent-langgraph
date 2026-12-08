#!/usr/bin/env python3

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""边界守卫：用机器检查"Python 侧不许碰业务" + "分层不许被打破"。

这条规则如果只写在文档里，三个月后一定被人破窗——
"就这一次，直接连库快一点"、"这个查询从服务层拿正好顺手"，
每一次听起来都有道理，累积起来决策层就又变回单体了。

所以做成 CI 检查，退出码非 0 就卡住合并。检查两类：

1. **数据边界**：不许直连业务库、不许做授权判定、redis 只能用于 checkpoint/记忆。
2. **分层边界**：api -> service -> repository -> domain 单向依赖，graph 不许反向依赖上层。

用法：
    python scripts/check_boundary.py            # 检查 app/
    python scripts/check_boundary.py --fix-hint  # 顺带打印正确做法
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"

# 包名 -> 说明
FORBIDDEN_IMPORTS: dict[str, str] = {
    "sqlalchemy": "Agent 侧不允许直连业务库，请走 GatewayRepository.execute_sql",
    "pymysql": "同上",
    "pymysql3": "同上",
    "psycopg2": "同上",
    "psycopg": "同上",
    "pymongo": "同上",
    "jaydebeapi": "同上",
    "requests": "同步阻塞库会卡死事件循环，请用 httpx.AsyncClient",
    "urllib3": "同步阻塞库，请用 httpx",
}

# redis 只允许在这三个文件里出现（编排态 / 会话记忆 / 幂等窗口），且不得用于业务数据。
# idempotency_repository 里的 key 只活 60 秒，是"防重复提交"的临时窗口，不是业务状态。
REDIS_ALLOWED = {
    "app/repository/checkpoint_repository.py",
    "app/repository/memory_repository.py",
    "app/repository/idempotency_repository.py",
}

# 出现即视为越权的关键词（粗筛，命中需要人工确认）
AUTH_KEYWORDS = ("has_permission", "check_permission", "is_admin", "role_allowed")

# --------------------------------------------------------------------------- #
# 分层规则：路径前缀 -> 禁止依赖的顶层包名
#
#   api(controller)  ->  service  ->  repository  ->  domain
#                            +--------> graph(编排) -> domain
#
# 反向依赖一律禁止。唯一的例外是 `app/core/container.py`：
# 它的职责就是组装所有层，必须横向引用，见 LAYER_WHITELIST。
# --------------------------------------------------------------------------- #
LAYER_RULES: dict[str, tuple[str, ...]] = {
    "app/domain/": ("app.api", "app.service", "app.repository", "app.graph"),
    "app/repository/": ("app.api", "app.service", "app.graph"),
    "app/service/": ("app.api",),
    "app/graph/nodes/": ("app.api", "app.service", "app.repository"),
    "app/graph/edges/": ("app.api", "app.service", "app.repository"),
    "app/core/": ("app.api",),
}

# 装配层：唯一允许打破分层的文件
LAYER_WHITELIST = {
    "app/core/container.py",
}


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _layer_of(rel: str) -> str | None:
    if rel in LAYER_WHITELIST:
        return None
    for prefix in LAYER_RULES:
        if rel.startswith(prefix):
            return prefix
    return None


def check_file(path: Path) -> list[str]:
    rel = _rel(path)
    source = path.read_text(encoding="utf-8")
    problems: list[str] = []

    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{rel}: 语法错误 {exc}"]

    layer = _layer_of(rel)
    forbidden_layers = LAYER_RULES.get(layer or "", ())

    for node in ast.walk(tree):
        modules: list[str] = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules = [node.module]

        for module in modules:
            root_name = module.split(".")[0]

            if root_name in FORBIDDEN_IMPORTS:
                problems.append(f"{rel}:{node.lineno} 禁止导入 {module} —— {FORBIDDEN_IMPORTS[root_name]}")
            if root_name == "redis" and rel not in REDIS_ALLOWED:
                problems.append(f"{rel}:{node.lineno} redis 只允许用于 checkpoint/会话记忆")

            if layer and module.startswith("app."):
                for bad in forbidden_layers:
                    if module == bad or module.startswith(bad + "."):
                        problems.append(
                            f"{rel}:{node.lineno} 分层违规：{layer.rstrip('/')} 不应依赖 {module}"
                            f"（依赖方向只能是 api -> service -> repository -> domain）"
                        )

    for keyword in AUTH_KEYWORDS:
        if keyword in source:
            problems.append(f"{rel} 出现授权判定关键字 '{keyword}'，Agent 侧只允许透传身份")

    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fix-hint", action="store_true", help="打印正确做法")
    args = parser.parse_args()

    problems: list[str] = []
    files = sorted(APP.rglob("*.py"))
    for file in files:
        problems.extend(check_file(file))

    if problems:
        print("✗ 边界检查未通过：\n")
        for item in problems:
            print("  -", item)
        if args.fix_hint:
            print(
                "\n正确做法：\n"
                "  - 数据访问一律走 app/repository/gateway_repository.py 回调 Java；\n"
                "  - 身份字段只透传，不据此过滤；\n"
                "  - 节点(app/graph/nodes)只能看到 GraphDeps 暴露的能力，禁止自己访问服务层；\n"
                "  - 依赖方向：api -> service -> repository -> domain，唯一例外是 core/container.py。\n"
                "见 docs/refactor/01-boundary.md"
            )
        return 1

    print(f"✓ 边界检查通过（{len(files)} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

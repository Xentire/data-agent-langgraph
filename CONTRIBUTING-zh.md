中文 | [English](./CONTRIBUTING-en.md)

# 贡献指南

本仓库是 [spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent) 的衍生作品
（Apache License 2.0，见 [`NOTICE`](./NOTICE) 与 [`docs/ATTRIBUTION.md`](./docs/ATTRIBUTION.md)）。
提 PR 前请先了解下面三条约定。

## 一、提交前必须跑的三件事

```bash
# 1. 决策层（Python）
cd agent-service
pytest -q                        # 当前基线 58 passed
ruff check app tests
python scripts/check_boundary.py  # 分层守卫：api → service → repository → domain

# 2. 网关（Java）：改动了 Java 代码时
./mvnw -pl data-agent-management test

# 3. 发布前自检：许可证文件、明文密钥、本机绝对路径
python scripts/prepub_check.py
```

## 二、版权与署名的约定（Apache 2.0 §4(b)）

上游文件自带的 `Copyright 2024-2026 the original author or authors.` 文件头
**一个字都不要动**，包括删除、改写年份、替换成自己的名字。

- **修改上游文件**：在 `package`（Java）或 import 之后加一行说明改了什么：
  ```java
  // Modified by <你的名字>, <yyyy-MM>: <一句话说明>
  ```
- **新增文件**：写自己的版权头。
  - Python：`# Copyright <year> <name>` + `# SPDX-License-Identifier: Apache-2.0`
  - Java：沿用仓库统一的 Apache 头（checkstyle 会逐行校验格式），
    再在 `package` 之后加一行 `// New file in the DataAgent derivative ...`
- **删除上游文件**：在提交信息里写清楚删了哪个、为什么。
- `.env`、`scripts/dev/local.env`、`.run/` 已在 `.gitignore` 中，**不要 `git add -f`**。

## 三、代码规范

- Java：Spring 代码风格由 `mvn spotless:apply` 统一，`mvn checkstyle:check` 校验；
  提交信息格式 `类型(模块): 说明`，例如 `feat(agent): 新增 Python 执行节点重试`。
- Python：`ruff` 规则见 `agent-service/pyproject.toml`（`E/F/I/UP/B/ASYNC`，行宽 120）。
  新增节点必须是「一个文件一个节点」，且只通过 `GraphDeps` 访问外部能力——
  `check_boundary.py` 会拦住绕过分层的 import。
- 协议帧格式有任何改动，必须同步改 Java 侧 `SseProtocolAdapter` 和 `test_wire_contract.py`。

## 四、Issue 与 PR

- Bug / 功能建议请直接在本仓库开 Issue，附复现步骤与相关日志。
- 安全漏洞请走 [`SECURITY.md`](./SECURITY.md) 的私下上报渠道，不要开公开 Issue。
- 属于**上游原始实现**的问题（例如 Spring AI 的向量库连接器、Maven 依赖冲突），
  建议同时反馈给上游项目：<https://github.com/spring-ai-alibaba/DataAgent/issues>。

上游项目自身的贡献流程（CLA、`make` 本地 CI 等）不适用于本仓库，请勿混用。

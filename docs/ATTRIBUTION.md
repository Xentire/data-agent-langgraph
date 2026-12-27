# 署名与改造范围（Attribution）

本文件说明本仓库与上游项目的关系、每个目录的代码来源、以及 Apache License 2.0 第 4 条各项义务
在本仓库中的落点。**修改或分发本仓库前请先读这一页。**

---

## 1. 上游项目

| 项 | 值 |
| :--- | :--- |
| 原始项目 | [spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent) |
| 上游主页 | [alibaba/spring-ai-alibaba](https://github.com/alibaba/spring-ai-alibaba) |
| 版权 | Copyright 2024-2026 the original author or authors. |
| 许可 | Apache License 2.0（全文见根目录 [`LICENSE`](../LICENSE)） |
| 上游原始 README | 保留在 [`README-original.md`](../README-original.md) |

本项目是**衍生作品（derivative work）**，不是 fork 后仅改文档的仓库，也不是从零实现：
决策层被整体重写到独立的 Python 服务，Java 侧退化为业务网关，前端重写为 Nuxt 4。

---

## 2. Apache 2.0 第 4 条义务对照

| 条款 | 要求 | 本仓库的做法 |
| :--- | :--- | :--- |
| 4(a) | 分发时附带许可证文本 | 根目录 [`LICENSE`](../LICENSE) 原样保留，未做任何删改（含末尾的 MIT / ali-langengine 子模块声明） |
| 4(b) | 修改过的文件要有醒目改动声明 | 新增文件写入自有版权声明；修改过的上游文件在 `package` / 语句之后加 `Modified by xentire, 2026-11: …` 行；清单见第 4 节 |
| 4(c) | 保留原有版权、署名、免责声明 | 所有上游文件原有的 `Copyright 2024-2026 the original author or authors.` 文件头**未删除、未替换** |
| 4(d) | 上游有 `NOTICE` 则必须保留 | 上游本仓库根目录无 `NOTICE`；本项目新增 [`NOTICE`](../NOTICE)，其中同时声明了上游与三方组件 |

> 说明：`LICENSE` 与 `NOTICE` 是两个文件，作用不同。前者是许可条款全文，后者是「这个产物里包含了谁的代码」，
> 分发时必须一起带上，不能只留其中一个。

---

## 3. 代码来源分布

| 目录 / 路径 | 来源 | 许可 | 说明 |
| :--- | :--- | :--- | :--- |
| `agent-service/` | **本仓库新增** | Apache 2.0（本仓库） | 全新编写：FastAPI + LangGraph 决策层，74 个 `.py` 文件均带 `Copyright 2026 xentire` 头 |
| `data-agent-management/**/agentruntime/` | **本仓库新增** | Apache 2.0（本仓库） | 全新编写 16 个类：`RemoteAgentRuntime`、`SseProtocolAdapter`、7 个能力接口、HMAC 过滤器、反向 LLM 出口 |
| `data-agent-management/` 其余包 | **上游** | Apache 2.0（上游） | `service/`、`connector/`、`mapper/`、`entity/`、`security/` 等基本保持上游实现，仅少量文件被改造（见第 4 节） |
| `data-agent-frontend-nuxt/` | **上游 + 本仓库重构** | Apache 2.0（上游） | 由上游 Nuxt 3 页面迁移到 Nuxt 4 / Vuetify 3 / Pinia，页面与组件按「对话 / 智能体 / 知识 / 系统配置」重组 |
| `docker-file/` | 上游 + 本仓库调整 | Apache 2.0（上游） | 增加 `redis-agent` 与 Python 沙箱相关编排 |
| `deploy/` | **本仓库新增** | Apache 2.0（本仓库） | compose 叠加文件、SSE 专用 nginx、k8s 清单 |
| `scripts/` | **本仓库新增** | Apache 2.0（本仓库） | Windows 一键启动、发布前自检 |
| `docs/refactor/` | **本仓库新增** | Apache 2.0（本仓库） | 边界、协议、上线、排障等重构设计文档 |
| `docs/` 其余 | 上游 | Apache 2.0（上游） | 快速开始、架构、开发者指南等，部分已按重构后的结构修订 |
| `CI/` | 上游 | Apache 2.0（上游） | checkstyle / spotless 规则，未改动 |
| `img/` | 上游 | Apache 2.0（上游） | 上游截图资源 |

---

## 4. 被修改的上游文件清单

新增文件不需要逐个列出（整目录均为新增，见第 3 节）。以下是**上游已有、本次被改造**的文件，
它们都在文件内带有 `Modified by xentire` 声明：

| 文件 | 改动 |
| :--- | :--- |
| `controller/GraphController.java` | SSE 端点改为委托 `RemoteAgentRuntime` + `SseProtocolAdapter`，不再本地跑图 |
| `service/aimodelconfig/ModelConfigOpsService.java` | 模型配置变更后通知 Agent 侧刷新 |
| `service/chat/SessionTitleService.java` | 会话标题改由反向 LLM 出口（`/agent/v1/capabilities/llm/complete`）生成 |
| `config/DataAgentConfiguration.java` | 移除本地图与 LLM 相关 Bean，改为装配 `agentruntime` 组件 |
| `properties/DataAgentProperties.java` | 新增 `agent.runtime.*` 配置项（地址、token、HMAC、超时） |
| `resources/application.yml` | 新增 `agent.runtime` 配置段；`spring.ai.openai` 不再作为模型来源 |
| `pom.xml` | 项目元数据改为本仓库；依赖不变 |
| `.github/workflows/*.yml` | 触发条件改为 `workflow_dispatch`（手动），删除指向上游仓库的 `github.repository` 守卫；新增 `ci.yml` 承担日常门禁 |
| `.github/dependbot.yml` → `dependabot.yml` | 上游文件名拼写错误（GitHub 不读取），改名并补齐 npm / pip / Actions 三个生态 |
| `.github/ISSUE_TEMPLATE/config.yml` | 支持入口指向本仓库 Issues |
| `docs/DEVELOPER_GUIDE*.md` | 克隆地址改为本仓库 |

**被删除的上游文件**：`.github/workflows/live-model-test.yml`。它要求 `live-model`
受保护环境与 `DEEPSEEK` / `DASHSCOPE_API_KEY` 仓库密钥，个人仓库不具备，保留只会是一个
一按就红的按钮。上游的 Maven 全量构建、license-eye、codespell 三套 workflow 保留为手动触发，
本地仍可用 `make verify` / `make licenses-check` / `make lint` 执行。

其余 370+ 个 Java 文件保持上游实现，仅文件头年份与格式化由 spotless 统一，不视为实质改造。

---

## 5. 三方组件许可

| 组件 | 许可 | 义务 |
| :--- | :--- | :--- |
| `spring-ai-alibaba-graph-core`（含 langgraph4j 来源文件，Copyright (c) 2024 bsorrentino） | **MIT** | 保留版权与许可声明；MIT 全文已复制在 `LICENSE` 末尾，**不得删除** |
| `community/openmanus` 的 `tool` 包（含 ali-langengine 来源文件） | Apache 2.0 | 保留声明 |
| Nuxt / Vue / Vuetify / Pinia / ECharts / markdown-it / highlight.js 等 | 各自许可 | 以未修改的 npm 包形式依赖，见 `package.json` 与 lockfile |

> MIT 与 Apache 2.0 都允许闭源商用与再许可，但它们**都要求保留原作者版权声明**。
> 把 MIT 段落从 `LICENSE` 里删掉是最常见的违规方式。

---

## 6. 给后续贡献者的标注规范

1. **新建文件**：写自己的版权头。
   - Python：`# Copyright <year> <your name>` + `# SPDX-License-Identifier: Apache-2.0`
   - Java：沿用仓库统一的 Apache 头（checkstyle 会校验格式），不要改 `the original author or authors.` 这一行
2. **修改上游文件**：原文件头一个字都不要动，在 `package`（Java）或首个 `import`（Python）之后加一行：
   ```java
   // Modified by <name>, <yyyy-MM>: <一句话说明改了什么>
   ```
3. **删除上游文件**：在提交信息里写明删了哪个文件、为什么，避免看起来像"抹掉原作者痕迹"。
4. **不要做的事**：
   - 删除任何 `Copyright ... the original author or authors.` 文件头
   - 把 `LICENSE` 换成 MIT / 私有协议
   - 删除 `LICENSE` 末尾的 langgraph4j MIT 段落
   - 在对外介绍中声称本项目为完全独立自研

---

## 7. 对外介绍时的建议措辞

读这个仓库的人通常只关心一件事：**哪些是上游的、哪些是本仓库新增的**。建议这样表述（也是本仓库 README 的口径）：

> 基于 Apache 2.0 开源的 Spring AI Alibaba DataAgent 二次开发。
> 上游提供 LLM 接入、Spring Boot 骨架、元数据与数据源管理、前端基础页面；
> 本仓库负责将 Agent 决策层从 Java 迁移到独立 Python 服务（FastAPI + LangGraph，17 节点 / 4 阶段 / HITL 确认 / 断点续跑），
> 重构 Java 侧为网关并设计双向鉴权与协议适配层，重写前端为 Nuxt 4，补齐部署与本地一键启动工具链。

这样既准确，又比"完全自研"更经得起追问——上游代码在仓库里可查，隐瞒反而致命。

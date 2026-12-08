# 01 · 业务代码 / Agent 代码边界划分

> 结论先行：**这次重构不是"把 Java 翻译成 Python"，而是把"决策与编排"从"数据与权限"里剥出来。**
> 边界只有一条判据：**谁持有事实（数据、权限、租户、审计），谁就留在 Java；谁做判断（要不要分析、怎么拆步骤、生成什么 SQL、怎么总结），谁搬到 Python。**

## 1. 重构前的真实耦合点

重构前，`data-agent-management` 一个进程里同时装着两类东西：

| 类别 | 典型代码 | 特征 |
| --- | --- | --- |
| 业务 | `AgentController`/`DatasourceController`/`AgentKnowledgeController`/`PromptConfigController` | CRUD、租户、权限、文件、审计，**不依赖 LLM** |
| Agent | `workflow/node/*` 16 个节点、`GraphServiceImpl`、`LlmService`、`AgentVectorStoreService`、`PythonCodeExecutorService` | 依赖 LLM、依赖编排状态、**每次调模型都要重编译重发版** |

它们共享同一个 Spring 容器、同一个数据库连接池、同一个 JVM 堆。后果：

1. **发版耦合**：改一句 planner prompt 要重新打 Jar、重启整个业务网关，租户管理接口一起抖。
2. **资源争抢**：一次 Agent 会话可能占住几秒到几十秒的 reactor 线程 + 大对象（结果集、生成代码），GC 压力和业务接口的 P99 互相污染。
3. **能力错配**：LangGraph 生态（checkpoint、interrupt、subgraph、LangSmith）在 Python 侧是一等公民，在 Java 侧要自己复刻一层 `OverAllState` + `MysqlSaver`，每加一个能力都要写适配。
4. **迭代速度**：算法同学改 prompt / 调图结构，必须懂 Maven 和多模块构建。

所以拆分目标不是"技术栈升级"，而是**把变更频率完全不同的两块代码解耦**。

## 2. 划分判据（可直接复用的四条规则）

写代码前先给每个类打标签，四条规则按顺序判定：

1. **是否直接读写业务库/业务表？** 是 → Java。Agent 侧不持有任何业务数据源的连接串。
2. **是否承担身份与授权（租户、用户、API Key、数据源归属）？** 是 → Java。Agent 侧收到的每个请求都已经是"授权后的事实"，不重复鉴权。
3. **是否是"对模型说什么"和"模型说完做什么"？** 是 → Python。
4. **是否是"结果怎么存、怎么给前端渲染、怎么计费审计"？** 是 → Java。

按这四条，边界如下：

```
┌─────────────────────────── SpringBoot 业务网关（事实层） ───────────────────────────┐
│ 身份/租户/权限      Agent & 数据源 CRUD      知识库/向量检索      报表/结果集落库      │
│ Prompt 配置(DB)     模型配置(DB)             审计/计量            文件与上传            │
│                                                                                      │
│  ┌──────────────────── 转发层（Java 侧唯一的 Agent 相关代码） ──────────────────────┐  │
│  │ GraphController(路径/参数不变) → RemoteAgentRuntime → SseProtocolAdapter         │  │
│  └──────────────────────────────────────────────────────────────────────────────────┘  │
│                                                                                      │
│  ┌──────────────────── 内部能力 API /internal/agent/v1/**（HMAC 鉴权） ──────────────┐  │
│  │ context / schema.recall / knowledge.recall / sql.execute / python.execute /        │  │
│  │ prompt.render / usage                                                             │  │
│  └──────────────────────────────────────────────────────────────────────────────────┘  │
└───────────────────────────────────────┬──────────────────────────────────────────────┘
                                        │  ① 下行：run 请求（SSE 流式回传）
                                        │  ② 上行：工具/能力回调（同步 HTTP，带签名）
                                        │  ③ 反向：Java 需要推理时回调 Agent 的 LLM 出口
┌───────────────────────────────────────▼──────────────────────────────────────────────┐
│                    FastAPI + LangGraph Agent 服务（决策层）                           │
│  StateGraph 编排 · Plan-and-Execute · HITL interrupt/resume · RedisCheckpointer       │
│  Prompt 组装 · LLM 调用 · 事件协议生成 · 取消/超时/重试 · 节点级 trace                 │
│  ✗ 不连业务库  ✗ 不做鉴权  ✗ 不落业务数据  ✗ 不管租户                                │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## 3. 归属清单（逐项拍板，避免"再讨论一下"）

| 能力 | 归属 | 理由 / 落地方式 |
| --- | --- | --- |
| 用户/租户/角色鉴权 | Java | 已有 `WebFluxSecurityConfiguration`，Agent 侧零改动 |
| Agent 元数据（名称、API Key、绑定数据源） | Java | `agent` 表，Agent 侧只读缓存 |
| 数据源连接池、方言、只读校验 | Java | `DatabaseUtil` / `Accessor`。**Agent 永不持有 JDBC URL** |
| Schema 召回、语义模型、表关系 | Java | 复用 `AgentVectorStoreService` / `AgentKnowledgeMapper`，向量库不迁移 |
| 知识库文档召回（RAG） | Java | 同上，仅把 topK 文档文本回传给 Agent |
| SQL 执行 | Java | `POST /internal/agent/v1/sql/execute`，Java 内做行数上限、超时、只读、审计 |
| Python 沙箱执行 | Java | 复用现有 SAA Sandbox（Docker 依赖已在 Java 侧），Agent 只提交代码与 stdin |
| Prompt 模板与"自动优化配置" | Java（存储）/ Python（组装） | 模板文本来自 `user_prompt_config`；变量填充与最终 prompt 在 Python |
| LLM 凭证与模型路由 | Java 下发 / Python 使用 | 单一来源在 `model_config` 表；通过内网 HMAC 通道下发，不落日志 |
| 图结构、节点拆分、重试策略 | Python | 本次重构的核心产出 |
| 会话 checkpoint | Python（Redis） | 属于"编排中间态"，不是业务数据，不进业务库 |
| 多轮对话上下文（用户问题+计划摘要） | Python | 原 `MultiTurnContextManager` 语义下沉，按 conversationId 存 Redis |
| 最终报告/结果集落库 | Java | Python 只产出内容，由网关决定存哪张表、给谁看 |
| 计量与 trace | 双侧 | Python 上报节点级 token/耗时，Java 汇总出账 |

## 4. 为什么不让 Python 直连业务库（最容易被挑战的点）

"Agent 侧直接连 MySQL 不是更快吗？" 三个理由否掉：

1. **权限会分裂成两套**：Java 侧按租户过滤数据源，Python 侧如果自己解析 `agentId → datasource`，等于把授权逻辑抄了第二份，迟早不一致（越权事故的经典来源）。
2. **只读约束会失守**：生成 SQL 先过 Python 再落库，意味着"只读校验/行数上限/超时"要在 Python 再实现一遍；而 Java 侧 `Accessor` 已经是唯一执行入口，审计日志也只能在那里闭环。
3. **数据源演进会被拖死**：现在支持 MySQL/PG/Dameng/Gpdb + 动态数据源，每加一种都要改 Agent 侧驱动。走能力 API，Java 加一种方言，Python 零改动。

代价是每次工具调用多一跳内网 RTT（同可用区 ~0.5–2ms），而一次会话里 schema/知识召回各 1 次、SQL 执行 N 次（N 一般 < 5），相对 LLM 的几百毫秒到几秒完全可忽略。**用 0.5ms 换掉一整类越权风险，这笔账很划算。**

## 5. 反向约束：Python 侧禁止清单

写进 CI lint（`agent-service/scripts/check_boundary.py`，`ruff` 之外的第二道闸）。现在它守两类东西：

**数据边界**

- 禁止 `import sqlalchemy` / `pymysql` / `psycopg` / `requests`（同步阻塞）。
- `redis` 只允许出现在 `app/repository/` 下的三个文件：`checkpoint_repository.py`（编排态）、
  `memory_repository.py`（会话记忆）、`idempotency_repository.py`（请求级幂等窗口），禁止用于业务数据。
  幂等键只在 Redis 里活 60 秒，不是业务状态，所以放在这里也不破坏边界。
- 禁止出现 `tenant`/`permission`/`role` 判定逻辑：Python 侧只能**透传** `tenant_id`，不得据此过滤数据。
- 禁止写业务表（无 ORM models 目录）。
- 禁止在 Python 侧拼接"最终落库"逻辑。

**分层边界**（规则表写在脚本的 `LAYER_RULES` 里）

```
api  ->  service  ->  repository  ->  domain        graph  ->  domain
```

- `app/graph/nodes/` 与 `app/graph/edges/` 禁止依赖 `app.repository` / `app.service` / `app.api`：
  节点只能通过 `GraphDeps` 暴露的方法访问外部，不能自己去 import 一个仓库。
- `app/core/container.py` 是唯一例外（它的职责就是组装所有层），写死在白名单里。

这条规则不是洁癖：如果允许节点直接 import 仓库，那么"节点能做什么"就不再是一份可枚举的清单，
审核边界时得把每个节点翻一遍。收口到 `GraphDeps` 之后，清单就是它的七个属性。

## 6. 与前端的关系：一行代码都不改

前端 `app/services/graph/index.ts` 写死了三件事，这三件事就是不可动摇的契约：

1. `GET /api/stream/search?agentId&conversationId&threadId&query&humanFeedback&rejectedPlan&nl2sqlOnly&humanFeedbackContent`（`EventSource`，只能 GET，不能带自定义 header）
2. `data:` 里是 `GraphNodeResponse` JSON
3. 命名事件 `complete` / `error`；`HUMAN_FEEDBACK_REQUIRED` 走**默认事件**（`eventType` 字段区分）

因此：**协议翻译必须发生在 Java 网关**，Python 侧可以有自己的更干净的事件模型，由 `SseProtocolAdapter` 做映射。详见 [02-protocol.md](./02-protocol.md)。

## 7. 代码归属地图（重构后）

```
DataAgent/
├── data-agent-management/                  # 业务网关（Java；Agent 相关代码只剩 agentruntime 包）
│   └── src/main/java/.../agentruntime/
│       ├── RemoteAgentRuntime.java         # WebClient 调 Python，SSE 解析（唯一执行入口）
│       ├── SseProtocolAdapter.java         # Python 事件 → GraphNodeResponse 映射
│       ├── AgentRunContext.java            # 一次 run 的入参（threadId = conversationId）
│       ├── AgentThreadRegistry.java        # conversationId → threadId（停止按钮用）
│       ├── capability/                     # 能力门面（复用既有 Service）+ SqlGuard + SchemaTextBuilder
│       ├── llm/                            # 反向出口：Java 要 LLM 时回调 Python
│       └── internal/InternalAgentController.java   # /internal/agent/v1/**
├── agent-service/                          # Agent 服务（Python，全新）
└── deploy/                                 # compose / k8s / nginx
```

**业务代码改动面**：`GraphController` 的依赖从 `GraphService` 换成 `RemoteAgentRuntime`（URL、参数、
SSE 过滤、stop 逻辑保持原样）；`SessionTitleService` 的 LLM 调用换成 `LlmCapabilityClient`；
`ChatSessionServiceImpl` 移除对 `ChatMemory` 的清理调用。其余 Service / Mapper / Entity 零改动。

**被删掉的 Java 代码**（约 60 个文件）：`workflow/`、`service/{graph,nl2sql,llm,mcp,langfuse}`、
`prompt/`、`resources/prompts/`、只服务图执行的 8 个 util、节点切面、MCP/Langfuse 配置，
以及灰度期的 `AgentRuntimeRouter` / `LegacyGraphRuntime` / `GrayRouter` / `AgentRunStickyStore`。
删除清单与判据见 [README](./README.md#被删掉的-java-代码约-60-个文件)。


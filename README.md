# DataAgent

> 基于 [spring-ai-alibaba-data-agent](https://github.com/alibaba/spring-ai-alibaba) 二次深度改造的智能数据 Agent 平台

把「决策」从「事实」里剥出来：**Java 只持有权限、租户、元数据、数据源与执行权，Python 负责意图、计划、SQL 生成、代码分析与总结。**
前端契约保持不变，所有兼容成本压在一个类里。

<sub>JDK 17 · Python 3.11 · Node 20+ · Nuxt 4 · LangGraph · Spring Boot 3.4</sub>

---

## 项目说明

- **本仓库**：<https://github.com/xentire/data-agent-langgraph>
- **原版来源**：[spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent)（原版 README 保留为 [`README-original.md`](./README-original.md)）
- **许可**：Apache License 2.0。本项目是衍生作品，上游版权声明与三方许可（含 langgraph4j 的 MIT 段落）全部保留，
  逐目录来源与「哪些是上游、哪些是本仓库新增」见 [`docs/ATTRIBUTION.md`](./docs/ATTRIBUTION.md)
- **一句话差异**：原版是一体化的 Spring Boot 应用（图、LLM、prompt、SSE 全在 Java 里）；
  本版把决策层整体迁移到独立的 `agent-service`（FastAPI + LangGraph），Java 退化为业务网关，
  两边通过**两条方向相反的 HTTP 通道**交换「事实」与「推理」。

```
浏览器 ──(冻结的 SSE 契约)──> SpringBoot 网关 ──(agent-wire/1)──> agent-service
                                   ▲                                  │
                                   └──── 7 个能力接口（HMAC 签名）─────┘
```

### 改造内容

| 方向 | 原版 | 本版 |
| :--- | :--- | :--- |
| **Agent 调度逻辑** | Java 内 `StateGraph` + 16 个节点 + 11 个 dispatcher | Python `LangGraph`：**17 个节点 / 4 个阶段 / 4 条自愈环**，条件边显式声明，可 `draw_mermaid()` 出图评审 |
| **后端接口** | Java 自己跑图、自己调 LLM、自己出 SSE | Java 只做网关：新增 `/internal/agent/v1/**` **7 个能力接口**（HMAC 鉴权），`SseProtocolAdapter` 是协议唯一翻译点，A 层（前端）契约零改动 |
| **前端页面** | Nuxt 3 页面 + 松散组件 | **Nuxt 4 SPA + Vuetify 3 + Pinia**，页面按「对话 / 智能体 / 知识 / 系统配置」重组；新增流式报告、工作流时间线、结果集表格、ECharts 渲染器等独立组件 |
| **向量库适配** | Spring AI 向量库直连 | 默认 `simple` 内存版开箱即用，`--spring.profiles.active=milvus / elasticsearch` 切换；元数据召回 + 混合检索策略收敛到网关，Agent 侧只拿拼好的 DDL 文本 |
| **MCP 旁路** | `McpServerService` + `/nl2sql` 工具回调 | **已下线收敛**：与主链路重复，工具解析与多轮记忆改由 Agent 侧自管（见「已知限制」） |
| **部署形态** | 单进程 | `agent-service` 是独立部署单元：独立扩缩容、独立回滚；`deploy/` 提供 compose 叠加文件、SSE 专用 nginx 配置、k8s 清单 |

### 新增能力

| 能力 | 说明 |
| :--- | :--- |
| **四阶段编排** | 理解（意图 → 证据 → 查询增强 → Schema 召回 → 表关系 → 可行性）→ 计划（planner → 校验）→ 确认（HITL）→ 执行（SQL / Python 分步 + 报告） |
| **计划确认（HITL）** | 用 `interrupt()` + `Command(resume=)` 实现挂起/恢复；用户拒绝计划会回到 planner 重新规划，而不是直接失败 |
| **`agent-wire/1` 协议** | 自定义事件帧：`seq` 递增、15s 心跳、显式终止帧与 error 帧；token 走 custom stream 自发布，避免子调用 token 重复渲染 |
| **断点续跑** | `RedisCheckpointer` 持久化每一步状态；会话可跨进程恢复，"停止"按钮通过 `conversationId → threadId` 注册表精确取消 |
| **双向鉴权** | 入站用 service token（Java → Agent），出站用 **HMAC 签名**（Agent → Java）；两套凭据分离，配反只在调用时暴露 |
| **执行权收口** | `SqlGuard` 只在 Java：只读校验、单语句限制、列级脱敏（`AGENT_CAPABILITY_MASK_COLUMNS`）；模型说什么都不影响"只能 SELECT" |
| **反向 LLM 出口** | Java 需要推理时（如生成会话标题）回调 `/agent/v1/capabilities/llm/complete`，模型配置单一来源为 `model_config` 表 |
| **结果集分层裁剪** | checkpoint 里只留前 50 行（喂前端）与前 200 行（喂下游计算），状态体积不随数据量膨胀 |
| **并发与背压** | 进程内 run 上限 `AGENT_MAX_CONCURRENT_RUNS=64`，超出直接 `429 TOO_MANY_RUNS`，不排队堆积 |
| **分层边界守卫** | `agent-service/scripts/check_boundary.py` 在 CI 强制单向依赖 `api → service → repository → domain`，节点只能看见 `GraphDeps` |
| **本地一键启动** | `scripts/dev/start-all.ps1` 三个窗口拉起 8090 / 8065 / 3000，自动做端口占用检查与密钥注入 |

---

## 模块结构

```
DataAgent/
├── agent-service/                  # 决策层：FastAPI + LangGraph（不连业务库、不判权限、不落业务数据）
│   ├── app/api/                    #   路由层（≈ Controller）：参数校验 + HTTP 语义
│   ├── app/service/                #   业务层（≈ Service）：run 生命周期、SSE 队列、事件装配
│   ├── app/repository/             #   数据访问层（≈ Repository）：网关回调 / LLM / checkpoint / 记忆
│   ├── app/domain/                 #   领域模型：plan / wire / gateway / llm（不依赖上层）
│   ├── app/graph/                  #   编排：build.py 装配、edges/ 条件边、nodes/ 一个节点一个文件
│   ├── app/core/                   #   配置、日志、鉴权、依赖装配
│   ├── scripts/check_boundary.py   #   边界与分层守卫（CI 必过）
│   └── tests/                      #   90 个用例，含 interrupt → resume 真实链路
├── data-agent-management/          # 业务网关：Spring Boot 3.4（权限/租户/元数据/数据源/SQL 与沙箱执行）
│   └── src/main/java/.../agentruntime/   # 唯一与 Agent 相关的包
│       ├── RemoteAgentRuntime.java       #   WebClient 调 Python（唯一执行入口）
│       ├── SseProtocolAdapter.java       #   agent-wire/1 → 前端事件（唯一翻译点）
│       ├── capability/                   #   7 个能力接口 + SchemaTextBuilder + SqlGuard
│       ├── internal/                     #   /internal/agent/v1/**（HMAC 过滤器）
│       └── llm/                          #   反向出口：Java 要 LLM 时回调 Python
├── data-agent-frontend-nuxt/       # 前端：Nuxt 4 SPA + Vuetify 3 + Pinia（/api/** 反代 8065）
├── docker-file/                    # 基础 compose、模拟数据源 SQL、nginx（已配 SSE 关闭缓冲）
├── deploy/                         # compose 叠加文件 / SSE nginx / k8s 清单
├── docs/                           # 快速开始、架构、开发者指南 + refactor/（边界/协议/上线/排障）
└── scripts/dev/                    # Windows 一键启动脚本与测试问题集
```

### 进程与端口

| 进程 | 端口 | 必需 | 职责 |
| :--- | :--- | :---: | :--- |
| `frontend`（Nuxt） | 3000 | 是 | 前端；`/api/**` 反代到 8065 |
| `backend`（Spring Boot） | 8065 | 是 | 业务网关：权限、租户、元数据、数据源、SQL 与沙箱执行 |
| `agent-service`（FastAPI） | 8090 | 是 | 决策层：意图、知识、计划、SQL 生成、代码分析、总结 |
| `mysql` | 3306 | 是 | **业务库**（智能体 / 知识 / 报表），不是被分析的数据 |
| `redis-agent` | 6379 | 是 | LangGraph checkpoint + 多轮上下文，**必须 redis-stack** |
| `mysql-data` / `postgres-data` | 内部 | 推荐 | **被分析的模拟数据源**（电商库 / 人口库） |

两条调用方向（排障时记住这两条能省一半时间）：

```
浏览器  --GET /api/stream/search------------------> Java
Java    --POST /agent/v1/runs---------------------> Python     # 取决策
Python  --POST /internal/agent/v1/**--------------> Java       # 取事实：schema / 知识 / SQL / 沙箱
Java    --POST /agent/v1/capabilities/llm/complete> Python     # 取推理：如会话标题
```

---

## 环境依赖

| 依赖 | 版本 | 用途 |
| :--- | :--- | :--- |
| JDK | 17+ | 网关（`data-agent-management`） |
| Maven | 3.9+（可直接用 `./mvnw`） | 构建 |
| Python | **3.11+** | 决策层（`pyproject.toml` 要求 `>=3.11`） |
| Node.js | 20.19+ / 22 LTS 推荐 | 前端（Nuxt 4） |
| pnpm | 9+ | 前端包管理 |
| MySQL | 8.0 | 业务库；也可作为被分析的模拟数据源 |
| Redis Stack | 7.4（`redis/redis-stack-server`） | checkpoint 依赖 RedisJSON + RediSearch；**官方 `redis:7` 会报 `unknown command 'JSON.SET'`** |
| Docker | 24+ | Python 沙箱、模拟数据源；Windows 本地跑 Python 节点需要 |
| 向量库 | Milvus / Elasticsearch（可选） | 默认 `simple` 内存版；生产建议外部向量库 |
| 大模型 | 任意 OpenAI 兼容接口 | Qwen / DeepSeek / Ollama（本地）均可，**在管理端「模型配置」里激活后有唯一生效点** |

---

## 本地启动

### 1. 环境准备

复制环境变量模板，配置密钥、数据库地址（**`.env` 已在 `.gitignore` 中，不要提交真实密钥**）：

```bash
cd agent-service
cp .env.example .env
# 编辑 .env 填入你的密钥，不要直接提交 .env
```

`agent-service/.env` 最少要改这几项：

| 变量 | 说明 |
| :--- | :--- |
| `AGENT_GATEWAY_BASE_URL` | Java 地址，本地 `http://localhost:8065`，容器内 `http://backend:8065` |
| `AGENT_GATEWAY_SERVICE_TOKEN` | **入站**令牌，须与 Java `agent.runtime.service-token` 一致 |
| `AGENT_GATEWAY_HMAC_SECRET` | **出站**签名密钥，须与 Java `agent.runtime.hmac-secret` 一致 |
| `AGENT_CHECKPOINT_BACKEND` | `redis` 或 `memory`（本地无 redis-stack 时用 `memory`，但重启即丢） |
| `AGENT_REDIS_URL` | 默认 `redis://localhost:6379/0` |

> 入站 token 与出站 HMAC 是**两套凭据**，不要配反；配错不会在启动时报错，只在真正调用时返回 401 / 签名失败。

### 2. 启动基础设施

```bash
# 业务库 + 两个模拟数据源
cd docker-file
docker compose up -d mysql mysql-data postgres-data

# checkpoint 用的 Redis（必须 redis-stack）
docker run -d --name redis-agent -p 6379:6379 redis/redis-stack-server:7.4.0-v1
```

### 3. 启动决策层（建议先起，Java 启动时会探活）

```bash
cd agent-service
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8090
```

### 4. 启动网关

```bash
# macOS / Linux
DATA_AGENT_DATASOURCE_SQL_INIT=always \
AGENT_RUNTIME_BASE_URL=http://localhost:8090 \
AGENT_RUNTIME_SERVICE_TOKEN=dev-service-token \
AGENT_RUNTIME_HMAC_SECRET=dev-hmac-secret \
  ./mvnw -pl data-agent-management spring-boot:run
```

```powershell
# Windows PowerShell
$env:DATA_AGENT_DATASOURCE_SQL_INIT="always"
$env:AGENT_RUNTIME_BASE_URL="http://localhost:8090"
$env:AGENT_RUNTIME_SERVICE_TOKEN="dev-service-token"
$env:AGENT_RUNTIME_HMAC_SECRET="dev-hmac-secret"
.\mvnw.cmd -pl data-agent-management spring-boot:run
```

`spring.sql.init` 默认是 `never`，首次启动必须显式设 `always`，才会自动建表并导入示例智能体、业务知识与语义模型。

### 5. 启动前端

```bash
cd data-agent-frontend-nuxt
pnpm install
pnpm dev        # http://localhost:3000
```

> 前端把 `/api/**` 写死反代到 `http://localhost:8065`，所以后端端口不能改。

### 一键启动（Windows）

```powershell
# 1) 在 scripts/dev 下新建 local.env（已被 git 忽略），写一行：
#    MYSQL_ROOT_PASSWORD=你的root密码
# 2) 运行：
.\scripts\dev\start-all.ps1
```

脚本会做端口占用检查，然后依次打开 `agent :8090`、`backend :8065`、`frontend :3000` 三个窗口。

### Docker 全量启动

```bash
cd docker-file
export AI_DASHSCOPE_API_KEY=sk-xxxxxx
docker compose -f docker-compose.yml -f ../deploy/docker-compose.agent.yml up -d
```

第二个 `-f` 是叠加文件：追加 `agent-service` + `redis-agent`，并把 `AGENT_RUNTIME_*` 注入 `backend`。
访问 `http://localhost:3000`。

### ⚠️ 首次使用必须先做的一件事

启动后进入管理端 →「模型配置」→ 新增并**激活**一个 CHAT 模型（base-url / api-key / model）。

Java 侧不再从 `spring.ai.openai.*` 读模型，`model_config` 表是唯一来源（`ActiveModelSpecProvider`）。
没激活时的现象是：Agent 返回 `MODEL_NOT_CONFIGURED`，分析直接失败，会话标题退回"首句话截断"。

---

## 验证清单

按顺序打勾，每步失败都能定位到具体环节：

```bash
# 1. Agent 服务活没活（不查依赖，Redis 抖动不会误杀）
curl http://localhost:8090/healthz

# 2. 依赖通不通（会探 Redis 与 Java）
curl http://localhost:8090/readyz

# 3. 路由是否注册完整（看 openapi，不要信 app.routes 的惰性显示）
curl http://localhost:8090/openapi.json | jq 'keys(.paths)'
# 期望：/agent/v1/runs、/agent/v1/runs/{thread_id}/{resume,cancel,state}、
#       /agent/v1/capabilities/llm/complete、/healthz、/readyz、/metrics

# 4. 能力接口鉴权生效（应返回 401/403）
curl -i -X POST http://localhost:8065/internal/agent/v1/context \
  -H 'Content-Type: application/json' -d '{"agentId":"1"}'

# 5. 后端 OpenAPI
curl http://localhost:8065/v3/api-docs

# 6. 前端
open http://localhost:3000
```

冒烟一次完整分析：选择示例「电商订单分析智能体」→ 提问「上个月 GMV 是多少」→ 应看到计划卡片、逐节点时间线与流式报告。

不用前端也能直接压决策层：

```bash
curl -N -X POST http://localhost:8090/agent/v1/runs \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "query":"统计近三年各品类销售额","humanReview":true}'

# 看到 event: human.required 后，用返回的 threadId 恢复
curl -N -X POST http://localhost:8090/agent/v1/runs/<threadId>/resume \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "resume":{"approved":true,"content":""}}'
```

---

## 关键设计（改代码前先读）

1. **HITL 用 `interrupt()` + `Command(resume=)`**，不是 `interrupt_before`。
   暂停点是节点内的一个值，恢复时直接成为返回值，跨语言实现不会踩 checkpoint 内部结构。
2. **token 用 custom stream 自发布**（`get_stream_writer`），不用 `stream_mode="messages"`。
   后者会把子调用里的 LLM token 也吐出来，导致前端重复渲染。
3. **单 worker**。取消依赖进程内会话表；横向扩展用多副本 + 会话粘性，不要随手加 `--workers`。
4. **结果集不进 checkpoint**。状态里只留前 50 行（前端）与前 200 行（下游计算）。
5. **节点只见 `GraphDeps`**。想加能力必须先在 `GraphDeps` 开口子，不允许在节点里直接 `import` 仓库——
   这条约束让"节点能做什么"始终是一份可枚举的清单。
6. **环是刻意的**（计划修复、SQL 重试、Python 重试、executor 回边），所以 `recursion_limit = 60` 是硬上限，
   没有它一个 bug 就是无界循环。
7. **三条不可让步的红线**：A 层协议不变（前端不改）、Agent 不持有事实（无 JDBC / 无鉴权）、
   执行权归持有凭证的一方（`SqlGuard` 只在 Java）。

---

## 质量门禁

```bash
# 后端（Java）
./mvnw -pl data-agent-management test      # 当前基线 1289 passed

# 决策层（Python）
cd agent-service
pytest -q                                  # 90 passed
ruff check app tests                       # 静态检查
python scripts/check_boundary.py           # 边界 + 分层守卫（66 文件，CI 必过）

# 前端（Nuxt）
cd ../data-agent-frontend-nuxt
pnpm test:unit                             # 17 passed（6 个测试文件）

# 发布前自检（回到仓库根目录；推送/打 tag 前跑一次）
cd ..
python scripts/prepub_check.py             # 许可证文件 + 明文密钥 + 本机绝对路径
```

| 用例 | 覆盖什么 |
| :--- | :--- |
| `test_plan_validate.py` | 计划校验规则（纯函数，不需要模型） |
| `test_wire_contract.py` | 事件帧格式——**这是 Java `SseProtocolAdapter` 的输入契约，改它必须同步改 Java** |
| `test_graph_hitl.py` | 真跑一次图：挂起 → `Command(resume=)` → 出报告，含"拒绝计划 → 回到 planner"分支 |
| `test_service_stream.py` | SSE 队列终止语义、心跳、seq 递增、空答案兜底 |
| `test_repository_base.py` | 重试策略与熔断（不重试 / 退避 / 半开） |

---

## 部署

`agent-service` 是独立部署单元（独立扩缩容、独立回滚），但依赖一份 Redis 与注入到 `backend` 的地址配置：

| 文件 | 用途 |
| :--- | :--- |
| `deploy/docker-compose.agent.yml` | 叠加 `agent-service` + `redis-agent`，并覆盖 `backend` 环境变量 |
| `deploy/nginx-agent.conf` | SSE 专用：关缓冲 / 关缓存 / 关压缩 / 24h 读超时；`/healthz`、`/metrics` 仅集群内可访问；`/internal/**` 直接拒绝 |
| `deploy/k8s/agent-deployment.yaml`、`config.yaml` | k8s 部署与配置 |

Agent 侧不设 `enabled` / `mode` / 灰度比例开关：Java 已经没有第二套实现，
开关的唯一实际作用就是让人误配之后服务整体不可用。

---

## 文档导航

| 文档 | 内容 |
| :--- | :--- |
| [快速开始](docs/QUICK_START.md) | 环境要求、数据库导入、基础配置、系统初体验 |
| [架构设计](docs/ARCHITECTURE.md) | 系统分层、工作流设计与核心模块时序（**原版架构**，重构后的边界见 `docs/refactor/`） |
| [开发者指南](docs/DEVELOPER_GUIDE.md) | 开发环境、配置手册、代码规范、扩展开发（向量库 / 模型） |
| [高级功能](docs/ADVANCED_FEATURES.md) | MCP 服务器、自定义混合检索、SAA Python 沙盒与动态依赖 |
| [知识配置最佳实践](docs/KNOWLEDGE_USAGE.md) | 语义模型、业务知识、智能体知识的区别与用法 |
| [重构索引](docs/refactor/README.md) | **强烈建议先读**：边界怎么划、协议怎么定、怎么上线、怎么排障 |
| [启动 Runbook](docs/refactor/06-runbook.md) | 端口全景、要导入哪些数据、要配什么、验证清单、8 个常见坑 |
| [边界与协议](docs/refactor/01-boundary.md) / [02-protocol.md](docs/refactor/02-protocol.md) | 7 个能力接口的判定依据；三层协议与事件映射表 |
| [agent-service 说明](agent-service/README.md) | 决策层的目录约定、本地运行方式与关键设计 |
| [署名与改造范围](docs/ATTRIBUTION.md) | **衍生作品必读**：逐目录来源、被改造文件清单、Apache 2.0 §4 义务落点 |

---

## 已知限制

| 现象 | 原因 / 处理 |
| :--- | :--- |
| 未激活 CHAT 模型时分析直接失败（`MODEL_NOT_CONFIGURED`） | 配置问题不是代码问题，见「首次使用必须先做的一件事」 |
| Windows 本地跑 Python 分析节点失败 | 沙箱默认走 Unix socket（`docker-host`），需要 WSL 或 Docker Desktop 的暴露配置 |
| 直接访问 `/nl2sql` 返回 404 | MCP 旁路已下线；前端 `nuxt.config.ts` 仍留着反代规则（无害） |
| 删除会话后立刻重问，Agent 可能还记得上一轮 | 会话态在 Agent 侧按 TTL（默认 24h）过期，不随业务库软删同步清理 |
| Langfuse 面板无数据 | Java 侧节点追踪已删除，追踪应在 Python 侧接入（谁执行谁上报） |
| 多副本部署后"停止"按钮失效 | 取消依赖进程内会话表，需要会话粘性（`conversationId` 哈希 / sticky session） |
| `redis:7` 报 `unknown command 'JSON.SET'` | checkpoint 需要 RedisJSON + RediSearch，必须 `redis/redis-stack-server` |

---

## 贡献与许可

- 贡献前请阅读 [CONTRIBUTING-zh.md](./CONTRIBUTING-zh.md)（或 [English](./CONTRIBUTING-en.md)）；
  提交前至少跑通 `pytest -q`、`ruff check`、`check_boundary.py`。

### 开源许可与署名

本项目是 **[spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent)**（上游主页
[alibaba/spring-ai-alibaba](https://github.com/alibaba/spring-ai-alibaba)）的**衍生作品**，
整体遵循 **Apache License 2.0**。上游代码的版权声明一处都没有删：

| 项 | 位置 |
| :--- | :--- |
| 许可证全文（含 langgraph4j 的 MIT 段落） | [`LICENSE`](./LICENSE)，原样保留、未改动 |
| 衍生关系与三方组件声明 | [`NOTICE`](./NOTICE) |
| 逐目录来源、被改造文件清单、标注规范 | [`docs/ATTRIBUTION.md`](./docs/ATTRIBUTION.md) |
| 上游原始 README | [`README-original.md`](./README-original.md) |

**上游提供的能力**：Spring AI Alibaba 的 LLM 接入与多模型适配、Spring Boot 骨架、元数据 / 数据源 / 语义模型管理、
向量库连接器（Milvus / Elasticsearch）、前端基础页面与富文本渲染、checkstyle / spotless 工程约束。

**本次改造的部分**：`agent-service/`（新增的 FastAPI + LangGraph 决策层，17 节点 / 4 阶段 / HITL 确认 / 断点续跑）、
`data-agent-management/**/agentruntime/`（新增网关包：`RemoteAgentRuntime`、`SseProtocolAdapter`、
7 个能力接口、HMAC 双向鉴权、反向 LLM 出口）、前端迁移到 Nuxt 4 + Vuetify 3 + Pinia 的页面重组、
`deploy/` 与 `scripts/dev/` 部署工具链、`docs/refactor/` 设计文档。
逐文件清单见 [`docs/ATTRIBUTION.md`](./docs/ATTRIBUTION.md) 第 3、4 节。

**三方组件**：`spring-ai-alibaba-graph-core` 中源自
[langgraph4j](https://github.com/bsorrentino/langgraph4j) 的文件为 **MIT**（Copyright (c) 2024 bsorrentino，
声明已完整复制在 `LICENSE` 末尾）；`community/openmanus` 中源自
[ali-langengine](https://github.com/AIDC-AI/ali-langengine) 的文件为 Apache 2.0。这两段声明**都不得删除**。

**义务对照**（Apache 2.0 §4）：4(a) 分发时附带 `LICENSE`；4(b) 修改过的文件带
`Modified by xentire, 2026-11: …` 声明；4(c) 保留原有版权与免责声明；4(d) 附带 `NOTICE`。逐条落点见
[`docs/ATTRIBUTION.md`](./docs/ATTRIBUTION.md) 第 2 节。

> **商标声明**：「Spring AI Alibaba」「Alibaba」「Spring」为其各自所有者的商标，本项目仅在描述代码来源时使用，
> 不代表 Alibaba 或 Spring AI Alibaba 团队的认可、赞助或关联。Maven 坐标（`com.alibaba.cloud.ai.*`）
> 沿用上游命名是为了保持与上游依赖、MyBatis 命名空间和包路径的兼容，**不表示本项目由 Alibaba 发布**。

### 分发与二次使用

Apache 2.0 允许复制、修改、再许可、商用与闭源分发。如果你要基于本仓库再做一个衍生版本，只需保留
`LICENSE`、`NOTICE`，并像本仓库一样在改动过的文件里标注改动即可，无需开源你的修改。


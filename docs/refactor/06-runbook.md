# 启动 Runbook

从零把项目跑起来要做什么。**先说结论**：Java 与 Agent 服务都必须启动，
两者是"业务后端 + 决策引擎"的关系，缺一个都无法完成一次分析 —— Java 侧已经没有第二套 Agent 实现可以兜底。

---

## 0. 端口与进程全景

| 进程 | 端口 | 必需 | 说明 |
| --- | --- | --- | --- |
| `frontend` (Nuxt) | 3000 | 是 | 前端，`/api/**` 代理到 8065 |
| `backend` (SpringBoot) | 8065 | 是 | **业务网关**：权限/租户/元数据/数据源/SQL 与沙箱执行 |
| `agent-service` (FastAPI) | 8090 | 是 | **决策层**：意图、知识、计划、SQL 生成、代码分析、总结 |
| `mysql` | 3306 | 是 | **业务库**（存智能体/知识/报表），不是被分析的数据 |
| `redis-agent` | 6379 | 是 | LangGraph checkpoint + 多轮上下文，**必须 redis-stack** |
| `mysql-data` | 3306(内部) | 推荐 | **被分析的模拟数据源**（电商库） |
| `postgres-data` | 5432(内部) | 推荐 | **被分析的模拟数据源**（人口库） |

调用方向（记熟这两条，排障时能省一半时间）：

```
浏览器 --GET /api/stream/search--> Java --POST /agent/v1/runs--> Python
Python --POST /internal/agent/v1/**--> Java      # 取事实：schema / 知识 / SQL / 沙箱
Java   --POST /agent/v1/capabilities/llm/complete--> Python   # 取推理：如会话标题
```

---

## 1. 需要导入的数据

三份数据，全都自动化，不需要手工执行 SQL。

### 1.1 业务库（Java 自己初始化）

由 Spring 的 `spring.sql.init` 在启动时执行：

- `data-agent-management/src/main/resources/sql/schema.sql`（16KB，建表）
- `data-agent-management/src/main/resources/sql/data.sql`（11KB，示例数据）

**前提是开关打开**：`DATA_AGENT_DATASOURCE_SQL_INIT=always`（`docker-compose.yml` 里已设；本地跑默认是 `never`，必须自己加）。建库名由 `DATA_AGENT_DATASOURCE_URL` 决定，compose 里是 `nl2sql_db`，`application.yml` 默认值是 `saa_data_agent`——两者不一致时以环境变量为准。

导入内容：4 个示例智能体（电商订单/销售/财务/库存）、业务知识（GMV、复购率、客单价等口径说明）、语义模型等。

> 注意 `business_knowledge` 的 `embedding_status` 初始是 `PENDING`，向量化要在 UI 里触发或等后台任务，没向量化前知识召回是空的。

### 1.2 被分析的模拟数据源（Docker 自动挂载）

- MySQL：`docker-file/config/mysql/product_db.sql` → 挂到 `mysql-data` 的 `/docker-entrypoint-initdb.d`
- PostgreSQL：`docker-file/config/postgres/china_population_db.sql` → 挂到 `postgres-data`

这两个是**供 Agent 查询的业务数据**，与 1.1 的业务库不是一回事。不想要可以注释掉对应 service，但那样就没有可分析的数据。

> 关键区别：数据源的**元数据**（表/列/外键）由 Java 侧"初始化数据源"动作抽取进向量库，
> Agent 只通过 `recallSchema` 拿拼好的 DDL 文本，**从不直连这两个库**。

### 1.3 Redis（无需导入）

checkpoint 由 LangGraph 运行时写入。唯一硬要求：**镜像必须是 `redis/redis-stack-server`**，因为 `AsyncRedisSaver` 依赖 RedisJSON + RediSearch，用官方 `redis:7` 会在第一次写入时报 `unknown command 'JSON.SET'`。

本地不想起 Redis：把 `AGENT_CHECKPOINT_BACKEND=memory` 即可，代价是重启即丢、不支持多副本、HITL 恢复跨进程无效。

---

## 2. 需要配置的东西

### 2.1 必须先做：在管理端激活一个 CHAT 模型

这一步现在是**硬前置**。Java 侧不再从 `spring.ai.openai.*` 读模型，模型配置的唯一来源是
`model_config` 表（`ActiveModelSpecProvider` 读取），Agent 拿到配置后自己实例化模型。

启动后 → 管理端 →「模型配置」→ 新增并**激活**一个 CHAT 模型（base-url / api-key / model）。
没激活的现象：Agent 侧返回 `MODEL_NOT_CONFIGURED`，分析直接失败，会话标题退回"首句话截断"。

### 2.2 Agent 服务的 `.env`

```bash
cd DataAgent/agent-service
cp .env.example .env
```

| 变量 | 说明 |
| --- | --- |
| `AGENT_GATEWAY_BASE_URL` | Java 地址。容器内 `http://backend:8065`，本地 `http://localhost:8065` |
| `AGENT_GATEWAY_SERVICE_TOKEN` | **入站**令牌，与 Java 的 `agent.runtime.serviceToken` 必须一致 |
| `AGENT_GATEWAY_HMAC_SECRET` | **出站**签名密钥，与 Java 的 `agent.runtime.hmacSecret` 必须一致 |
| `AGENT_CHECKPOINT_BACKEND` | `redis` 或 `memory` |
| `AGENT_REDIS_URL` | 容器内 `redis://redis-agent:6379/0` |

> 两个方向是两套凭据，别配反：token 是 Java→Agent 的入站校验，HMAC 是 Agent→Java 的能力接口签名。
> 配错了现象是 401 / 签名校验失败，且**只在调用时才暴露**，启动时不报错。

### 2.3 Java 侧连接参数（`agent.runtime.*`）

| 属性 | 环境变量 | 默认 | 说明 |
| --- | --- | --- | --- |
| `baseUrl` | `AGENT_RUNTIME_BASE_URL` | `http://127.0.0.1:8090` | Agent 服务地址（容器内改成 `http://agent-service:8090`） |
| `serviceToken` | `AGENT_RUNTIME_SERVICE_TOKEN` | 空 | 见 2.2 |
| `hmacSecret` | `AGENT_RUNTIME_HMAC_SECRET` | 空 | 见 2.2 |
| `connectTimeout` | — | `3s` | 建连超时 |
| `idleTimeout` | `AGENT_RUNTIME_IDLE_TIMEOUT` | `45s` | 空闲超时（Agent 15s 一次心跳） |
| `runTimeout` | — | `30m` | 单次 run 硬上限 |

> 没有 `enabled` / `mode` 了。只有一个实现时，"是否启用"这个开关唯一的实际作用就是让人误配之后服务不可用。

### 2.4 可选

- OSS（`OSS_ACCESS_KEY_*`）：不配则文件上传走本地 `uploads/` 目录
- Python 沙箱（`DATAAGENT_SANDBOX_*`）：需要 `/var/run/docker.sock`，Windows 本地跑不起来
- `agent.capability.mask-columns`（env `AGENT_CAPABILITY_MASK_COLUMNS`）：在默认脱敏列之外追加列名（逗号分隔）

---

## 3. 启动方式

### 方式 A：Docker 全量（推荐，一条命令）

```bash
cd DataAgent/docker-file
export AI_DASHSCOPE_API_KEY=sk-xxxxxx
docker compose -f docker-compose.yml -f ../deploy/docker-compose.agent.yml up -d
```

第二个 `-f` 是叠加文件，加 `agent-service` + `redis-agent` 并覆盖 backend 环境变量。访问 `http://localhost:3000`。

### 方式 B：本地开发（改代码方便）

```bash
# 1) 基础设施
cd DataAgent/docker-file
docker compose up -d mysql mysql-data postgres-data
docker run -d --name redis-agent -p 6379:6379 redis/redis-stack-server:7.4.0-v1

# 2) Agent 服务（先起，Java 启动时会用它做探活）
cd DataAgent/agent-service
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env && uvicorn app.main:app --reload --port 8090

# 3) 后端
cd DataAgent
DATA_AGENT_DATASOURCE_SQL_INIT=always \
AGENT_RUNTIME_BASE_URL=http://localhost:8090 \
AGENT_RUNTIME_SERVICE_TOKEN=dev-token \
AGENT_RUNTIME_HMAC_SECRET=dev-secret \
  mvn -pl data-agent-management spring-boot:run

# 4) 前端
cd data-agent-frontend-nuxt && pnpm install && pnpm dev      # :3000
```

前端代理在 `nuxt.config.ts` 里写死 `http://localhost:8065`，所以后端必须跑在 8065。

---

## 4. 验证清单

按顺序打勾，每一步失败都能定位到具体环节：

```bash
# 1. Agent 服务活没活（不查依赖，Redis 抖动不会误杀）
curl http://localhost:8090/healthz

# 2. 依赖通不通（会探 Redis 与 Java）
curl http://localhost:8090/readyz

# 3. 路由注册是否完整（FastAPI 的 app.routes 会惰性显示，别信它，看 openapi）
curl http://localhost:8090/openapi.json | jq 'keys(.paths)'
# 期望: /agent/v1/runs, /agent/v1/runs/{thread_id}/{resume,cancel,state},
#       /agent/v1/capabilities/llm/complete, /healthz, /readyz, /metrics

# 4. 后端能力接口（应返回 401/403，说明 HMAC 过滤器生效）
curl -i -X POST http://localhost:8065/internal/agent/v1/context \
  -H 'Content-Type: application/json' -d '{"agentId":"1"}'

# 5. 后端 OpenAPI
curl http://localhost:8065/v3/api-docs

# 6. 前端
open http://localhost:3000
```

冒烟一次完整分析：UI 里选「电商订单分析智能体」，问「上个月 GMV 是多少」，看是否有流式输出。

---

## 5. 已知限制（别当成 bug 排查）

| 位置 | 现象 | 原因 |
| --- | --- | --- |
| 未激活 CHAT 模型 | Agent 返回 `MODEL_NOT_CONFIGURED`，前端收到 error | 见 2.1，这是配置问题不是代码问题 |
| Windows 本地跑 Python 节点 | 沙箱调用失败 | `docker-host` 默认 Unix socket |
| Langfuse 面板无数据 | 没有任何 span | Java 侧追踪已删除，追踪应在 Python 侧接 |
| `/nl2sql` 端点 | 404 | MCP 旁路已下线；前端 `nuxt.config.ts` 仍留着反代规则（无害） |
| 删除会话后立刻重问同样问题 | Agent 可能还记得上一轮 | 会话态在 Agent 侧按 TTL(24h) 过期，不随软删同步清理 |

---

## 6. 常见坑

1. **Redis 用错镜像**：`unknown command 'JSON.SET'` → 换 `redis/redis-stack-server`。
2. **HMAC/token 配反**：入站 token 与出站 HMAC 是两套，见 2.2。
3. **本地跑没建表**：`spring.sql.init` 默认 `never`，必须显式设 `always`。
4. **前端 404**：代理写死 8065，后端端口不能改。
5. **Windows 跑不了 Python 沙箱**：见第 5 节。
6. **Agent 服务多 worker 会让 cancel 失效**：`Dockerfile` 刻意 `--workers 1`，横向扩展靠多副本，不要随手改。
7. **只起了 Java 没起 Agent**：现象是前端立刻收到一条 `error` 事件（"Agent 服务调用失败"），
   这是设计行为——没有兜底链路，宁可立刻报错也不要让用户等到超时。
8. **Windows 上手工导入 `product_db.sql` 报 `ERROR 1366 Incorrect string value`**：
   文件是 UTF-8，但 Windows 的 `mysql.exe` 默认按系统 GBK 解释输入，中文被转坏。
   加 `--default-character-set=utf8mb4`，并**先 DROP 再导**（报错时表已建好、部分数据已插入，
   直接重跑会卡在 `CREATE DATABASE` 已存在）：

   ```cmd
   cd /d C:\path\to\DataAgent\DataAgent
   mysql -u root -p --default-character-set=utf8mb4 -e "DROP DATABASE IF EXISTS product_db;"
   mysql -u root -p --default-character-set=utf8mb4 < docker-file\config\mysql\product_db.sql
   ```

   想只输一次密码就进交互式，执行完 `DROP DATABASE IF EXISTS product_db;` 后敲
   `SOURCE ./docker-file/config/mysql/product_db.sql`。
   注意 `SOURCE` 是 mysql **客户端**内置命令，**不能**写在 `-e` 里（会报 1064 语法错误）。

   一劳永逸：在 `C:\Program Files\MySQL\MySQL Server 8.0\my.ini` 的 `[client]` 段加
   `default-character-set=utf8mb4`（只影响客户端，重启命令行窗口生效）。
   （Java 侧自动初始化不受影响，JDBC URL 里带 `characterEncoding=utf-8`。）

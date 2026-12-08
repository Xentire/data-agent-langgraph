# 用 IDE 跑起来（PyCharm + IDEA + 终端）

本文是 `06-runbook.md` 的"本机 IDE 版"：后端用 IntelliJ IDEA、agent-service 用 PyCharm、前端用命令行。
所有字段都可以直接照抄，不需要记命令。

---

## 0. 先看现状（本机已验证）

| 组件 | 端口 | 谁跑 | 状态 |
| --- | --- | --- | --- |
| MySQL（业务库，8.0） | 3306 | 你本机服务 | 已运行，`saa_data_agent` 14 张表、`product_db` 已建 |
| Redis（可选） | 6379 | 本机 redis-stack | 已运行；`.env` 里 checkpoint 用 `memory`，所以不用它也能跑 |
| agent-service (FastAPI) | 8090 | **PyCharm** | 待启动 |
| backend (SpringBoot) | 8065 | **IDEA** | 待启动 |
| frontend (Nuxt) | 3000 | **终端** | 待启动 |

**启动顺序：MySQL（已好）→ agent-service → backend → frontend。**
后端启动不强制依赖 agent，但第一次提问前 8090 必须活着，否则前端流式接口直接断。

三个端口的旧进程（之前用脚本起的）已经停掉了，现在 3000/8065/8090 都是空的。

---

## 1. agent-service → PyCharm（端口 8090）

### 1.1 打开哪个目录

**用 PyCharm 打开 `DataAgent\agent-service`，不要打开仓库根。**
`app` 是顶层包，工作目录必须是它，`import app.main` 才成立。

### 1.2 配解释器

`Settings → Project: agent-service → Python Interpreter → Add Interpreter → Add Local Interpreter`

- 选 **Virtualenv Environment → New**
- Base interpreter：`D:\APP\develope\python\python.exe`（3.13.7，满足 `requires-python >=3.11`）
- Location：`...\DataAgent\agent-service\.venv`
- OK 后打开底部 **Terminal**（会自动激活 venv），装依赖：

```powershell
python -m pip install -e ".[dev]"
```

`-e` 不能省：`pyproject.toml` 里 `packages = ["app"]`，装成可编辑模式后才认 `app` 包。

> 想跳过这一步：解释器直接选 **Existing → `D:\APP\develope\python\python.exe`**。
> 那个解释器上 `dataagent-agent-service` 已经 `pip install -e` 装过，能直接跑，
> 缺点是它同时装着你其它项目的包，容易互相干扰。**推荐还是建 venv。**

### 1.3 建运行配置

`Run → Edit Configurations → + → Python`

| 字段 | 填什么 |
| --- | --- |
| Name | `agent 8090` |
| 运行方式 | 下拉从 `Script path` 切成 **`Module name`** |
| Module name | `uvicorn` |
| Parameters | `app.main:app --host 127.0.0.1 --port 8090 --reload` |
| Working directory | `...\DataAgent\agent-service` ← **关键** |
| Python interpreter | 1.2 建的 `.venv` |
| Emulate terminal in output console | 勾上（`--reload` 的日志需要 TTY，不勾会丢颜色/刷不出） |

**为什么工作目录这么重要**：配置从 `agent-service/.env` 读（`app/core/config.py` 里
`env_file=".env"` 是**相对工作目录**的）。目录错了不会报错，而是静默退回默认值 ——
`gateway_base_url` 变成 `http://data-agent-backend:8065`、`service_token` 变成
`change-me-in-prod` —— 现象是调用后端时 401 或连接超时，很难往"工作目录"上想。

不想每次点运行：`Run → Edit Configurations` 右上角 **Store as project file**，
PyCharm 会写到 `agent-service/.run/`，和本文档一起放着。仓库里已经预置了一份
`agent-service/.run/Agent_Service_8090.run.xml`（如果 PyCharm 提示 module 名不存在，
在下拉里重选一下 `agent-service` 即可）。

### 1.4 验证

控制台出现：

```
INFO:     Uvicorn running on http://127.0.0.1:8090 (Press CTRL+C to quit)
INFO:     Started reloader process
```

```bash
curl http://127.0.0.1:8090/healthz     # {"status":"ok"}
curl http://127.0.0.1:8090/readyz      # 会探 Redis + Java，此时 Java 没起，gateway:false 是正常的
```

本机实测：

- **冷启动要约 40 秒才开始监听**（`langgraph` + `langchain-openai` 首次 import 很慢，Windows 上尤其明显）。
  前 30 秒 `curl` 报 `Connection refused` 是正常的，别急着以为崩了，看控制台有没有 traceback。
- Java 没起时 `/readyz` 返回 `{"ready":false,"checks":{"graph":true,"gateway":false,"checkpoint":true}}`
  —— `graph` 和 `checkpoint` 是 `true` 就说明 agent 自己没问题。

> `--reload` 在 Windows 上会多一个 watcher 父进程，断点调试建议先去掉 `--reload`
> （reload 是子进程，断点容易挂不上）。

---

## 2. backend → IDEA（端口 8065）

### 2.1 打开与基本设置

**用 IDEA 打开 `DataAgent\DataAgent`（有 pom.xml 的那层）**，等右下角 Maven 同步跑完。

- `File → Project Structure → Project`：SDK 选 17 或更高（本机有 `D:\APP\develope\jdk21`，
  项目是 `<release>17</release>`，用 21 编译没问题），Language level `17`
- Maven 用 IDEA 自带的（Settings → Build Tools → Maven → Maven home: **Bundled**）

> 这台机器命令行 `mvn` 是坏的（`ClassNotFoundException: org.codehaus.plexus.classworlds.launcher.Launcher`，
> MAVEN_HOME 环境变量被别的项目改过）。**不用修**，IDEA 的 Bundled Maven 走自己的发行包，
> 跟命令行那个互不影响。

### 2.2 建运行配置（跑主类，比 spring-boot:run 快、能断点）

`Run → Edit Configurations → + → Spring Boot`（没这个模板就选 `Application`）

| 字段 | 填什么 |
| --- | --- |
| Name | `backend 8065` |
| Main class | `com.alibaba.cloud.ai.dataagent.DataAgentApplication` |
| Module | `data-agent-management` |
| JRE | 17+ |
| Use classpath of module | `data-agent-management` |

**Environment variables**（一行，直接粘）：

```
DATA_AGENT_DATASOURCE_PASSWORD=<你的root密码>;DATA_AGENT_DATASOURCE_SQL_INIT=never;AGENT_RUNTIME_BASE_URL=http://127.0.0.1:8090;AGENT_RUNTIME_SERVICE_TOKEN=dev-service-token;AGENT_RUNTIME_HMAC_SECRET=dev-hmac-secret
```

每个变量的作用：

| 变量 | 不设的后果 |
| --- | --- |
| `DATA_AGENT_DATASOURCE_PASSWORD` | `application.yml` 默认 `root`，与本地库密码不一致 → `Access denied for user 'root'@'localhost'` |
| `DATA_AGENT_DATASOURCE_SQL_INIT` | 默认 `never` 就是对的（表已建好）。**只有第一次建库时才设 `always`**，一直开着每次启动都重跑 `schema.sql`+`data.sql`，会覆盖你在 UI 里改的示例数据 |
| `AGENT_RUNTIME_BASE_URL` | 默认已是 `http://127.0.0.1:8090`，写上更明确 |
| `AGENT_RUNTIME_SERVICE_TOKEN` | 空 → 调 agent 时 401。必须等于 agent 侧 `AGENT_GATEWAY_SERVICE_TOKEN` |
| `AGENT_RUNTIME_HMAC_SECRET` | 空 → agent 回调 `/internal/agent/v1/**` 签名失败。必须等于 agent 侧 `AGENT_GATEWAY_HMAC_SECRET` |

> 两个凭据方向相反、不能配反：**service-token 是 Java → Agent 的入站校验**，
> **hmac-secret 是 Agent → Java 的请求签名**。配错只在真正调用时暴露，启动不报错。

端口不用设：`application.yml` 里写死 `server.port: 8065`。
（如果你是从某些宿主进程里拉起 IDE，可能有 `SERVER__PORT` 注入把端口顶掉，
用 `-Dserver.port=8065` 加到 VM options 里最保险。）

同样可以 **Store as project file**。仓库里已预置 `.run/Backend_8065.run.xml`。

### 2.3 验证

日志末尾出现：

```
Tomcat started on port 8065 (http) with context path ''
Started DataAgentApplication in 8.2 seconds
```

```bash
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8065/api/agent/list    # 200
```

---

## 3. frontend → 终端（端口 3000）

```bash
cd <仓库根目录>/data-agent-frontend-nuxt
pnpm install --node-linker=hoisted   # 只需一次；node_modules 已存在就跳过
pnpm dev
```

打开 `http://localhost:3000`，会自动 307 跳到 `/agent/new`。

三个必须知道的点：

1. **pnpm 必须是 11**（本机 `11.28.10` ✓）。pnpm 9 会报 `packages field missing or empty`
   —— 那个报错说的是 `pnpm-workspace.yaml` 的 `settings:` 段，pnpm 10 以前不认识。
2. **`--node-linker=hoisted` 不能省**（Windows 建符号链接要管理员权限，默认 linker 会 `EPERM`）。
   装过一次以后 `pnpm dev` 直接跑就行。
3. **后端端口不能改**：`nuxt.config.ts` 里 `/api/**` 和 `/nl2sql/**` 的代理写死成
   `http://localhost:8065`，后端跑到别的端口前端就全 502。

---

## 4. 日常改代码的节奏

| 改了哪 | 怎么生效 |
| --- | --- |
| `agent-service/app/**` | 不用管，`--reload` 自动重启（1 秒左右） |
| `.py` 之外的 `.env` | 要手动 Stop → Run（settings 是启动时读的） |
| `data-agent-management/**/*.java` | IDEA 里 `Ctrl+F5` 重跑（Rebuild 后启动）。**Java 没有热加载**：磁盘上 class 更新了，运行中的 JVM 仍用启动时载入的旧字节码，必须真正 Stop → Run |
| 前端 `.vue/.ts` | HMR 自动，改 `nuxt.config.ts` 才需要重跑 |

**怎么确认后端真的重启了**（改完 Java 必查，否则会一直踩旧坑）：

1. 启动日志里出现这一行（老字节码没有）：
   `RemoteAgentRuntime ready: idleTimeout=PT45S, runTimeout=PT30M, heartbeat-aware timeout=ON`
2. 或者查进程创建时间晚于 class 编译时间：
   `wmic process where "ProcessId=<PID>" get CreationDate`；
   `<PID>` 用 `netstat -ano \| findstr 8065` 拿。
   日志里 `INFO 28220 ---` 的 `28220` 就是 PID，重启后它会变。

一次完整分析的链路（排障时按这个顺序看日志）：
`浏览器 /api/stream/search` → Java 8065 → `POST /agent/v1/runs` → Python 8090
→ Python 回调 `POST /internal/agent/v1/**` 取 schema/SQL/执行结果 → 生成结论回流。

---

## 5. 起来之后 UI 里还有两件事（不配就问不出来东西）

1. **模型配置** → 新增一个 CHAT 模型（base-url / api-key / model）并**激活**
   —— `model_config` 表现在是空的，不激活时 Agent 直接返回 `MODEL_NOT_CONFIGURED`。
2. **数据源** → 选中示例数据源（id=1，已指向本地 `127.0.0.1:3306/product_db`）
   → 点「测试连接」→ 点「初始化数据源」
   —— `agent_datasource_tables` 现在 0 条，不初始化 Agent 拿不到表结构，SQL 无从生成。
3. **Docker（只有"要算"的问题才需要）** → 规划阶段遇到"增长/占比/排序取 TopN"这类需要计算的问法，
   会插入 `PYTHON_GENERATE_NODE` 步骤，而 Python **只能跑在 Agentscope 沙箱里（Docker）**，
   代码里没有本地直跑模式。纯查询（"近一年每月的销售额"）走 SQL 不受影响。
   - 启动 Docker Desktop（Windows 上是用户级安装，路径
     `C:\Users\<用户>\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe`），等托盘图标变绿；
   - 首次执行前拉镜像（1GB+，国内可能较慢）：
     `docker pull agentscope-registry.ap-southeast-1.cr.aliyuncs.com/agentscope/runtime-sandbox-base:latest`
   - 验证：**`docker version` 必须能看到 `Server:` 段**。只有 `Client:` 说明 daemon 没跑，
     "托盘图标在 / 我之前装过 / CLI 能用"都不算启动成功。
   - 注意 Docker 没起时**不是快速失败**：SDK 会先连 `tcp://localhost:2375` 再回退 npipe，
     一共空等约 **3 分钟**才报 `Docker client is not connected`，很容易把整轮 600s 预算吃光。
   - Windows 常见根因：WSL2 后端需要「虚拟机平台」可选组件 + BIOS 虚拟化。缺了会报
     `HCS_E_HYPERV_NOT_INSTALLED / WSL2 无法启动，因为此计算机上未启用虚拟化`，
     Docker Desktop 主进程会自己退出（日志在 `%LOCALAPPDATA%\Docker\log\host\com.docker.backend.exe.log`）。
     管理员 PowerShell 执行 `wsl --install --no-distribution`，**重启**，再启 Docker Desktop。
     任务管理器 → 性能 → CPU → "虚拟化" 可确认 BIOS 层是否已开启。

   **不想动系统组件/重启？** 给 agent-service 加环境变量
   `AGENT_PYTHON_SANDBOX_ENABLED=false`（可写进 `agent-service/.env`）即启用无沙箱降级：
   规划出的 `PYTHON_GENERATE` 步骤整体跳过，图直接基于 SQL 结果出报告。
   代价是"增长/占比"这类计算只给原始数据、不给算好的值；默认 `true`，不改变现有行为。

---

## 6. 报错对照表

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `Access denied for user 'root'@'localhost'` | 没配 `DATA_AGENT_DATASOURCE_PASSWORD` | 见 2.2，默认是 `root` |
| `Port 8065 was already in use` | 上次的 java/mvn 没退干净 | `netstat -ano \| findstr 8065` 找 PID，任务管理器结束 |
| agent 调用后端 401 / 签名失败 | PyCharm 工作目录不是 `agent-service`，`.env` 没加载 | 见 1.3；或 token/hmac 两边不一致 |
| PyCharm `ModuleNotFoundError: pydantic_settings` | 选错解释器，或没装依赖 | 在配置的解释器里 `pip install -e ".[dev]"` |
| `packages field missing or empty` | pnpm 版本 < 10 | `npm i -g pnpm@11` |
| `EPERM: operation not permitted, symlink` | Windows 无符号链接权限 | `pnpm install --node-linker=hoisted` |
| Agent 返回 `MODEL_NOT_CONFIGURED` | 没激活 CHAT 模型 | 见 5.1 |
| `422 Unprocessable Entity from POST .../agent/v1/runs`，一发问就 `agent unavailable` | 旧版把 `tenantId: null` 发给 Agent 的必填 `str` 校验 | 已修复，见 `02-protocol.md` 请求体一节；Agent 侧重启/热加载后生效 |
| `Agent 服务空闲超时（PT45S 内没有任何事件）`，`emittedToken=false`，但 Python 日志显示节点在跑 | 后端跑的是**旧字节码**：心跳被 adapter 丢弃、`timeout(45s)` 套在 adapter 之后 → 慢节点（非流式 LLM 单节点可达 30s）被误判成无响应 | 已修复（timeout 前移到上游 SSE + 心跳改正式事件），但 **Java 必须 Stop → Run 重启**，Python 侧热加载不算；按上面「怎么确认后端真的重启了」验证 |
| 检索不到任何表 / SQL 生成失败 | 数据源没初始化 | 见 5.2 |
| `Run Python Code Error: Failed to initialize sandbox` / `Docker client is not connected`，前面有 `NoSuchFileException: \\.\pipe\dockerDesktopLinuxEngine` | Docker Desktop 没启动（不是代码问题） | 启动 Docker Desktop 并拉沙箱镜像，见 5.3；纯 SQL 分析不受影响 |
| `docker version` 只有 Client、没有 Server；`dockerDesktopLinuxEngine` 管道不存在 | Docker Desktop 主进程没运行 / WSL2 后端缺「虚拟机平台」组件 | 见 5.3；判据是 Server 段，托盘图标不算 |
| 界面上只显示「分析超时，请缩小问题范围后重试」，Python 日志节点都在正常跑 | 撞的是 **整轮硬超时** `run_timeout_seconds=600`（不是 45s 空闲超时，那条已修） | 先看是不是 Docker 没起、每次 python 步骤白等 3 分钟；应急可 `AGENT_RUN_TIMEOUT_SECONDS=1800` 放宽，或用 `AGENT_PYTHON_SANDBOX_ENABLED=false` 跳过沙箱 |

---

## 7. 一句话版本

```
PyCharm: 打开 agent-service → venv(D:\APP\develope\python\python.exe) → pip install -e ".[dev]" → 跑 uvicorn app.main:app --port 8090（工作目录 agent-service）
IDEA:    打开 pom 根 → SDK 17+ → 跑 DataAgentApplication → 5 个环境变量
终端:    cd data-agent-frontend-nuxt && pnpm dev
浏览器:  http://localhost:3000
```

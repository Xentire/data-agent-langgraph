# Security Policy

## 适用范围

本仓库（`xentire/data-agent-langgraph`）是
[spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent) 的衍生作品。
本文件只覆盖**本仓库中新增或改造的代码**，主要是：

- `agent-service/`（Python 决策层：鉴权、SSE 协议、LLM 调用、沙箱调度）
- `data-agent-management/**/agentruntime/`（Java 网关：HMAC 校验、能力接口、SQL 守卫）
- `deploy/`、`scripts/`、`docker-file/`（部署与启动脚本里的默认凭据）

**上游代码本身的漏洞**请按上游渠道上报（见下），不要只发到本仓库。

## 上报方式

- 本仓库的衍生代码：请使用 GitHub 的
  [Private vulnerability reporting](https://github.com/xentire/data-agent-langgraph/security/advisories/new)
  （仓库 Security 页 → Report a vulnerability），不要开公开 Issue。
- 上游 `spring-ai-alibaba-data-agent` 的问题：按上游政策上报至
  [ASRC（Alibaba Security Response Center）](https://security.alibaba.com/)。

上报时请附：受影响版本 / 提交哈希、复现步骤、影响面判断（是否需要已登录、是否需要能力令牌）、
以及你建议的修复方向。请留出修复窗口再公开细节。

## 部署时的安全须知

本仓库为本地开发提供了可以直接跑起来的默认值，**其中若干项在生产环境必须替换**：

| 配置 | 默认值 | 生产要求 |
| :--- | :--- | :--- |
| `AGENT_GATEWAY_SERVICE_TOKEN` / `agent.runtime.service-token` | `dev-service-token` | 换成随机长串，两侧一致；泄露等同于拥有能力接口 |
| `AGENT_GATEWAY_HMAC_SECRET` / `agent.runtime.hmac-secret` | `dev-hmac-secret` | 换成随机长串；用于 Agent → Java 的请求签名 |
| `DATA_AGENT_DATASOURCE_PASSWORD` | `root` 兜底值 | 必须用环境变量或密钥管理注入，不要写进 yml |
| `AGENT_CHECKPOINT_BACKEND` | `memory` | 生产用 `redis`，否则重启丢状态、多副本不一致 |
| `AGENT_MAX_CONCURRENT_RUNS` | `64` | 按实例规格调整，并前置网关限流 |

另外：

- `.env`、`scripts/dev/local.env`、`.run/` 已在 `.gitignore` 中，**提交前请确认没有被 `git add -f` 强行加入**。
- 能力接口（`/internal/agent/v1/**`）必须只在内网暴露；`deploy/nginx-agent.conf` 已在边缘拒绝该前缀。
- SQL 执行权只在 Java 侧（`SqlGuard`：只读、单语句、列级脱敏），不要把数据源凭证下发到 `agent-service`。

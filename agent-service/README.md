# agent-service

DataAgent 的**决策层**：FastAPI + LangGraph。只做"想什么、怎么拆、生成什么"，不做"谁能看什么"。

## 30 秒理解边界

```
浏览器 ──(冻结契约 SSE)──> SpringBoot 网关 ──(agent-wire/1)──> 本服务
                                  ▲                              │
                                  └──── 能力回调（HMAC）───────────┘
```

- 本服务**不连业务库**、**不判权限**、**不落业务数据**。
- 需要的一切事实通过 `app/repository/gateway_repository.py` 回调 Java：schema 召回、知识召回、SQL 执行、Python 沙箱、prompt 配置。

## 目录：Java 三层 + LangGraph 编排

```
app/
├── api/                      路由层（≈ Controller）：只做参数校验与 HTTP 语义
│   ├── router.py            路由聚合
│   ├── deps.py              把 app.state 的单例注入到 controller
│   └── controller/          runs_controller.py / health_controller.py
├── service/                 业务层（≈ Service）：一次 run 怎么跑完
│   ├── run_service.py       RunSession 编排 + RunService 注册表
│   ├── stream_service.py    SSE 传输：队列、心跳、终止帧
│   ├── events.py            图事件 → wire 帧（协议 assembler）
│   └── state_service.py     编排快照查询
├── repository/              数据访问层（≈ Repository/Mapper）：所有出站 IO
│   ├── base.py              重试策略 + 熔断（所有出站共用的切面）
│   ├── gateway_repository.py  回调 Java 能力 API（HMAC）
│   ├── llm_repository.py    模型调用
│   ├── checkpoint_repository.py  RedisCheckpointer + 状态快照
│   └── memory_repository.py 多轮会话记忆
├── domain/                  领域模型（≈ entity/dto/enums）：不依赖任何上层
│   ├── plan.py  wire.py  gateway.py  llm.py  names.py  text_type.py
├── graph/                   LangGraph 编排（应用层的"领域逻辑"）
│   ├── build.py             图装配：唯一能看到全貌的地方
│   ├── deps.py              GraphDeps：节点能力的上限
│   ├── state.py  emit.py  prompts.py  parse.py
│   ├── edges/               prepare / planning / execution 三组条件边
│   └── nodes/               一个节点一个文件 + common.py（共享纯函数）
└── core/                    配置 / 日志 / 鉴权 / 依赖装配（container.py）
```

依赖方向是**单向**的（由 `scripts/check_boundary.py` 在 CI 里强制）：

```
api  ->  service  ->  repository  ->  domain
             └────────> graph ──────────┘
```

节点只见 `GraphDeps`：想用一个新能力，必须先在 `GraphDeps` 上开一个口子，
而不是在节点里 `import` 一个仓库——这条规则让"节点能做什么"始终是一份可枚举的清单。

| 路径 | 职责 |
| --- | --- |
| `app/api/controller/runs_controller.py` | 创建 / 恢复(HITL) / 取消 / 状态查询 |
| `app/service/run_service.py` | 生产者-消费者解耦、图驱动、四条终止路径 |
| `app/repository/gateway_repository.py` | 唯一出站通道（回调 Java） |
| `app/graph/build.py` | 图装配（节点 + 条件边），**唯一**能看到全貌的地方 |
| `app/graph/nodes/*_node.py` | 每个节点一个文件，见 `nodes/__init__.py` |
| `app/domain/wire.py` | `agent-wire/1` 协议定义 |
| `app/domain/plan.py` | Plan/ExecutionStep（字段与 Java DTO 一致） |

## 本地运行

```bash
cp .env.example .env
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

# 没有 redis-stack 时用内存 checkpoint
AGENT_CHECKPOINT_BACKEND=memory uvicorn app.main:app --reload --port 8090
```

调一次（需要网关侧能力 API 已接线，否则会看到降级提示）：

```bash
curl -N -X POST http://localhost:8090/agent/v1/runs \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "query":"统计近三年各品类销售额","humanReview":true}'
```

看到 `event: human.required` 后，用返回的 threadId 恢复：

```bash
curl -N -X POST http://localhost:8090/agent/v1/runs/<threadId>/resume \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "resume":{"approved":true,"content":""}}'
```

## 关键设计（改代码前先读）

1. **HITL 用 `interrupt()` + `Command(resume=)`**，不是 `interrupt_before`。
   暂停点是节点内的一个值，恢复时直接成为返回值，跨语言实现不会踩 checkpoint 内部结构。
2. **token 用 custom stream 自己发**（`get_stream_writer`），不用 `stream_mode="messages"`。
   后者会把子调用里的 LLM token 也吐出来，导致前端重复渲染。
3. **单 worker**。取消依赖进程内会话表；横向扩展用多副本 + 会话粘性。
4. **结果集不进 checkpoint**。state 只留前 50 行（前端）+ 前 200 行（下游计算）。

## 测试

```bash
pytest -q                                  # 58 个用例
ruff check app tests                       # 静态检查
python scripts/check_boundary.py           # 边界 + 分层守卫（CI 必过）
```

| 文件 | 覆盖什么 |
| --- | --- |
| `test_plan_validate.py` | 计划校验规则（纯函数，不需要模型） |
| `test_wire_contract.py` | 事件帧格式（**这是 Java `SseProtocolAdapter` 的输入契约**，改它必须同步改 Java） |
| `test_graph_hitl.py` | 真跑一次图：挂起 → `Command(resume=)` → 出报告；含"拒绝计划→回到 planner"分支 |
| `test_service_stream.py` | SSE 队列终止语义、心跳、seq 递增、空答案兜底 |
| `test_repository_base.py` | 重试策略与熔断（不重试 / 退避 / 半开） |
| `test_graph_gates.py` | 三个"安静失败"的闸门：布尔容错解析、schema 为空时的重试计数、会话记忆读写形状一致 |

## 许可

本目录是 [data-agent-langgraph](https://github.com/xentire/data-agent-langgraph) 的决策层，
整个仓库基于 [spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent)
二次开发，遵循 Apache License 2.0。新建的 `.py` 文件带 `Copyright 2026 xentire` +
`SPDX-License-Identifier: Apache-2.0` 头；上游版权与三方许可（含 langgraph4j 的 MIT 段落）
见仓库根目录 [`LICENSE`](../LICENSE)、[`NOTICE`](../NOTICE) 与
[`docs/ATTRIBUTION.md`](../docs/ATTRIBUTION.md)。

# 重构文档索引

这个目录回答四个问题：**边界怎么划、协议怎么定、怎么上线、怎么运维。**

> 当前状态：**Java 侧已无任何 Agent / LLM 代码**（本地改造版，直接切干净，不留灰度）。
> 文中出现的"灰度 / 双链路"只作为历史设计保留，代码里已经没有这些开关。
>
> 验证口径（2026-12-01 实测）：后端 `mvn -pl data-agent-management test` = **1289 passed**
> （含网关新代码：SSE 帧级去重、请求级幂等键、409 归一）；
> Python `pytest -q` = **90 passed**，`scripts/check_boundary.py` **66 文件**通过。

| 文档 | 内容 | 读它的人 |
| --- | --- | --- |
| [01-boundary.md](./01-boundary.md) | 业务代码 / Agent 代码的划分判据、归属清单、为什么不让 Python 连库、CI 边界守卫 | 架构评审、接手的人 |
| [02-protocol.md](./02-protocol.md) | 三层协议、正向能力接口 + 反向 LLM 出口、事件映射表、HITL 时序、错误码 | 前后端联调、写 adapter 的人 |
| [03-rollout.md](./03-rollout.md) | 一次性切换的实施顺序、验收清单、回滚方式（git revert）、风险 | SRE、发版负责人 |
| [06-runbook.md](./06-runbook.md) | **怎么把项目跑起来**：端口全景、要导入哪些数据、要配什么、启动方式、验证清单 | 第一次接手、本地搭环境 |
| [07-ide-run.md](./07-ide-run.md) | 在 IDE 里直接起两个服务（断点调试）的配置与常见坑 | 本地开发 |

## 一图看懂交付物

```
data-agent-management/.../agentruntime/     # Java 网关侧（唯一与 Agent 相关的包）
├── RemoteAgentRuntime.java                 #   WebClient 调 Python（唯一执行入口）
├── SseProtocolAdapter.java                 #   agent-wire/1 → GraphNodeResponse（唯一翻译点）
├── AgentRunContext.java                    #   一次 run 的入参（threadId = conversationId）
├── AgentThreadRegistry.java                #   conversationId → threadId（停止按钮用）
├── AgentRuntimeConfig/Properties           #   WebClient、超时、令牌
├── llm/                                    #   反向出口：Java 要 LLM 时回调 Python
│   ├── LlmCapabilityClient.java            #     /agent/v1/capabilities/llm/complete
│   └── ActiveModelSpecProvider.java        #     model_config 的唯一读法
├── capability/                             #   7 个能力接口（边界的全部）
│   ├── AgentCapabilityFacade.java
│   ├── DefaultAgentCapabilityFacade.java   #     已全部落地（无 TODO / NOT_WIRED）
│   ├── SchemaTextBuilder.java              #     SchemaDTO → DDL 文本（纯格式化）
│   └── SqlGuard.java                       #     只读校验 + 单语句 + 脱敏
└── internal/InternalAgentController.java   #   /internal/agent/v1/**（HMAC 鉴权）

agent-service/                              # Python 决策层（Java 三层 + LangGraph）
├── app/api/                                #   路由层（≈ Controller）
│   ├── router.py + deps.py
│   └── controller/{runs,capability,health}_controller.py
├── app/service/                            #   业务层（≈ Service）
│   ├── run_service.py / stream_service.py / events.py / state_service.py
│   └── llm_capability_service.py           #     反向能力：把 LLM 借给 Java
├── app/repository/                         #   数据访问层（≈ Repository/Mapper）
│   ├── gateway_repository.py               #     唯一出站通道（回调 Java）
│   ├── llm_repository.py / memory_repository.py
│   └── checkpoint_repository.py            #     RedisCheckpointer
├── app/domain/                             #   领域模型（plan/wire/gateway/llm/capability/names）
├── app/graph/                              #   LangGraph 编排
│   ├── build.py                            #     图装配（唯一看全貌的地方）
│   ├── deps.py                             #     GraphDeps：节点能力上限
│   ├── edges/{prepare,planning,execution}_edges.py
│   └── nodes/                              #     一个节点一个文件 + common.py
├── app/core/container.py                   #   依赖装配（≈ @Configuration）
├── scripts/check_boundary.py               #   边界 + 分层守卫
└── tests/                                  #   90 个用例（含 interrupt → resume 真实链路）

deploy/
├── docker-compose.agent.yml
├── nginx-agent.conf                        # SSE 代理要点
└── k8s/{agent-deployment,config}.yaml
```

## 被删掉的 Java 代码（约 60 个文件）

| 原位置 | 内容 | 为什么删 |
| --- | --- | --- |
| `workflow/node/` | 16 个节点 | 已被 Python `graph/nodes/` 一比一取代 |
| `workflow/dispatcher/` | 11 个路由判定 | 条件边已由 LangGraph 的 `edges/` 承担 |
| `service/graph/` | GraphService/Impl + 多轮上下文 | 图的执行归 Python |
| `service/nl2sql/` | SQL 清洗与生成编排 | 归 Python 的 sql_generate/sql_execute 节点 |
| `service/llm/` | LlmService + StreamLlmService | Java 不再持有 ChatModel |
| `service/mcp/` + `config/McpServerConfig` | MCP 旁路 nl2sql | 与主链路重复，下线 |
| `service/langfuse/` + `config/OpenTelemetryConfig` | 节点级追踪 | 追踪下沉到 Python（谁执行谁上报） |
| `prompt/` + `resources/prompts/*.txt` | 17 个 prompt 模板 | 提示词属于决策层 |
| `util/{FluxUtil,StateUtil,PlanProcessUtil,ChatResponseUtil,JsonParseUtil,MarkdownParserUtil,NodeBeanUtil,McpServerToolUtil}` | 图/SSE 工具 | 只服务已删代码 |
| `aop/NodeEntryLoggingAspect` | 节点切面 | 无节点可切 |
| `dto/prompt/*`(7) + `dto/planner/` + `bo/schema/{ResultBO,DisplayStyleBO}` | Agent 专用 DTO | 契约已迁到 Python |

## 30 秒版本

> 把"决策"从"事实"里剥出来：Java 只保留权限/租户/数据源/SQL 执行/落库 + 元数据管理，
> Python 负责意图、计划、SQL 生成、代码分析、总结。前端一行不改。
> 两个方向各一条 HTTP 通道：Python→Java 取事实（7 个能力接口），Java→Python 取推理（LLM 出口）。

## 三条不可让步的红线

1. **A 层协议不变**（前端不可改）——所有兼容成本压在 `SseProtocolAdapter` 一个类里。
2. **Agent 不持有事实**（无 JDBC、无鉴权）——边界是 7 个能力方法，由 `check_boundary.py` 在 CI 里守。
3. **执行权归持有凭证的一方**——`SqlGuard` 只在 Java，模型说什么都不影响"只能 SELECT"。

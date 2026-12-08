# 02 · 协议契约（冻结层）

> 这一层是**唯一不允许随手改**的东西。前端不能改，所以「浏览器 ↔ SpringBoot」的协议被冻结；「SpringBoot ↔ Agent」的协议是新增的，可以演进，但必须有版本号。

三层协议，两处边界：

```
Browser ──(A: 冻结, GraphNodeResponse/SSE)──> SpringBoot ──(B: 新增, agent-wire/1)──> Agent
                    │                              │
                    └──── 前端零改动 ───────────────┘   B 由 SseProtocolAdapter 单点翻译
```

## 1. A 层：浏览器契约（冻结，来自现有代码）

| 项 | 值 | 来源 |
| --- | --- | --- |
| 入口 | `GET /api/stream/search` | `GraphController#streamSearch` |
| 参数 | `agentId`, `conversationId`, `threadId?`, `query`, `humanFeedback`, `rejectedPlan`, `nl2sqlOnly`, `humanFeedbackContent?` | 同上 |
| 数据帧 | `data: {"agentId","threadId","eventType","stepId","attempt","nodeName","textType","text","error","complete"}` | `GraphNodeResponse` |
| 命名事件 | `complete`、`error` | `Constant.STREAM_EVENT_COMPLETE/ERROR` |
| `textType` 枚举 | `JSON / PYTHON / SQL / HTML / MARK_DOWN / RESULT_SET / TEXT` | `TextType` |
| `eventType` 枚举 | `NODE_OUTPUT / FINAL_ANSWER / HUMAN_FEEDBACK_REQUIRED` | `GraphEventType` |
| 停止 | `POST /api/stream/stop?conversationId&threadId` | `GraphController#stopStream` |
| 空帧过滤 | `eventType != NODE_OUTPUT` 或有 `text` 时才下发 | 现有 `filter(...)` |

**关键约束**：`EventSource` 只能发 GET、不能带自定义 header。所以**租户/用户身份不能由浏览器透传**，必须由网关从会话（Cookie/网关鉴权上下文）中取出，再作为内部字段传给 Agent。这是"Agent 侧不做鉴权"的物理前提。

## 2. B 层：网关 ↔ Agent（新，`agent-wire/1`）

### 2.1 下行：发起一次 run

```
POST /agent/v1/runs                     # 新建（等价于前端 humanFeedbackContent 为空的场景）
POST /agent/v1/runs/{threadId}/resume   # HITL 恢复
POST /agent/v1/runs/{threadId}/cancel   # 停止（对应 /api/stream/stop）
GET  /agent/v1/runs/{threadId}/state    # 运维排查：dump checkpoint 摘要
```

请求体（`RunRequest`）：

```json
{
  "protocol": "agent-wire/1",
  "agentId": "12",
  "conversationId": "c-9f1e",
  "threadId": "t-3a77",
  "tenantId": "tenant-01",
  "userId": "u-10086",
  "query": "对比近三年华东区各品类毛利率",
  "humanReview": true,
  "nl2sqlOnly": false,
  "traceId": "0af7651916cd43dd",
  "clientRequestId": "6f1c0a2b9d4e73a5c8b10f2d3e4a5b6c",
  "resume": null
}
```

`clientRequestId` 是**可选**的请求级幂等键，由网关派生（前端零改动）：
`SHA-256("run|agentId|conversationId|userId|query")` 截前 16 字节、32 位小写 hex
（`RemoteAgentRuntime.java:228-241`）。Agent 侧拿它拼 `idem:run:*` 做 `SETNX + EX 60`；
不传就跳过幂等，走原路径。**它不是 ID，别写进"五组 ID"里。**

`resume` 仅在 `/resume` 使用：

```json
{ "approved": false, "content": "第二个步骤不需要，改成按季度拆分", "rejectedPlan": true }
```

`traceId` 由网关生成（W3C traceparent 的 trace-id），全链路透传，用于把 Java 的 span 和 Python 的 checkpoint 串起来。

> **`tenantId` / `userId` / `traceId` 均为可选。** 浏览器 SSE（EventSource）带不了自定义 header，
> 网关未必能注入身份，因此 Java 侧只写非 null 字段，不要序列化成 `"tenantId": null`；
> Agent 侧把缺失的身份归一为空串（能力 API 只按 `agentId` 取上下文，不依赖租户字段）。
> 历史坑：曾把身份声明为必填 `str`，`null` 直接被 FastAPI 挡成 422，表现为「一发问就 agent unavailable」。

### 2.2 下行：Agent 返回的事件流

`Content-Type: text/event-stream`，`agent-wire/1` 定义了 6 种事件：

| event | data 关键字段 | 语义 |
| --- | --- | --- |
| `node.output` | `node`, `text`, `textType`, `stepId`, `attempt`, `seq` | 模型吐字 / 结构化产物（SQL、结果集） |
| `run.paused` | `threadId`, `reason=human_review`, `plan`, `seq` | 已挂起等待人工确认（图已 interrupt） |
| `human.required` | `threadId`, `plan`, `interruptId`, `seq` | 请求人工确认（与 paused 成对，前者给人看，后者给机读） |
| `run.completed` | `threadId`, `finalAnswer`, `usage`, `seq` | 正常结束 |
| `run.failed` | `code`, `message`, `retryable`, `seq` | 异常结束 |
| `heartbeat` | `ts`（**不带 seq**） | 15s 一次，防中间设备断连 |

统一信封（便于加字段不破坏兼容）：

```
event: node.output
data: {"v":1,"seq":42,"node":"planner","textType":"JSON","text":"{","stepId":"s-3","attempt":1}

```

`seq` 在**单 run 内严格递增**，token 帧与控制帧共用一条序列，心跳不占号。
网关按它做**帧级去重**（`seq <= lastSeq` 丢弃）与乱序/丢帧检测（跳号 `log.warn`），不参与渲染。
实现见 `SseProtocolAdapter.FrameDeduper`，语义见本文 §6。

### 2.3 映射表：B → A（`SseProtocolAdapter` 的唯一职责）

| B 事件 | A 事件 | 转换要点 |
| --- | --- | --- |
| `node.output` | 默认事件，`eventType=NODE_OUTPUT` | `agentId/threadId` 用**网关自己的上下文**覆盖，不信任 Python 回传；`text` 为空则丢弃 |
| `human.required` | 默认事件，`eventType=HUMAN_FEEDBACK_REQUIRED`，`text=""` | 依赖 A 层过滤规则「非 NODE_OUTPUT 允许空 text」 |
| `run.paused` | 命名事件 `complete` | 挂起也必须关流，否则前端一直转圈；两个事件分工：`human.required` 给人看（带 threadId），`run.paused` 给协议用（收尾） |
| `run.completed` | ① 默认事件 `eventType=FINAL_ANSWER` ② 命名事件 `complete` | 与原 `handleStreamComplete` 完全一致（先 FINAL_ANSWER 再 complete） |
| `run.failed` | 命名事件 `error` | `text = message`，`error=true` |
| `heartbeat` | 转 SSE 注释 `: ping` 下发 | **必须往下发一个元素**：注释不进 `EventSource.onmessage`，但能喂到网关的 `idleTimeout`。此前这里是"丢弃"，心跳被吞 → 45s 内没有业务事件就被判成 Agent 无响应 |

> **为什么不让 Python 直接吐 A 层格式？**
> 试过一版让 Python 直接产出 `GraphNodeResponse`，问题是：A 层有历史包袱（`nodeName` 是 Java 类名、`textType` 依赖 chunk 边界的状态机、空帧过滤规则），把这些塞进 Python 会让新服务一开始就背上一堆兼容代码。**翻译只放在一个类里，Python 侧保持干净**；等旧 runtime 下线，A 层的兼容逻辑可以整块删掉。

> **`nodeName` 必须翻译，不能透传。** Python 侧发的是 `NodeName`（`report` / `sql_generate` / `planner` …），
> 而 A 层是按 Java 类名硬编码的（`ReportGeneratorNode` / `SqlGenerateNode` / `PlannerNode`）：
> `ChatWorkflowTimeline.vue` 的 `NODE_LABEL_MAP` 用它取中文标签，`utils/reportTimeline.ts` 与
> `stores/chat.ts` 用它判断"这段 token 是不是报告正文"。漏了翻译不会报错，只会表现为
> **报告不再逐字流出、最终答案在 `run.completed` 时一次性出现**（token 照流，只是报告区收不到）。
> 映射表见 `SseProtocolAdapter.NODE_NAMES`，未收录的名字原样透传以兼容后端新增节点。

## 3. HITL 时序（最容易出错的一段）

LangGraph 静态 `interrupt_before` 与动态 `interrupt()` 两条路都验证过，本次选**动态 `interrupt()` + `Command(resume=...)`**：

- 静态方式（现有 Java 实现）语义是"在节点前暂停"，需要外部 `updateState` 注入 `HUMAN_FEEDBACK_DATA`，恢复时靠 `checkpoint.getNextNodeId()` 判断是否在等待——**暂停原因耦合在 checkpoint 内部结构上**，跨语言复刻极易踩坑。
- 动态方式把"暂停"变成节点内的一个值：`answer = interrupt(payload)`，恢复时 `Command(resume=answer)` 直接成为该调用返回值，**暂停/恢复对图结构透明**，也天然支持一个 run 内多处 HITL。

```
浏览器                SpringBoot                         Agent(FastAPI+LangGraph)
  │  GET stream/search   │                                      │
  ├─────────────────────>│  POST /agent/v1/runs                 │
  │                      ├─────────────────────────────────────>│ planner → plan.validated
  │                      │                                      │ human_review node: interrupt(payload)
  │                      │<── event: node.output (JSON 逐字) ────┤
  │<── data: {...} ──────┤<── event: human.required ────────────┤ 图挂起，checkpoint 落 Redis
  │                      │<── event: run.paused ────────────────┤
  │                      ├── 关闭上游流                            │
  │<── event: complete ──┤  (data: HUMAN_FEEDBACK_REQUIRED)      │
  │                      │                                      │
  │  GET stream/search   │                                      │
  │  threadId + 反馈内容  │                                      │
  ├─────────────────────>│ POST /runs/{threadId}/resume         │
  │                      ├─────────────────────────────────────>│ Command(resume={approved:true})
  │                      │                                      │ executor → sql_* → report
  │<── data: {...} ──────┤<── event: node.output ───────────────┤
  │<── complete ─────────┤<── event: run.completed ─────────────┤
```

**三条硬规则**：

1. **`threadId` 是恢复的唯一钥匙**。前端会在收到 `HUMAN_FEEDBACK_REQUIRED` 后把 `threadId` 带回来，因此 `human.required` 必须在 `complete` 之前发出，否则前端拿不到 threadId 就断了。
2. **`node.output` 里已经流过计划 JSON**，所以 `human.required` 不需要重复携带计划正文（避免前端渲染两次）。`run.paused` 里的 `plan` 仅供网关/运维读取。
3. **拒绝后回到 planner 而不是重新开 run**，`plan_repair_count` 累加，超过 3 次直接 `END`，与现有 `HumanFeedbackNode` 行为一致。

## 4. 取消、断连、超时

| 场景 | 处理 |
| --- | --- |
| 用户点"停止" | 前端 `POST /api/stream/stop` → 网关 `POST /agent/v1/runs/{id}/cancel` → Python `task.cancel()`；LangGraph 在最后一个成功节点保留 checkpoint，可恢复 |
| 浏览器断连 | Netty/WebFlux `doOnCancel` → 同上网关调用 cancel；Python 侧 SSE 生成器收到 `GeneratorExit` 兜底取消 |
| Agent 长时间无输出 | 网关 `timeout(45s)` 无事件 → 判死，发 `error` 事件；Python 侧 LLM 调用另有 `LLM_TIMEOUT` |
| 心跳 | Python 15s 一次 `heartbeat`，网关 `< 45s` 视为存活；nginx `proxy_read_timeout` 需远大于心跳间隔 |
| 判定位置 | `timeout` 必须套在**协议翻译之前**（原始 SSE 流上），判的是"上游有没有动静"；套在翻译之后会被心跳过滤吃掉，把慢节点误杀 |
| 中途重启（Agent 滚动发布） | run 状态在 Redis，网关重连后可用 `threadId` 恢复；**但用户已看到的 token 不会重放**，因此滚动发布要避免打散进行中的 run（见 03-rollout） |

## 5. 错误码（`run.failed.code`）

| code | 含义 | 网关行为 | 可重试 |
| --- | --- | --- | --- |
| `AGENT_TIMEOUT` | 单节点/整图超时 | 下发 error | 是（新 run） |
| `LLM_UPSTREAM_ERROR` | 模型 5xx / 限流 | 下发 error，提示稍后重试 | 是 |
| `LLM_AUTH_ERROR` | 模型凭证失效 | 下发 error + 告警 | 否 |
| `GATEWAY_CAPABILITY_ERROR` | 回调 Java 能力 API 失败 | 下发 error | 是 |
| `PLAN_INVALID` | 计划连续校验失败 | 下发 error | 否（转人工） |
| `SANDBOX_ERROR` | Python 沙箱不可用 | 降级为"仅 SQL + 报告" | 视情况 |
| `INTERNAL` | 未分类 | 下发 error + 告警 | 否 |

约定：**`run.failed` 之后绝不补 `complete`**，反之亦然。前端 `isCompleted` 只能被置一次。

## 6. 幂等与去重

> **实现状态（2026-12-01 核对）**：帧级去重、请求级幂等、resume 幂等**三项都已实现**。
> 下面按"防什么"分开写，三者互不替代。

- ✅ **帧级去重**：`seq` 单 run 内严格递增，**覆盖所有业务帧**（`node.output` / `human.required` /
  `run.paused` / `run.completed` / `run.failed`；心跳不占号）。网关 `SseProtocolAdapter.FrameDeduper`
  记 `lastSeq`，`seq <= lastSeq` 丢弃、跳号 `log.warn`；终态帧另有 `terminate()` 只放行一次。
  生产端见 `events.py:35,49,65,71,76,87`，消费端见 `SseProtocolAdapter.java:127,144,187`。
- ✅ **请求级幂等（`/runs`）**：请求体新增可选字段 `clientRequestId`（`wire.py:RunRequest`）。
  **键由网关派生、前端零改动**：`SHA-256("run|agentId|conversationId|userId|query")` 取前 16 字节
  （`RemoteAgentRuntime.java:228-241`），由 `payload()` 写进 body（`:194-198`）。
  Agent 侧键格式 `idem:run:{agentId}:{conversationId}:{clientRequestId}`，
  `SETNX + EX 60` 抢窗口（`idempotency_repository.py:101,133`），没抢到返回 **409**
  （`runs_controller.py:62-68`）。**缺 `clientRequestId` 时不做幂等**，兼容老网关与手 curl。
- ✅ **resume 幂等（`/resume`）**：键是 `idem:resume:{threadId}:{clientRequestId}`（`idempotency_repository.py:141`）。
  刻意**不只用 `threadId`**：先否决、再改主意重新确认是两次不同意图，共用一把锁会把第二次挡掉。
  网关侧 resume 的派生串是 `"resume|threadId|rejectedPlan|humanFeedbackContent"`。
- **409 怎么到前端**：Java 侧在 `bodyToFlux()` **之前**拦 409（`RemoteAgentRuntime.java:165-169`）。
  不拦的话，409 的 JSON body 会先被 SSE 解码器判成 `UnsupportedMediaType`，
  用户看到"Agent 服务调用失败"，和"服务挂了"不可区分。
- **故障策略 fail-open**：Redis 不可用时放行 + WARNING，降级为进程内字典（多副本失效）。
  启动日志打 `idempotency backend = redis|memory|disabled`（`main.py`）。

### 6.1 已知边界

| 场景 | 行为 | 说明 |
| --- | --- | --- |
| 用户 60s 内**故意**重问同一句 | 被 409 挡掉 | 派生键的必然代价；此时上一次本就没跑完 |
| 同一 `conversationId` 换 `agentId` 再问 | 放行 | `agentId` 在键里，是不同数据源 |
| 改一个字再问 | 放行 | `query` 参与派生 |
| Redis 抖动 | 放行 | fail-open；兜底是 `max_concurrent_runs` 的 429 |
| 并发打满 429 | 窗口**还回去** | 否则用户被自己锁 60s（`runs_controller.py:72-77`） |

## 7. 版本与兼容

- 请求体 `protocol: "agent-wire/1"`；Python 侧用 pydantic `Literal` 校验，不匹配直接 400。
- 加字段：只加不改，接收方 `extra="ignore"`。
- 改语义：升 `protocol` 到 `agent-wire/2`，网关按 `protocol` 分流两套 adapter。
- **A 层永不变更**（前端不可控），所有兼容成本都压在 adapter 内。

## 8. C 层：反向能力（Java → Python）

> **编号口径提醒**：本文档按"A 层 / B 层 / 反向能力"叙述，把这条反向 LLM 调用记作 **C 层**；
> 项目里更常用的是四通道编号：**A（浏览器→Java 的 SSE）、B（Java→Python 的 run 请求）、
> C（Python→Java 的 7 个能力接口）、D（Java→Python 的反向 LLM 出口）**。
> **两处指的是不同东西，对外统一用四通道口径**：C = 能力回调，D = 模型出口。本节讲的是 **D 通道**。

前两节都是"Java 调 Python 跑分析"，但还有一类调用方向相反：**Java 的业务侧需要一次 LLM 推理**。
当前唯一的场景是会话标题生成（`SessionTitleService`）。

```
POST /agent/v1/capabilities/llm/complete
Header: X-Agent-Service-Token: <agent.runtime.serviceToken>

{
  "system": "你是会话标题生成器…",
  "user": "<用户第一条输入>",
  "temperature": 0.2,          // 可选
  "maxTokens": 32,             // 可选
  "modelSpec": {               // 可选；缺省用 Agent 本地兜底配置
    "baseUrl": "https://…", "apiKey": "sk-…", "model": "qwen-max", "maxTokens": 2000
  }
}

200 { "text": "上月GMV分析", "usage": {"promptTokens": 120, "completionTokens": 8, "totalTokens": 128, "calls": 1}, "error": null }
200 { "text": "", "usage": {...}, "error": "MODEL_NOT_CONFIGURED" }
```

三个刻意的设计：

1. **失败返回 `200 + error`，不是 5xx**。调用方都是非关键路径，看到 `error` 自己降级即可；
   抛 5xx 会触发 WebClient 重试/熔断，把"一次标题失败"放大成"网关可用性事件"。
2. **不设超时、不重试**。超时归调用方（Java 侧 15s），Python 再设一层会让"谁先掐的"说不清。
3. **不需要第二套凭据**。Java 本来就是 Agent 的调用方，反向复用同一个 `X-Agent-Service-Token`。

> 为什么不让 Java 直接引 spring-ai：一旦 Java 保留 ChatModel，"模型在哪里"就有两个答案。
> 运营在管理端切模型只改得动一边，而这种"部分生效"不会报错，只会表现为"某天开始标题变难看了"。


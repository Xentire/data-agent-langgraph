# HITL 链路验证手册（照着跑一遍）

> 目标：把「计划 → 挂起 → 人工决策 → 恢复/重规划」这条链跑通，并能解释每一步为什么这样。
> 四个层级，**从 L0 开始**：L0 不用装任何东西，10 秒出结果；L3 才是点鼠标。

---

## 0. 这条链路长什么样

```
用户提问(humanReview=true)
      │
      ▼
 intent → evidence → query_enhance → schema_recall → table_relation → feasibility
      │
      ▼
   planner ──► plan_validate ──(规则不过)──┐
                    │                     │
              (规则通过)                  └──► 回 planner（≤3 次）
                    ▼
            ┌─── human_review ───┐  ◄── interrupt(payload)
            │                    │       图在此挂起，checkpoint 落 Redis
   approved │                    │ rejected
            ▼                    ▼
        executor             回 planner（把你的话当修复建议）
            │
   SQL/Python 分步执行 → report → final_answer
```

**三个开关，缺一个都不挂起：**

| # | 开关 | 位置 | 默认 |
|---|---|---|---|
| 1 | 请求里 `humanReview: true` | `wire.py:67` | `False` |
| 2 | 网关下发的 `humanReviewDefault` | **Java 侧写死 `false`**（`DefaultAgentCapabilityFacade:134`） | `False` |
| 3 | 不能是 `nl2sqlOnly` | `run_service.py:232` `human_review and not nl2sql_only` | — |

> 第 2 条要注意：**没有配置项能默认打开 HITL**，Java 那个位置传的是字面量 `false`。
> 所以要挂起，只能靠前端勾选或请求参数。这不算缺陷（HITL 本就该按次选择），但你得知道。

---

## 1. L0：10 秒验证图语义（**先跑这个**）

不用起 Redis、不用起 Java、不用真模型——测试里用 `GenericFakeChatModel` 按脚本回话。

```bash
cd agent-service
pip install -e ".[dev]"          # 首次才需要
python -m pytest tests/test_graph_hitl.py -v
```

实测（2026-11-09 本机）：**3 passed in 3.56s** ——耗时全部在起图和 fake 模型上，没有网络、没有 Redis。
其中 2 个是 HITL 主链路，第 3 个 `test_chitchat_ends_without_touching_schema` 是"寒暄不挂起"的对照。

这两个用例实际上验证了四件事，你对着代码看：

| 断言 | 在验证什么 |
|---|---|
| `snapshot.next` 非空 | 图真的挂在 `human_review`，而不是静默走完了 |
| `gateway.sql_calls == 0` | **人工确认之前一条 SQL 都没执行**——这是 HITL 的意义所在 |
| 恢复后 `sql_calls == 1`、`final.values["report"]` 非空 | 恢复真的从断点继续，而不是重跑一遍 |
| 拒绝后 `plan_repair_count == 1` 且再次挂起 | 拒绝 → 回 planner 重写 → 再问人，闭环成立 |

> 如果你只想确认"代码是对的"，到这里就结束了。下面三层是验证"服务把它暴露出去之后还是对的"。

---

## 2. L1：直连 Python，看真实 SSE 帧

### 2.1 前置检查（三件事）

```bash
cd agent-service
cat .env | grep -E "SERVICE_TOKEN|CHECKPOINT|REDIS_URL"
```

| 项 | 要求 | 不满足会怎样 |
|---|---|---|
| `AGENT_GATEWAY_SERVICE_TOKEN` | 下面 curl 的 `X-Agent-Service-Token` 必须与它**完全一致** | 一律 401 `invalid service token` |
| `AGENT_CHECKPOINT_BACKEND` | `redis` 或 `memory` | — |
| Redis 镜像 | 若用 `redis`，**必须是 `redis/redis-stack`**（要 RedisJSON + RediSearch） | 普通 redis 启动就报错，`AsyncRedisSaver` 建索引失败 |

> **第一次跑强烈建议**：`AGENT_CHECKPOINT_BACKEND=memory`。
> 代价是重启即丢、且只能单 worker（`uvicorn` 不要加 `--workers`），但能排除 Redis 这一整类问题。
> 验证通过后再切回 `redis` 复跑一次，确认生产路径也通。

### 2.2 发起（带 humanReview）

```bash
curl -N -X POST http://localhost:8090/agent/v1/runs \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "query":"统计各品类销售额","humanReview":true}'
```

`curl -N` 必须加（关掉 curl 自己的缓冲），否则你会以为没有流。

### 2.3 预期输出（关键三帧）

```text
event: node.output
data: {"v":1,"seq":1,"node":"intent","text":"analysis",...}

... 中间若干 node.output（证据/召回/可行性/规划）...

event: human.required
data: {"v":1,"threadId":"c1","plan":{"thought_process":"...","execution_plan":[...]},"interruptId":"..."}

event: run.paused
data: {"v":1,"threadId":"c1","reason":"human_review","plan":{...}}
```

**两帧的顺序是刻意的**（`events.py:60-65`）：`human.required` 先发，前端要靠它拿到 `threadId`；`run.paused` 后发，表示流可以安全关闭。**顺序反了前端就拿不到 threadId，resume 无从下手。**

然后连接关闭（不是断网，是正常结束）。中间如果隔了 15 秒没节点输出，会插 `event: heartbeat`，这是正常的。

### 2.4 确认挂起状态（运维视角）

```bash
curl http://localhost:8090/agent/v1/runs/c1/state \
  -H 'X-Agent-Service-Token: dev-service-token'
```

```json
{"threadId":"c1","nextNodes":["human_review"],"paused":true,
 "plan":{...},"currentStep":0,"totalSteps":2,"updatedAt":...}
```

- `paused` 的定义就是 `bool(next_nodes)`（`checkpoint_repository.py:53`）——**"没跑完"和"在等人"在实现上是同一个信号**，靠业务区分。
- `nextNodes` 是 `["human_review"]` 就说明确实挂在审核节点；如果是别的节点，说明挂在了别处（多半是异常）。

### 2.5 恢复：两种走法

**① 同意（继续执行）**

```bash
curl -N -X POST http://localhost:8090/agent/v1/runs/c1/resume \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "resume":{"approved":true,"content":"","rejectedPlan":false}}'
```

预期：继续输出 `sql_generate` / `semantic_check` / `sql_execute` 的 `node.output`，最后

```text
event: run.completed
data: {"v":1,"threadId":"c1","finalAnswer":"...","usage":{"calls":N,"totalTokens":M}}
```

**② 拒绝（回 planner 重写）**

```bash
curl -N -X POST http://localhost:8090/agent/v1/runs/c1/resume \
  -H 'Content-Type: application/json' \
  -H 'X-Agent-Service-Token: dev-service-token' \
  -d '{"agentId":"1","conversationId":"c1","tenantId":"t1","userId":"u1",
       "resume":{"approved":false,"content":"第二步不需要，改成按季度拆分","rejectedPlan":true}}'
```

预期：**不是报错，而是再次出现 `human.required`**——planner 拿着你这句话重写计划，然后又来问你一次。
`state` 里 `planRepairCount` 变成 1。连续拒绝超过 3 次（`planning_edges.py:27` 的 `MAX_HUMAN_REJECT`）才会 `END`。

> `content` 会进入 `plan_error`，成为下一轮 planner 的修复建议（`human_review_node.py:72`）。
> 这就是 HITL 和"同意/取消"弹窗的本质区别：**人的判断被灌回模型**，不是二选一。

---

## 3. L2：走 Java 网关（验证协议翻译）

前端只认 Java 那一层，所以这一层必须单独验。

### 3.1 发起

```bash
curl -N "http://localhost:8065/api/stream/search?agentId=1&conversationId=c1&query=%E7%BB%9F%E8%AE%A1%E5%90%84%E5%93%81%E7%B1%BB%E9%94%80%E5%94%AE%E9%A2%9D&humanFeedback=true"
```

注意这里是 **GET + query 参数**（`EventSource` 只支持 GET），参数名是 `humanFeedback` 不是 `humanReview`——`GraphController:78` 收下后由 `RemoteAgentRuntime:179` 翻译成 `humanReview`。

预期：流在计划出来后停止，最后一个事件是 `complete`（`SseProtocolAdapter:123` 把 `run.paused` 映射成命名事件 `complete`，**目的是让前端关流，否则一直转圈**）。

### 3.2 恢复（**这一步有个坑，必须知道**）

```bash
curl -N "http://localhost:8065/api/stream/search?agentId=1&conversationId=c1&query=%E7%BB%9F%E8%AE%A1%E5%90%84%E5%93%81%E7%B1%BB%E9%94%80%E5%94%AE%E9%A2%9D&humanFeedback=true&humanFeedbackContent=Accept&rejectedPlan=false"
```

**掉坑点：`AgentRunContext.resuming()` 的判定是 `humanFeedbackContent` 非空**（源码注释写得很清楚）。

```java
public boolean resuming() {
    return humanFeedbackContent != null && !humanFeedbackContent.isBlank();
}
```

所以：

| 你发的 | 结果 |
|---|---|
| `humanFeedbackContent=Accept` | ✅ 走 `/resume`，从断点继续 |
| 不带 `humanFeedbackContent` | ❌ **不会 resume**，会当成一次全新的 run 重新跑——而且因为 `conversationId` 相同，checkpoint 被覆盖，之前的挂起状态就没了 |
| `humanFeedbackContent=`（空串） | ❌ 同上 |

前端为什么没踩这个坑：`chat.ts:589` 写的是 `humanFeedbackContent: content || 'Accept'`——**用户什么都不填时兜一个 `'Accept'`**，就是为了让 `resuming()` 为真。

### 3.3 拒绝

```bash
curl -N "http://localhost:8065/api/stream/search?agentId=1&conversationId=c1&query=xxx&humanFeedbackContent=%E6%94%B9%E6%88%90%E6%8C%89%E5%AD%A3%E5%BA%A6%E6%8B%86%E5%88%86&rejectedPlan=true"
```

`approved = !rejectedPlan`（`RemoteAgentRuntime:185`），所以 `rejectedPlan=true` 就是拒绝。

### 3.4 这一层能看到什么、看不到什么

| 事件 | 经 Java 后 |
|---|---|
| `human.required` | 变成 `eventType=HUMAN_FEEDBACK_REQUIRED`，但**payload 里的 plan 被丢掉了**（`SseProtocolAdapter:122` 传的是空 message + null data） |
| `run.paused` | 变成命名事件 `complete` |
| `heartbeat` | 转成 SSE 注释 `: ping` |

> **所以想看计划内容，只能直连 Python（L1）或查 `GET /runs/{id}/state`。**
> 这不是 bug 吗？算一个已知缺口——前端目前也不需要它（弹窗不展示计划，只问同意/拒绝）。但如果要做"展示计划让用户逐条改"，这里必须补 payload。

---

## 4. L3：前端点鼠标（最接近用户视角）

### 4.1 一句话回答"是不是按那个按钮就行"

**不是。按 `人工反馈` 只是把开关打开，不会立刻弹任何东西。**

它的作用等于给请求加一个参数 `humanFeedback=true`；真正的反馈界面要等**计划生成完、流停下之后**才出现。

### 4.2 完整操作（点鼠标版）

| 步 | 你做什么 | 界面应该变成什么样 |
|---|---|---|
| 1 | 确认三端都在跑：Python `8090`、Java `8065`、前端 | 能正常对话 |
| 2 | 点输入框左下 **`人工反馈`** 芯片（图标 `mdi-account-check-outline`） | 芯片变蓝/高亮；`onNl2sqlChange` 保证它和 `仅NL2SQL` 互斥——**勾了 `仅NL2SQL` 会被自动取消** |
| 3 | 提一个**能规划出多步**的分析问题，比如截图里那句「分析上月各产品的销售增长情况」 | 时间线依次出现：意图识别 → … → 制定计划 → 计划校验 |
| 4 | **等**。到"计划校验"之后流会停 | 时间线停止增长、流结束；**不会**出现"人工反馈"这个节点（见 4.3） |
| 5 | 输入框位置向上滑出面板：⚠ **请确认执行计划** + 一个输入框（placeholder：「输入您的反馈意见（留空表示接受计划）」）+ 两个按钮 | 此时输入框变灰不可用，**只有面板能点**（见 4.3 第 3 条） |
| 6a | 直接点 **`接受计划`** | 面板消失，流继续：执行计划 → SQL 生成/执行 → 报告 |
| 6b | 在输入框写意见，再点 **`拒绝重规划`** | 通知重新规划，**会再次弹同一个面板**（这次是改过的计划），最多连续 3 次 |

对应代码：面板在 `ChatInputArea.vue:147-168`，两个按钮分别调 `store.submitFeedback(false, 内容)` / `submitFeedback(true, 内容)`，实现在 `chat.ts:582-592`。

### 4.3 三个"你以为会发生、其实不会"的点

| # | 你的预期 | 实际行为 | 为什么 |
|---|---|---|---|
| 1 | 按按钮 → 立刻弹确认框 | 按按钮只是打开开关；**要等计划出来、流停下**才弹 | 面板在流结束回调里才置 `showHumanFeedback=true`（`chat.ts:521`），而挂起点在 planner 之后 |
| 2 | 时间线会显示一个"人工反馈"节点 | **不会**。你会觉得"跑到计划校验就停了" | `human.required` 经 Java 适配器后 `nodeName` 是 **null**（`SseProtocolAdapter:182-191` 的 `plain()` 没设 nodeName），前端拿到只有 `eventType`，直接 `return`，不入时间线（`chat.ts:413-416`）。时间线里那条 `HumanFeedbackNode: 人工反馈` 标签在这条路径上是空转的 |
| 3 | 停住了 = 卡死/超时 | 输入框变灰、时间线不动，都是设计如此 | `chat.ts:521-526`：只有在**有**人工反馈时走 `showHumanFeedback=true` 分支，**不重置 `isStreaming`**；输入区 `:disabled="isStreaming \|\| showHumanFeedback"`，所以只有面板可点 |

> 第 2 条是这次读代码才确认的：之前文档里写"能看到 `HumanFeedbackNode`"是错的，已改。
> 想让时间线真的显示这个节点，得让 Java 在 `plain()` 里补上 `nodeName=HumanFeedbackNode`——一行改动，但会动前端契约，先别急着改。

### 4.4 两个实操陷阱

**① 拒绝时留空 = 没给建议**

按钮把内容兜成 `'Accept'`（`chat.ts:589` `content || 'Accept'`），所以拒绝时留空，planner 收到的修复建议字面就是 `"Accept"`——等于什么都没说，它会原样再生成一版相似的。

> **拒绝一定写具体意见**，例如"第二步不需要，改成按季度拆分""不要用同比，改成环比"。

**② 寒暄类问题不会挂起**

`intent == chitchat` 时图直接 END（`prepare_edges.route_after_intent`），压根到不了 human_review。验证要用真分析题。

### 4.5 面板没弹出来时的排查顺序

| 查什么 | 怎么查 | 说明 |
|---|---|---|
| 1. 请求带没带参数 | 浏览器 Network → `stream/search` 的 Query String 里找 `humanFeedback=true` | 没有就是芯片没生效（或多点了一下取消掉了） |
| 2. 后端收没收到 | Java 日志 `client subscribed`；Python 日志找 `human_review` | — |
| 3. 流停在哪 | 看最后一个 `node done: xxx` 的节点名 | 停在 `plan_validate` 说明没进 human_review；停在别的说明挂在了异常处 |
| 4. 到底有没有挂起 | 直接 `GET http://localhost:8090/agent/v1/runs/<threadId>/state`（带服务令牌），看 `paused` 和 `nextNodes` | `nextNodes=["human_review"]` 才是真挂起 |
| 5. 计划是不是没生成 | 问的问题太简单/太模糊，planner 没产出 | 换一个明确的多步问题 |

> 最快的定位办法就是第 4 步：**`/state` 是唯一能确认"真挂起了"的地方**，前端看起来都一样（都是停住）。

---

## 5. 五个必踩的坑（按踩中概率排序）

| # | 现象 | 原因 | 处理 |
|---|---|---|---|
| 1 | 走 Java 恢复时，流从头重跑了一遍 | `humanFeedbackContent` 为空 → `resuming()=false` | 带非空内容，哪怕就一个 `Accept` |
| 2 | 请求 401 `invalid service token` | `X-Agent-Service-Token` ≠ `AGENT_GATEWAY_SERVICE_TOKEN` | 看 `.env`，别用 README 里的 `dev-service-token` 想当然 |
| 3 | 启动就报 Redis 索引错误 | 用的是普通 `redis` 镜像，缺 RedisJSON/RediSearch | 换 `redis/redis-stack`，或先 `AGENT_CHECKPOINT_BACKEND=memory` |
| 4 | 不挂起，一路跑完 | ①没带 `humanReview` ②带了 `nl2sqlOnly` ③问的是寒暄（intent=chitchat 直接 END） | 三个开关逐个查 |
| 5 | memory 后端下 resume 报"没找到状态" | 重启过 / 多 worker 不共享内存 | 单 worker + 不重启，或切 redis |

---

## 6. 验证清单（逐项打勾）

- [ ] `pytest tests/test_graph_hitl.py -v` → 2 passed
- [ ] L1 发起后能看到 `human.required` + `run.paused` **两帧，且顺序正确**
- [ ] 挂起期间 `GET /state` 返回 `paused=true`、`nextNodes=["human_review"]`
- [ ] 挂起期间 SQL **没有**被执行（看日志里没有 `sql_execute` 的 node done）
- [ ] `approved=true` 恢复 → 继续到 `run.completed`，有 `finalAnswer`
- [ ] `approved=false` + content 恢复 → **再次 `human.required`**，且 `planRepairCount=1`
- [ ] 走 Java 的 `humanFeedback=true` → 流以 `complete` 结束（不是超时）
- [ ] 走 Java 恢复时漏掉 `humanFeedbackContent` → 能复现"从头重跑"这个坑（踩一次才记得住）

---

## 7. 这条链路的 3 分钟讲法

> "HITL 这里没有用 `interrupt_before`，用的是节点里的 `interrupt(payload)`。
>
> 区别在于：`interrupt_before` 是'进节点前暂停'，恢复时得读 checkpoint 的 `next` 才知道从哪继续——跨语言复刻（原来 Java 里有一套 `HumanFeedbackNode`）极容易写错，而且一个节点只能有一个暂停点。
>
> `interrupt()` 是**节点内的一个值**：图在这里挂起、checkpoint 落 Redis、HTTP 连接可以安全关掉；恢复时 `Command(resume=...)` 的载荷**直接成为 `interrupt()` 的返回值**。语义变成'这个函数返回什么由人决定'，不需要理解 checkpoint 的内部结构，框架升级也不用改。
>
> 拒绝路径是关键设计：不是简单取消，而是把用户原话写进 `plan_error`，回到 planner 重写计划，然后**再问一次人**。这样人的判断是被灌回模型的，而不是二选一。上限 3 次，防止无限来回。
>
> 验证上做了两层：一层是全离线的 `test_graph_hitl.py`，用 `GenericFakeChatModel` 按脚本回话，断言'挂起时 SQL 调用数为 0'、'恢复后报告非空'、'拒绝后修复计数 +1'；另一层是走真实服务的 SSE，确认 `human.required` 必须先于 `run.paused` 发——顺序反了前端就拿不到 threadId，resume 就无从下手。"

这段里有两个"只有真跑过才知道"的细节：**顺序**和**挂起时 SQL 数为 0**。这两点比背 `interrupt` 的定义值钱。

# 03 · 切换方案：一次性切干净（无灰度）

> 结论先行：**这个项目没有线上流量，所以不做灰度。**
> 灰度是给"删错了会掉用户"的场景准备的保险；在一个可以直接 `git checkout` 回滚的仓库里，
> 保留双链路只会让两套代码互相污染，拖慢后续所有改动。
>
> 下面的灰度方案设计记录在文末"附录"，只作为历史设计保留——代码里已经没有这些开关。

## 1. 为什么这次不要灰度

灰度方案有三个隐含前提，本项目一个都不成立：

| 前提 | 本项目实际情况 |
| --- | --- |
| 有真实流量，出问题会立即影响用户 | 本地/开源仓库，没有生产流量 |
| 老链路必须一直可用，才能当兜底 | 老链路就是这次要删的东西，留着等于没删 |
| 回滚成本高（DB 迁移、数据不可逆） | 纯代码改动，`git revert` 分钟级恢复 |

真正需要灰度的场景是"**新旧实现都要在线，且不能同时存在两套状态**"。
这里新旧实现覆盖的是同一份无状态计算，双跑只会带来两个额外成本：

- 每次改 prompt / 改节点，都要在 Java 和 Python 各改一遍（很快就没人改了）；
- 灰度粘性、降级边界、协议双写这些代码，占用的心智比它们保护的东西更多。

## 2. 实施顺序（已执行）

顺序不能反：**先接线，再删代码**。反过来的话，中间任何一步都会得到一个"能编译但跑不通"的状态，
而那种状态最难排查——你不知道是自己的接线错了，还是删漏了什么。

### 第一步：把 4 个空实现接上（`capability/`）

| 能力 | 复用 | 关键约束 |
| --- | --- | --- |
| `recallSchema` | `AgentDatasourceMapper#selectActiveDatasourceIdByAgentId` + `SchemaService#getTableDocumentsByDatasource` / `getColumnDocumentsByTableName` / `buildSchemaFromDocuments` + `SchemaTextBuilder` | 召回为空要返回空文本而不是抛错，让 Agent 区分"库是空的"和"问题与库无关" |
| `recallKnowledge` | `AgentVectorStoreService#getDocumentsForAgent`（businessTerm / agentKnowledge） | 一类检索失败只降级该类证据，不中断链路 |
| `executeSql` | `DatabaseUtil#getAgentDbConfig` / `getAgentAccessor` + `Accessor#executeSqlAndReturnObject` | **先 `SqlGuard` 再连库**；行数上限、超时上限、敏感列脱敏 |
| `executePython` | `PythonCodeExecutorService#runTask(TaskRequest)` | 依赖白名单不给 Agent，属于沙箱策略 |

同时新增**反向出口**：`llm/LlmCapabilityClient` + Agent 侧 `/agent/v1/capabilities/llm/complete`，
把 `SessionTitleService` 从"Java 自己持 ChatModel"改成"回调 Python"。

### 第二步：删 Java 端 Agent 代码

按"谁只被 Agent 用"来判定，一次删干净（清单见 [README](./README.md#被删掉的-java-代码约-60-个文件)）。
删完立刻 `mvn test-compile`，让编译器告诉你有没有漏：

```
workflow/(27) → service/{graph,nl2sql,llm,mcp,langfuse}/(12) → prompt/(3)
→ util 中只服务图执行的 8 个 → aop/NodeEntryLoggingAspect → config/{McpServer,OpenTelemetry}Config
→ resources/prompts/(17) → 对应的测试
```

### 第三步：单链路化网关

- 删 `AgentRuntimeRouter` / `GrayRouter` / `AgentRunStickyStore` / `LegacyGraphRuntime` / `AgentRuntime`
  （只有一个实现时，接口与路由都是纯粹的间接层）；
- `GraphController` 直接注入 `RemoteAgentRuntime`，并把 `AgentRuntimeUnavailableException`
  翻译成一条前端认识的 `error` 事件——**没有兜底之后，静默失败比报错危险得多**；
- `pom.xml` 移除 `spring-boot-starter-data-redis`（只为灰度粘性引入）。

## 3. 验收清单

| 项 | 命令 / 判据 | 本次结果 |
| --- | --- | --- |
| 后端编译 | `mvn -pl data-agent-management -am test-compile` | ✅ BUILD SUCCESS |
| 后端 Checkstyle | 同上（validate 阶段） | ✅ 0 violations |
| 后端单测 | `mvn -pl data-agent-management test` | ✅ 1289 passed |
| Agent 单测 | `pytest -q` | ✅ 90 passed |
| 前端单测 | `pnpm test:unit` | ✅ 17 passed（6 个测试文件） |
| 分层边界 | `python scripts/check_boundary.py` | ✅ 66 文件通过 |
| Java 无推理调用 | `grep -r "ChatClient\|ChatModel" src/main` | 仅剩 EmbeddingModel（向量化，非推理） |
| 网关新代码有测试 | `agentruntime/**` 下 5 个测试类（59 用例） | ✅ 协议映射 / HMAC 鉴权 / SQL 闸门 / 调用链 / 幂等 |
| 前端契约 | 前端零改动；`/api/stream/search` 参数与事件名不变 | ✅ |

## 4. 回滚

只有一种回滚：**代码回滚**。

```bash
git revert <本次改动提交>      # 或 git checkout <基线commit> -- data-agent-management
```

没有数据回滚要处理：删除的都是代码与 prompt 资源，数据库表结构未动。
Agent 侧 Redis 里的 checkpoint / 记忆是新增 key，回滚后不再被读取，按 TTL 自然过期。

## 5. 已知遗留（不阻塞，但要心里有数）

1. **模型配置读取路径变了**：以前 Java 从 `Environment`（`spring.ai.openai.*`）兜底，
   现在统一走 `model_config` 表。**首次启动必须在管理端激活一个 CHAT 模型**，否则 Agent 会拒绝执行。
2. **会话级清理不再跨服务**：删除会话只软删数据库行；Agent 侧状态按 TTL（默认 24h）过期。
   刻意不引入"删会话 → 调 Agent 清 Redis"的跨服务调用，避免纯 DB 操作变成可能失败的分布式操作。
3. **Langfuse 追踪已下线**：Java 侧不再上报节点级 span。要恢复追踪应在 Python 侧接
   LangChain callback / OTLP exporter（谁执行谁上报），而不是回到 Java。
4. **`/nl2sql` MCP 旁路已删除**：前端 `nuxt.config.ts` 里仍留着 `/nl2sql/**` 的反代规则，
   属于无害残留（前端本次不改），后续可一并清理。

## 附录：如果确实需要灰度（历史设计）

这套设计实现过、验证过，但最终删掉了。保留在这里是因为"切换期间怎么保证不出事"是这个改造绕不开的问题，
而"当时做了灰度、后来因为项目没有真实流量而删掉"这个结论，比"没考虑过"更完整。

| 阶段 | 动作 | 回滚 | 用户影响 |
| --- | --- | --- | --- |
| P0 只做加法 | 新增 `agent-service` 与 `agentruntime`，业务代码不动 | 不部署 | 无 |
| P1 影子校验 | `mode=LEGACY` + 协议回放对比，不发前端 | 关 `enabled` | 无 |
| P2 内部白名单 | `mode=GRAY`，仅内部 agent 走新链路 | 清空白名单 | 仅内部账号 |
| P3 按会话分桶 | 稳定哈希 + Redis 粘性 `agent:route:{conversationId}` 24h | 比例调 0 | 部分用户 |
| P4 全量 | `mode=REMOTE` | 回 LEGACY | 全部 |

关键约束（当时的设计）：

- **分桶键用 conversationId 而不是 userId**：同一个会话前后两次提问必须落在同一侧，
  否则用户会看到"上一句用旧模型、下一句用新模型"的两段分析；
- **降级只允许发生在首帧之前**：已经吐过 token 再切老链路，前端按 node 累加会出现内容穿插；
- **两侧 cancel 都要调**：调用方不知道这个 thread 当初被路由到哪一侧，而 cancel 本身幂等。

/*
 * Copyright 2024-2026 the original author or authors.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package com.alibaba.cloud.ai.dataagent.agentruntime;

// New file in the DataAgent derivative (Copyright 2026 xentire). See NOTICE and docs/ATTRIBUTION.md.

import com.alibaba.cloud.ai.dataagent.enums.GraphEventType;
import com.alibaba.cloud.ai.dataagent.enums.TextType;
import com.alibaba.cloud.ai.dataagent.vo.GraphNodeResponse;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import reactor.core.publisher.Flux;

import java.util.Map;

/**
 * 协议翻译器：{@code agent-wire/1} → 前端冻结契约（{@code GraphNodeResponse}）。
 *
 * <p>
 * 这是整个重构里**唯一**允许出现"两套协议字段"的类。把它做成一个纯函数（输入 SSE 帧，输出 SSE 帧），
 * 好处是：
 * <ul>
 * <li>可单测：不需要启动 Spring、不需要真模型；</li>
 * <li>可下线：等 `agent-wire/2` 上线，删掉这个类换成新 adapter 即可；</li>
 * <li>可演进：`agent-wire/2` 只需要再加一个 adapter，两者按 protocol 字段分流。</li>
 * </ul>
 *
 * <p>
 * 映射规则（与 docs/refactor/02-protocol.md 保持一致）：
 * <table>
 * <tr><th>agent-wire/1</th><th>前端契约</th></tr>
 * <tr><td>node.output</td><td>默认事件，eventType=NODE_OUTPUT</td></tr>
 * <tr><td>human.required</td><td>默认事件，eventType=HUMAN_FEEDBACK_REQUIRED</td></tr>
 * <tr><td>run.paused</td><td>命名事件 complete（挂起也必须让前端关流，否则会一直转圈）</td></tr>
 * <tr><td>run.completed</td><td>FINAL_ANSWER + complete</td></tr>
 * <tr><td>run.failed</td><td>命名事件 error</td></tr>
 * <tr><td>heartbeat</td><td>转 SSE 注释 {@code : ping}（保活，且重置网关空闲计时）</td></tr>
 * </table>
 *
 * @author refactor
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class SseProtocolAdapter {

	private static final String EVT_NODE_OUTPUT = "node.output";

	private static final String EVT_HUMAN_REQUIRED = "human.required";

	private static final String EVT_RUN_PAUSED = "run.paused";

	private static final String EVT_RUN_COMPLETED = "run.completed";

	private static final String EVT_RUN_FAILED = "run.failed";

	private static final String EVT_HEARTBEAT = "heartbeat";

	/**
	 * Agent 侧节点名（snake_case）→ 前端冻结契约里的节点名（原 Java 类名）。
	 *
	 * <p>
	 * 前端不是按名字简单展示：{@code ChatWorkflowTimeline.vue} 的 {@code NODE_LABEL_MAP} 按类名取
	 * 中文标签与图标，{@code utils/reportTimeline.ts} 与 {@code stores/chat.ts} 按
	 * {@code ReportGeneratorNode} 判断"这段 token 是不是报告正文"。重构前图跑在 JVM 里，节点名天然是
	 * 类名；拆到 Python 后改用 {@code NodeName}（{@code report} / {@code sql_generate} …），
	 * 若在这里原样透传，前端只会命中 fallback：标签退化成英文原名，**报告流式通道静默失效**
	 * （token 照流，但报告区收不到，最终答案要等 {@code run.completed} 才一次性出现）。
	 *
	 * <p>
	 * 未收录的名字原样返回：{@code agent-wire/1} 允许后端新增节点，前端没定义也不该丢帧。
	 */
	private static final Map<String, String> NODE_NAMES = Map.ofEntries(Map.entry("intent", "IntentRecognitionNode"),
			Map.entry("evidence", "EvidenceRecallNode"), Map.entry("query_enhance", "QueryEnhanceNode"),
			Map.entry("schema_recall", "SchemaRecallNode"), Map.entry("table_relation", "TableRelationNode"),
			Map.entry("feasibility", "FeasibilityAssessmentNode"), Map.entry("planner", "PlannerNode"),
			Map.entry("plan_validate", "PlanValidateNode"), Map.entry("human_review", "HumanFeedbackNode"),
			Map.entry("executor", "PlanExecutorNode"), Map.entry("sql_generate", "SqlGenerateNode"),
			Map.entry("semantic_check", "SemanticConsistencyNode"), Map.entry("sql_execute", "SqlExecuteNode"),
			Map.entry("python_generate", "PythonGenerateNode"), Map.entry("python_execute", "PythonExecuteNode"),
			Map.entry("python_analyze", "PythonAnalyzeNode"), Map.entry("report", "ReportGeneratorNode"));

	private final ObjectMapper objectMapper;

	/**
	 * 单次订阅内的帧去重状态。
	 *
	 * <p>
	 * 只被 {@code concatMap} 串行访问，所以**不需要加锁**——一旦有人把它改成 {@code flatMap}，
	 * 这个假设就破了，必须换成原子类型或加锁。
	 *
	 * <p>
	 * 两件事分开做，因为它们防的不是同一种故障：
	 * <ul>
	 * <li>{@link #accept(int)}：按 {@code seq} 丢重复帧，防**上游重放**（重连后把已发过的帧再发一遍）；</li>
	 * <li>{@link #terminate()}：终态帧只放行一次，防**下游重复收尾**（前端把完/错渲染两次）。</li>
	 * </ul>
	 */
	private static final class FrameDeduper {

		private int lastSeq;

		private boolean terminated;

		/**
		 * @param seq 上游帧序号；{@code <= 0} 表示这帧没带序号（旧版上游），一律放行
		 * @return {@code true} 表示这帧应该继续往下走
		 */
		boolean accept(int seq) {
			if (seq <= 0) {
				// 兼容：上游没带 seq 时不拦，否则会把整条流静默吞掉
				return true;
			}
			if (seq <= lastSeq) {
				return false;
			}
			if (lastSeq > 0 && seq > lastSeq + 1) {
				// 中间少了帧：不补、不重试，只留证据。补帧需要上游保留发送缓冲，代价远大于收益
				log.warn("agent frame gap: last={} got={}", lastSeq, seq);
			}
			lastSeq = seq;
			return true;
		}

		/** 终态帧（complete / error / paused）只放行第一次。 */
		boolean terminate() {
			if (terminated) {
				return false;
			}
			terminated = true;
			return true;
		}

	}

	/**
	 * 把上游帧翻译成前端契约，并在翻译前做一次去重。
	 *
	 * <p>
	 * {@code Flux.defer} 不是可有可无的：{@code FrameDeduper} 是**有状态**的，
	 * 如果放在方法体里直接 new，同一个 Flux 被重订阅（比如网关重试）时会复用上一轮的 {@code lastSeq}，
	 * 第二轮的第一帧就会被当成重复帧丢掉——表现为"重连后一个字都不出"。
	 */
	public Flux<ServerSentEvent<GraphNodeResponse>> adapt(Flux<ServerSentEvent<String>> upstream,
			AgentRunContext context) {
		return Flux.defer(() -> {
			FrameDeduper deduper = new FrameDeduper();
			return upstream.concatMap(event -> adaptOne(event, context, deduper)).onErrorContinue((ex, obj) -> {
				// 单帧解析失败不应该打断整条流：记日志、丢帧，用户至少还能看到后续内容
				log.warn("drop malformed agent event: {}", obj, ex);
			});
		});
	}

	private Flux<ServerSentEvent<GraphNodeResponse>> adaptOne(ServerSentEvent<String> event, AgentRunContext context,
			FrameDeduper deduper) {
		// 裸 SSE 注释帧（Python 早期实现发的 `: ping`）：既没有 event 也没有 data。
		// 必须转成注释继续往下传，不能丢 —— 外层 `timeout(idleTimeout)` 只认 emit 出来的元素。
		if (!StringUtils.hasText(event.event()) && !StringUtils.hasText(event.data())) {
			return Flux.just(ping());
		}
		String type = event.event() == null ? EVT_NODE_OUTPUT : event.event();
		// 心跳不参与 seq：它不是业务帧，丢了不影响正确性；而且它由定时器独立产生，
		// 和业务帧共用一条 seq 会让"到底有没有丢业务帧"变得无法判断。
		if (EVT_HEARTBEAT.equals(type)) {
			return Flux.just(ping());
		}
		// 去重放在所有分支之前：上游重放时重复的可能是 token 帧，也可能是终态帧
		if (!deduper.accept(seqOf(event.data()))) {
			log.debug("drop duplicated agent frame, threadId={}, data={}", context.threadId(), event.data());
			return Flux.empty();
		}
		return switch (type) {
			// 心跳必须**下发**一个注释帧而不是 Flux.empty()：被吞掉的话，
			// 「Agent 活着、只是在慢慢算」会被网关判成「Agent 无响应」而中断（曾出现 45s 静默被掐）。
			// human.required 不算终态：它后面还跟着一条 run.paused
			case EVT_HUMAN_REQUIRED -> Flux.just(plain(context, GraphEventType.HUMAN_FEEDBACK_REQUIRED, "", null));
			case EVT_RUN_PAUSED -> {
				if (!terminal(deduper, context, "run.paused")) {
					yield Flux.empty();
				}
				yield Flux.just(complete(context));
			}
			case EVT_RUN_COMPLETED -> {
				if (!terminal(deduper, context, "run.completed")) {
					yield Flux.empty();
				}
				yield completed(context, event.data());
			}
			case EVT_RUN_FAILED -> {
				if (!terminal(deduper, context, "run.failed")) {
					yield Flux.empty();
				}
				yield Flux.just(failed(context, event.data()));
			}
			case EVT_NODE_OUTPUT, "" -> nodeOutput(context, event.data());
			default -> {
				// 未知事件：当作 node.output 处理（向前兼容），但只取 text 字段
				log.debug("unknown agent event '{}', treated as node.output", type);
				yield nodeOutput(context, event.data());
			}
		};
	}

	/** 终态帧只放行第一次；重复的那条记 debug 就够，不需要告警。 */
	private static boolean terminal(FrameDeduper deduper, AgentRunContext context, String which) {
		if (deduper.terminate()) {
			return true;
		}
		log.debug("drop duplicated terminal frame '{}', threadId={}", which, context.threadId());
		return false;
	}

	/**
	 * 取出上游帧的 {@code seq}。解析失败按 0 处理（=不参与去重），
	 * 这样一条畸形帧不会把后面整条流卡死——真正的解析错误留给各分支自己报。
	 *
	 * <p>
	 * 这里会把 JSON 解析两遍（这里一次、{@code nodeOutput} 里一次）。帧体只有几十字节，
	 * 树解析在微秒级，相对于 token 流的间隔可以忽略；换来的是"去重发生在所有分支之前"这个单一入口。
	 */
	private int seqOf(String data) {
		JsonNode node = parse(data);
		return node == null ? 0 : node.path("seq").asInt(0);
	}

	private Flux<ServerSentEvent<GraphNodeResponse>> nodeOutput(AgentRunContext context, String data) {
		JsonNode node = parse(data);
		if (node == null) {
			return Flux.empty();
		}
		String text = node.path("text").asText("");
		// 与老实现一致：空文本不发给前端，避免大量无意义帧
		if (!StringUtils.hasText(text)) {
			return Flux.empty();
		}
		GraphNodeResponse response = GraphNodeResponse.builder()
			.agentId(context.agentId())
			.threadId(context.threadId())
			.nodeName(resolveNodeName(node.path("node").asText("")))
			.text(text)
			.textType(resolveTextType(node.path("textType").asText("")))
			.stepId(textOrNull(node, "stepId"))
			.attempt(node.hasNonNull("attempt") ? node.get("attempt").asInt() : null)
			.eventType(GraphEventType.NODE_OUTPUT)
			.build();
		return Flux.just(wrap(response));
	}

	private Flux<ServerSentEvent<GraphNodeResponse>> completed(AgentRunContext context, String data) {
		JsonNode node = parse(data);
		String finalAnswer = node == null ? "" : node.path("finalAnswer").asText("");
		if (!StringUtils.hasText(finalAnswer)) {
			return Flux.just(complete(context));
		}
		GraphNodeResponse answer = GraphNodeResponse.builder()
			.agentId(context.agentId())
			.threadId(context.threadId())
			.text(finalAnswer)
			.textType(TextType.TEXT)
			.eventType(GraphEventType.FINAL_ANSWER)
			.build();
		// 顺序与老实现 `handleStreamComplete` 一致：先 FINAL_ANSWER，再 complete
		return Flux.just(wrap(answer), complete(context));
	}

	private ServerSentEvent<GraphNodeResponse> failed(AgentRunContext context, String data) {
		JsonNode node = parse(data);
		String message = node == null ? "分析服务异常" : node.path("message").asText("分析服务异常");
		GraphNodeResponse response = GraphNodeResponse.error(context.agentId(), context.threadId(), message);
		return ServerSentEvent.<GraphNodeResponse>builder(response).event("error").build();
	}

	private ServerSentEvent<GraphNodeResponse> plain(AgentRunContext context, GraphEventType eventType,
			String text, TextType textType) {
		GraphNodeResponse response = GraphNodeResponse.builder()
			.agentId(context.agentId())
			.threadId(context.threadId())
			.eventType(eventType)
			.textType(textType == null ? TextType.TEXT : textType)
			.text(text)
			.build();
		return wrap(response);
	}

	private ServerSentEvent<GraphNodeResponse> complete(AgentRunContext context) {
		GraphNodeResponse response = GraphNodeResponse.complete(context.agentId(), context.threadId());
		return ServerSentEvent.<GraphNodeResponse>builder(response).event("complete").build();
	}

	private ServerSentEvent<GraphNodeResponse> wrap(GraphNodeResponse response) {
		return ServerSentEvent.<GraphNodeResponse>builder(response).build();
	}

	/**
	 * 保活用的 SSE 注释帧。浏览器侧不进 {@code onmessage}，但能重置网关与中间代理的空闲计时。
	 */
	private ServerSentEvent<GraphNodeResponse> ping() {
		return ServerSentEvent.<GraphNodeResponse>builder().comment("ping").build();
	}

	private JsonNode parse(String data) {
		if (!StringUtils.hasText(data)) {
			return null;
		}
		try {
			return objectMapper.readTree(data);
		}
		catch (Exception ex) {
			log.warn("invalid agent event payload: {}", data, ex);
			return null;
		}
	}

	private static String textOrNull(JsonNode node, String field) {
		return node.hasNonNull(field) ? node.get(field).asText() : null;
	}

	private static TextType resolveTextType(String raw) {
		if (!StringUtils.hasText(raw)) {
			return TextType.TEXT;
		}
		for (TextType type : TextType.values()) {
			if (type.name().equalsIgnoreCase(raw)) {
				return type;
			}
		}
		return TextType.TEXT;
	}

	/** 见 {@link #NODE_NAMES}：只做名字翻译，未收录的原样返回。 */
	static String resolveNodeName(String raw) {
		if (!StringUtils.hasText(raw)) {
			return "";
		}
		return NODE_NAMES.getOrDefault(raw, raw);
	}

}

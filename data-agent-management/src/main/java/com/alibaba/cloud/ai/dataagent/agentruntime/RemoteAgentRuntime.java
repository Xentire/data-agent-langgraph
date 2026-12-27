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

import com.alibaba.cloud.ai.dataagent.vo.GraphNodeResponse;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.util.StringUtils;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Java 侧**唯一**的 Agent 执行入口：调用 FastAPI + LangGraph 服务。
 *
 * <p>
 * 只做四件事：补齐标识、拼请求、收 SSE、把错误归一到
 * {@link AgentRuntimeUnavailableException}。**不做协议翻译**（那是
 * {@link SseProtocolAdapter} 的职责），也不做任何业务判断。
 *
 * <p>
 * 与灰度版本的关键差别：这里没有 `legacy` 兜底。以前失败时还能降级到 JVM 内那张图，
 * 现在 Java 已经没有图可降了 —— 所以失败必须**尽早、明确地**暴露成
 * {@link AgentRuntimeUnavailableException}，由 controller 统一转成一条用户能看懂的 error 事件，
 * 而不是静默重试到前端超时。
 *
 * @author refactor
 */
@Slf4j
public class RemoteAgentRuntime {

	private static final String PROTOCOL = "agent-wire/1";

	private static final ParameterizedTypeReference<ServerSentEvent<String>> SSE_TYPE = new ParameterizedTypeReference<>() {
	};

	private final WebClient webClient;

	private final SseProtocolAdapter adapter;

	private final AgentRuntimeProperties properties;

	private final AgentThreadRegistry threadRegistry;

	public RemoteAgentRuntime(WebClient webClient, SseProtocolAdapter adapter, AgentRuntimeProperties properties,
			AgentThreadRegistry threadRegistry) {
		this.webClient = webClient;
		this.adapter = adapter;
		this.properties = properties;
		this.threadRegistry = threadRegistry;
	}

	/**
	 * 启动指纹：排障时用来确认「跑的是不是带心跳续命的这一版」。
	 *
	 * <p>
	 * 老字节码里没有这行日志；看到它才说明 timeout 已前移到上游 SSE、心跳能重置计时器。
	 * 放在 {@code @PostConstruct} 而不是构造函数里，是因为单测直接 {@code new} 本类时
	 * 传入的 properties 为 null，构造函数里读配置会 NPE。
	 */
	@PostConstruct
	public void logStartupFingerprint() {
		log.info("RemoteAgentRuntime ready: idleTimeout={}, runTimeout={}, heartbeat-aware timeout=ON",
				properties.getIdleTimeout(), properties.getRunTimeout());
	}

	public Flux<ServerSentEvent<GraphNodeResponse>> stream(AgentRunContext rawContext) {
		AgentRunContext context = rawContext.normalized();
		// 先登记再发请求：首帧之前用户点停止时，controller 只能拿到 conversationId
		threadRegistry.register(context.conversationId(), context.threadId());

		AtomicBoolean emitted = new AtomicBoolean(false);
		// 存活判定必须套在 adapter **之前**：这里要判断的是「上游 Agent 有没有动静」，
		// 而不是「翻译后有没有业务事件」。放到 adapter 之后就出事——心跳帧在 adapter 里被消费掉，
		// timeout 一个元素都收不到，一个跑得慢但活着的节点会被误判成"无响应"而掐断。
		// 心跳只发注释帧，没有业务 data，所以不计入 emittedToken。
		return adapter.adapt(post(context).timeout(properties.getIdleTimeout()), context)
			.doOnNext(event -> {
				if (event.data() != null) {
					emitted.set(true);
				}
			})
			.onErrorMap(TimeoutException.class,
					ex -> new AgentRuntimeUnavailableException("Agent 服务空闲超时（" + properties.getIdleTimeout()
							+ " 内没有任何事件），已中断本次分析", ex))
			.onErrorMap(ex -> !(ex instanceof AgentRuntimeUnavailableException),
					ex -> new AgentRuntimeUnavailableException("Agent 服务调用失败：" + ex.getMessage(), ex))
			.doOnError(ex -> log.error("agent stream failed, emittedToken={}, threadId={}", emitted.get(),
					context.threadId(), ex))
			.doFinally(signal -> {
				if (signal == reactor.core.publisher.SignalType.CANCEL) {
					// 客户端断开：保留映射，用户可能马上刷新并继续同一会话
					log.info("client cancelled, threadId={}", context.threadId());
				}
			});
	}

	/** 停止某个 run。尽力而为：取消失败不影响用户（SSE 断连本身也会触发 Agent 侧取消）。 */
	public void cancel(String threadId) {
		if (!StringUtils.hasText(threadId)) {
			return;
		}
		webClient.post()
			.uri("/agent/v1/runs/{threadId}/cancel", threadId)
			.retrieve()
			.toBodilessEntity()
			.onErrorResume(ex -> {
				log.debug("cancel ignored, threadId={}, err={}", threadId, ex.getMessage());
				return Mono.empty();
			})
			.subscribe();
	}

	/**
	 * 前端只带了 conversationId 时走这里。
	 *
	 * <p>
	 * 查不到映射就**什么都不做**并打一条 info：这比"拿 conversationId 当 threadId 去取消"
	 * 安全得多 —— 后者会在 Agent 侧误取消另一个恰好同名的会话。
	 */
	public void cancelByConversation(String conversationId) {
		threadRegistry.threadOf(conversationId).ifPresentOrElse(this::cancel, () -> log.info(
				"no thread mapping for conversation {}, nothing to cancel (client may have stopped before first event)",
				conversationId));
	}

	private Flux<ServerSentEvent<String>> post(AgentRunContext context) {
		String path = context.resuming() ? "/agent/v1/runs/{threadId}/resume" : "/agent/v1/runs";
		return webClient.post()
			.uri(builder -> builder.path(path).build(context.threadId()))
			.contentType(MediaType.APPLICATION_JSON)
			.accept(MediaType.TEXT_EVENT_STREAM)
			.bodyValue(payload(context))
			.retrieve()
			// 409 = 请求级幂等挡下的重复提交（Python 侧 SETNX 没抢到窗口）。
			// 必须在 bodyToFlux 之前拦：409 的 body 是 JSON，直接进 SSE 解码器会先炸成
			// UnsupportedMediaType，用户看到的就成了"服务调用失败"，而不是"你重复提交了"。
			.onStatus(status -> status.value() == 409,
					response -> response.bodyToMono(String.class)
						.defaultIfEmpty("")
						.map(body -> new AgentRuntimeUnavailableException(
								"该问题正在分析中，请等待上一次结果出来后再试")))
			.bodyToFlux(SSE_TYPE);
	}

	/**
	 * 拼线协议请求体。
	 *
	 * <p>
	 * 只写非 null 的字段：{@code tenantId/userId/traceId} 来自网关注入，浏览器 SSE
	 * 带不了自定义 header 时它们就是 null。以前无条件 {@code put(null)}，Jackson
	 * 会序列化成 {@code "tenantId": null}，被 Python 侧必填 {@code str} 校验挡成 422，
	 * 导致每次对话都在首帧之前失败。省略后由 Agent 侧用默认值兜底。
	 */
	Map<String, Object> payload(AgentRunContext context) {
		Map<String, Object> body = new LinkedHashMap<>();
		body.put("protocol", PROTOCOL);
		putIfPresent(body, "agentId", context.agentId());
		putIfPresent(body, "conversationId", context.conversationId());
		putIfPresent(body, "threadId", context.threadId());
		putIfPresent(body, "tenantId", context.tenantId());
		putIfPresent(body, "userId", context.userId());
		putIfPresent(body, "query", context.query());
		body.put("humanReview", context.humanFeedback());
		body.put("nl2sqlOnly", context.nl2sqlOnly());
		putIfPresent(body, "traceId", context.traceId());
		// 请求级幂等键：由网关派生，不依赖前端改动（前端是"零改动"约束）
		String idemKey = idempotencyKey(context);
		if (StringUtils.hasText(idemKey)) {
			body.put("clientRequestId", idemKey);
		}

		if (context.resuming()) {
			Map<String, Object> resume = new LinkedHashMap<>();
			resume.put("approved", !context.rejectedPlan());
			resume.put("content", context.humanFeedbackContent());
			resume.put("rejectedPlan", context.rejectedPlan());
			body.put("resume", resume);
		}
		return body;
	}

	private static void putIfPresent(Map<String, Object> body, String key, String value) {
		if (value != null) {
			body.put(key, value);
		}
	}

	/**
	 * 派生请求级幂等键：同一 (agent, conversation, user, query) 在窗口内视为同一次意图。
	 *
	 * <p>
	 * 为什么由网关派生、不等前端传：前端有"零改动"约束，`EventSource` 也带不了自定义 header。
	 * 派生键对"用户双击"和"客户端自动重试"都有效；唯一代价是用户在 60s 内**故意**重问同一句会被挡——
	 * 而那个场景本来就该等上一次跑完再问。
	 *
	 * <p>
	 * 用 SHA-256 截断而不是 {@code hashCode()}：后者在 JVM 之间不保证稳定，
	 * 多副本部署时同一次意图会算出两个不同的键，幂等就白做了。
	 */
	static String idempotencyKey(AgentRunContext context) {
		String raw;
		if (context.resuming()) {
			// resume 时 query 往往是空的，不能混进来；"这一次确认"由 thread + 决策内容决定。
			// 用户先否决、再改主意重新确认，内容不同 → 键不同 → 不会被自己的上一次挡掉。
			raw = "resume|" + context.threadId() + "|" + context.rejectedPlan() + "|"
					+ Objects.toString(context.humanFeedbackContent(), "");
		}
		else {
			raw = "run|" + context.agentId() + "|" + context.conversationId() + "|"
					+ Objects.toString(context.userId(), "") + "|" + Objects.toString(context.query(), "");
		}
		return sha256(raw);
	}

	private static String sha256(String raw) {
		try {
			byte[] hash = MessageDigest.getInstance("SHA-256").digest(raw.getBytes(StandardCharsets.UTF_8));
			StringBuilder sb = new StringBuilder(32);
			for (int i = 0; i < 16; i++) {
				sb.append(String.format("%02x", hash[i]));
			}
			return sb.toString();
		}
		catch (NoSuchAlgorithmException ex) {
			// JDK 必须支持 SHA-256。真缺了返回空串：Python 侧收到空 clientRequestId 会跳过幂等，
			// 结果是"退化成没有幂等"，而不是"用弱哈希算出一个会碰撞的键"。
			log.warn("SHA-256 unavailable, request-level idempotency skipped for this call", ex);
			return "";
		}
	}

}

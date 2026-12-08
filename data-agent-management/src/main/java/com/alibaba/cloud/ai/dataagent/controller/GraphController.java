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
package com.alibaba.cloud.ai.dataagent.controller;

// Modified by xentire, 2026-11: SSE 端点改为委托 RemoteAgentRuntime + SseProtocolAdapter，不再在 Java 内跑图

import com.alibaba.cloud.ai.dataagent.agentruntime.AgentRunContext;
import com.alibaba.cloud.ai.dataagent.agentruntime.AgentRuntimeUnavailableException;
import com.alibaba.cloud.ai.dataagent.agentruntime.RemoteAgentRuntime;
import com.alibaba.cloud.ai.dataagent.vo.GraphNodeResponse;
import lombok.AllArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.http.server.reactive.ServerHttpResponse;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Flux;

import java.util.UUID;

/**
 * 前端唯一入口，**URL / 参数 / 返回结构一律不变**。
 *
 * <p>
 * 这个类现在是"纯转发"：把 HTTP 参数装进 {@link AgentRunContext}，交给
 * {@link RemoteAgentRuntime}，再把结果原样吐回去。所有协议翻译在
 * {@code SseProtocolAdapter}，所有连接细节在 {@code RemoteAgentRuntime}。
 *
 * <p>
 * 它比以前多做的事只有一件：**把 Agent 服务故障翻译成一条前端认识的 error 事件**。
 * 没有老链路可以兜底之后，如果让异常直接冒泡，Reactor 会断流而不发帧，
 * 前端只能等到超时才显示"加载失败"——用户会以为是自己网络的问题。
 *
 * <p>
 * 关于 `X-Tenant-Id` / `X-User-Id`：这两个头由网关（nginx / Ingress / 认证网关）注入，
 * 浏览器不需要也无法设置（`EventSource` 不支持自定义 header）。
 * 这就是"前端零改动"和"Agent 侧不做鉴权"能同时成立的原因。
 *
 * @author zhangshenghang
 * @author vlsmb
 * @author refactor
 */
@Slf4j
@RestController
@AllArgsConstructor
@CrossOrigin(origins = "*")
@RequestMapping("/api")
public class GraphController {

	private final RemoteAgentRuntime agentRuntime;

	@GetMapping(value = "/stream/search", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
	public Flux<ServerSentEvent<GraphNodeResponse>> streamSearch(@RequestParam("agentId") String agentId,
			@RequestParam(value = "conversationId", required = false) String conversationId,
			@RequestParam(value = "threadId", required = false) String threadId, @RequestParam("query") String query,
			@RequestParam(value = "humanFeedback", required = false) boolean humanFeedback,
			@RequestParam(value = "humanFeedbackContent", required = false) String humanFeedbackContent,
			@RequestParam(value = "rejectedPlan", required = false) boolean rejectedPlan,
			@RequestParam(value = "nl2sqlOnly", required = false) boolean nl2sqlOnly,
			@RequestHeader(value = "X-Tenant-Id", required = false) String tenantId,
			@RequestHeader(value = "X-User-Id", required = false) String userId, ServerHttpRequest request,
			ServerHttpResponse response) {
		response.getHeaders().add("Cache-Control", "no-cache");
		response.getHeaders().add("Connection", "keep-alive");
		response.getHeaders().add("Access-Control-Allow-Origin", "*");
		// 关掉中间层缓冲：否则 token 会被攒成一坨才到浏览器，流式体验直接消失
		response.getHeaders().add("X-Accel-Buffering", "no");

		AgentRunContext context = new AgentRunContext(agentId, conversationId, threadId, query, humanFeedback,
				humanFeedbackContent, rejectedPlan, nl2sqlOnly, tenantId, userId, resolveTraceId(request));

		return agentRuntime.stream(context)
			.onErrorResume(AgentRuntimeUnavailableException.class, ex -> {
				// 首帧之前失败：用户还什么都没看到，直接给一句可读的原因比空流转圈好得多
				log.error("agent unavailable, {}", context.toLogString(), ex);
				return Flux.just(errorEvent(context, ex.getMessage()));
			})
			.doOnSubscribe(subscription -> log.info("client subscribed, agentId={}, conversationId={}", agentId,
					conversationId))
			.doOnCancel(() -> {
				log.info("client disconnected, threadId={}", threadId);
				// 前端取消时会带 threadId；首帧之前取消则退化为按会话取消
				if (StringUtils.hasText(threadId)) {
					agentRuntime.cancel(threadId);
				}
				else {
					agentRuntime.cancelByConversation(conversationId);
				}
			})
			.doOnComplete(() -> log.info("stream completed, threadId={}", threadId));
	}

	@PostMapping("/stream/stop")
	public ResponseEntity<Void> stopStream(@RequestParam("conversationId") String conversationId,
			@RequestParam(value = "threadId", required = false) String threadId) {
		if (StringUtils.hasText(threadId)) {
			agentRuntime.cancel(threadId);
		}
		else {
			agentRuntime.cancelByConversation(conversationId);
		}
		return ResponseEntity.noContent().build();
	}

	/** 与 `SseProtocolAdapter` 的 `run.failed` 分支保持同一种事件形状，前端只需处理一处。 */
	private static ServerSentEvent<GraphNodeResponse> errorEvent(AgentRunContext context, String message) {
		GraphNodeResponse response = GraphNodeResponse.error(context.agentId(), context.threadId(),
				StringUtils.hasText(message) ? message : "分析服务暂时不可用，请稍后重试");
		return ServerSentEvent.<GraphNodeResponse>builder(response).event("error").build();
	}

	/** 优先用链路追踪 id；没有就生成一个，保证 Python 侧日志能跟网关日志对上。 */
	private static String resolveTraceId(ServerHttpRequest request) {
		String traceparent = request.getHeaders().getFirst("traceparent");
		if (StringUtils.hasText(traceparent)) {
			String[] parts = traceparent.split("-");
			if (parts.length > 2) {
				return parts[1];
			}
		}
		String existing = request.getHeaders().getFirst("X-Trace-Id");
		return StringUtils.hasText(existing) ? existing : UUID.randomUUID().toString().replace("-", "");
	}

}

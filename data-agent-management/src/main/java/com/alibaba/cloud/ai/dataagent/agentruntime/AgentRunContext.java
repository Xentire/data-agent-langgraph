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

/**
 * 一次 run 的不可变上下文。
 *
 * <p>
 * 关键点：`tenantId` / `userId` 由网关从**已认证的会话**中取出，绝不来自前端参数。
 * 前端要求的 `GET /api/stream/search` 参数里没有这两个字段，也不应该有——
 * {@code EventSource} 无法携带自定义 header，把身份放进 URL 等于把越权入口放进访问日志。
 *
 * @author refactor
 */
public record AgentRunContext(String agentId, String conversationId, String threadId, String query,
		boolean humanFeedback, String humanFeedbackContent, boolean rejectedPlan, boolean nl2sqlOnly, String tenantId,
		String userId, String traceId) {

	/** 是否是一次 HITL 恢复（前端会把 humanFeedbackContent 带回来）。 */
	public boolean resuming() {
		return humanFeedbackContent != null && !humanFeedbackContent.isBlank();
	}

	public AgentRunContext withThreadId(String newThreadId) {
		return new AgentRunContext(agentId, conversationId, newThreadId, query, humanFeedback, humanFeedbackContent,
				rejectedPlan, nl2sqlOnly, tenantId, userId, traceId);
	}

	/**
	 * 补齐 threadId / conversationId。
	 *
	 * <p>
	 * 规则：**threadId 优先复用 conversationId**，而不是随机构造一个 UUID。
	 * 理由是 LangGraph 的 checkpoint 以 thread_id 为键，让"业务会话 id"直接成为
	 * "图状态 id"，取消、恢复、排查三件事才对得上号：
	 *
	 * <pre>
	 *   前端 conversationId = c1  ->  Python thread_id = c1  ->  Redis checkpoint key 含 c1
	 * </pre>
	 *
	 * 如果这里另起 UUID，日志里就会出现"会话 c1 对应线程 9f3a…"，出问题时只能靠时间戳猜。
	 * 只有当前端两个 id 都没带（理论上不该发生）时才生成 UUID。
	 */
	public AgentRunContext normalized() {
		String resolvedThreadId;
		if (org.springframework.util.StringUtils.hasText(threadId)) {
			resolvedThreadId = threadId;
		}
		else if (org.springframework.util.StringUtils.hasText(conversationId)) {
			resolvedThreadId = conversationId;
		}
		else {
			resolvedThreadId = java.util.UUID.randomUUID().toString();
		}
		String resolvedConversationId = org.springframework.util.StringUtils.hasText(conversationId) ? conversationId
				: resolvedThreadId;
		return new AgentRunContext(agentId, resolvedConversationId, resolvedThreadId, query, humanFeedback,
				humanFeedbackContent, rejectedPlan, nl2sqlOnly, tenantId, userId, traceId);
	}

	/** 用于日志脱敏：query 可能包含业务敏感信息，只打长度。 */
	public String toLogString() {
		return "agentId=%s, conversationId=%s, threadId=%s, queryLen=%d, resuming=%s, tenantId=%s".formatted(agentId,
				conversationId, threadId, query == null ? 0 : query.length(), resuming(), tenantId);
	}

}

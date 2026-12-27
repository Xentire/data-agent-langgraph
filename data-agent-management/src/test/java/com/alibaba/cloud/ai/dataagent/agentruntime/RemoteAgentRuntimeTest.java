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

import org.junit.jupiter.api.Test;

import java.util.Map;
import java.util.Objects;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** 网关 -> Agent 的线协议请求体契约。 */
class RemoteAgentRuntimeTest {

	// payload() 不依赖构造参数，这里只关心拼出来的 body
	private static final RemoteAgentRuntime RUNTIME = new RemoteAgentRuntime(null, null, null, null);

	private static AgentRunContext context(String tenantId, String userId) {
		return new AgentRunContext("2", "c1", "t1", "查销售额", false, null, false, false, tenantId, userId, null);
	}

	/**
	 * 回归：SSE 带不了自定义 header 时 tenantId/userId/traceId 都是 null。
	 * 以前无条件 put，Jackson 序列化出 "tenantId": null，被 Python 必填 str 挡成 422，
	 * 表现为「对话一发问就 agent unavailable」。
	 */
	@Test
	void payloadOmitsNullIdentityFields() {
		Map<String, Object> body = RUNTIME.payload(context(null, null));

		assertFalse(body.containsKey("tenantId"));
		assertFalse(body.containsKey("userId"));
		assertFalse(body.containsKey("traceId"));
		assertTrue(body.values().stream().allMatch(Objects::nonNull));
		assertEquals("agent-wire/1", body.get("protocol"));
		assertEquals("2", body.get("agentId"));
		assertEquals("查销售额", body.get("query"));
	}

	/** 网关真的注入了身份时仍要透传，不能被省略逻辑吃掉。 */
	@Test
	void payloadKeepsPresentIdentity() {
		Map<String, Object> body = RUNTIME.payload(context("tenant-01", "u1"));

		assertEquals("tenant-01", body.get("tenantId"));
		assertEquals("u1", body.get("userId"));
	}

	@Test
	void payloadCarriesResumeDecision() {
		AgentRunContext resuming = new AgentRunContext("2", "c1", "t1", "查销售额", true, "第二步不需要", true, false, null,
				null, null);

		@SuppressWarnings("unchecked")
		Map<String, Object> resume = (Map<String, Object>) RUNTIME.payload(resuming).get("resume");

		assertEquals(Boolean.FALSE, resume.get("approved"));
		assertEquals(Boolean.TRUE, resume.get("rejectedPlan"));
		assertEquals("第二步不需要", resume.get("content"));
	}

	// ---------------------------------------------------------------- //
	// 请求级幂等键：由网关派生，前端零改动
	// ---------------------------------------------------------------- //

	/** 同一次意图必须算出同一个键——否则重试会被当成新请求，幂等形同虚设。 */
	@Test
	void idempotencyKeyIsStableForSameIntent() {
		assertEquals(RemoteAgentRuntime.idempotencyKey(context(null, "u1")),
				RemoteAgentRuntime.idempotencyKey(context(null, "u1")));
	}

	/** 键要区分 agent / 会话 / 用户 / 问题：任一不同就是另一次意图，不能被上一把锁挡掉。 */
	@Test
	void idempotencyKeySeparatesIntentDimensions() {
		String base = RemoteAgentRuntime.idempotencyKey(context(null, "u1"));

		AgentRunContext otherAgent = new AgentRunContext("3", "c1", "t1", "查销售额", false, null, false, false, null,
				"u1", null);
		AgentRunContext otherConversation = new AgentRunContext("2", "c2", "t1", "查销售额", false, null, false, false,
				null, "u1", null);
		AgentRunContext otherUser = new AgentRunContext("2", "c1", "t1", "查销售额", false, null, false, false, null,
				"u2", null);
		AgentRunContext otherQuery = new AgentRunContext("2", "c1", "t1", "查订单量", false, null, false, false, null,
				"u1", null);

		assertFalse(base.equals(RemoteAgentRuntime.idempotencyKey(otherAgent)));
		assertFalse(base.equals(RemoteAgentRuntime.idempotencyKey(otherConversation)));
		assertFalse(base.equals(RemoteAgentRuntime.idempotencyKey(otherUser)));
		assertFalse(base.equals(RemoteAgentRuntime.idempotencyKey(otherQuery)));
	}

	/**
	 * run 与 resume 是两种意图：同一 thread 上"发起"和"确认"不能共用一把锁，
	 * 否则用户点完确认的瞬间就会被自己刚发的那次 run 挡掉。
	 */
	@Test
	void resumeKeyDiffersFromRunKey() {
		AgentRunContext run = context(null, "u1");
		AgentRunContext confirm = new AgentRunContext("2", "c1", "t1", "查销售额", true, "确认执行", false, false, null,
				"u1", null);

		assertFalse(RemoteAgentRuntime.idempotencyKey(run).equals(RemoteAgentRuntime.idempotencyKey(confirm)));
	}

	/** 先否决、再改主意重新确认：内容不同 → 键不同 → 第二次不会被第一次挡掉。 */
	@Test
	void resumeKeyTracksDecisionContent() {
		AgentRunContext reject = new AgentRunContext("2", "c1", "t1", "查销售额", true, "第二步不需要", true, false, null,
				"u1", null);
		AgentRunContext approve = new AgentRunContext("2", "c1", "t1", "查销售额", true, "确认执行", false, false, null,
				"u1", null);

		assertFalse(RemoteAgentRuntime.idempotencyKey(reject).equals(RemoteAgentRuntime.idempotencyKey(approve)));
	}

	/** 键必须是定长十六进制串：Python 侧直接拿它拼 Redis key，不能带分隔符或大小写漂移。 */
	@Test
	void idempotencyKeyIsHexDigest() {
		String key = RemoteAgentRuntime.idempotencyKey(context(null, "u1"));

		assertEquals(32, key.length());
		assertTrue(key.matches("[0-9a-f]{32}"), "unexpected key format: " + key);
	}

	/** 键要真的进线协议请求体——算了但没发出去等于没做。 */
	@Test
	void payloadCarriesClientRequestId() {
		Map<String, Object> body = RUNTIME.payload(context(null, "u1"));

		assertEquals(RemoteAgentRuntime.idempotencyKey(context(null, "u1")), body.get("clientRequestId"));
	}

}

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
package com.alibaba.cloud.ai.dataagent.agentruntime.internal;

// New file in the DataAgent derivative (Copyright 2026 xentire). See NOTICE and docs/ATTRIBUTION.md.

import com.alibaba.cloud.ai.dataagent.agentruntime.AgentRuntimeProperties;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilterChain;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HexFormat;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

/**
 * 内部能力 API 的鉴权回归测试。
 *
 * <p>
 * 这条链路是"无用户会话"的服务间调用，一旦签名校验被绕过，任何人都能通过
 * `POST /internal/agent/v1/sql.execute` 用业务库的凭证跑 SQL。所以这里不只测"能通过"，
 * 更要逐条测"什么情况下必须被拒"：缺头、过期、重放、签名不符、密钥未配置。
 */
class InternalAuthFilterTest {

	private static final String SECRET = "test-hmac-secret";

	private static final String PATH = "/internal/agent/v1/schema.recall";

	private static final String BODY = "{\"agentId\":\"7\",\"query\":\"近三个月销售额\"}";

	private AgentRuntimeProperties properties;

	private InternalAuthFilter filter;

	@BeforeEach
	void setUp() {
		properties = new AgentRuntimeProperties();
		properties.setHmacSecret(SECRET);
		filter = new InternalAuthFilter(properties);
	}

	@Test
	void validSignature_passesThrough() {
		AtomicBoolean invoked = new AtomicBoolean(false);

		ServerWebExchange exchange = exchange(signedRequest(Instant.now().getEpochSecond(), "nonce-1", BODY));
		filter.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertTrue(invoked.get(), "签名正确时必须放行");
		assertNull(exchange.getResponse().getStatusCode());
	}

	@Test
	void missingHeaders_rejected() {
		AtomicBoolean invoked = new AtomicBoolean(false);

		ServerWebExchange exchange = MockServerWebExchange
			.from(MockServerHttpRequest.post(PATH).body(BODY));
		filter.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertFalse(invoked.get());
		assertEquals(HttpStatus.UNAUTHORIZED, exchange.getResponse().getStatusCode());
	}

	@Test
	void expiredTimestamp_rejected() {
		AtomicBoolean invoked = new AtomicBoolean(false);

		// 容差 ±5min，这里给 10 分钟前
		long stale = Instant.now().getEpochSecond() - 600;
		ServerWebExchange exchange = exchange(signedRequest(stale, "nonce-2", BODY));
		filter.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertFalse(invoked.get());
		assertEquals(HttpStatus.UNAUTHORIZED, exchange.getResponse().getStatusCode());
	}

	@Test
	void replayedNonce_rejected() {
		long now = Instant.now().getEpochSecond();

		AtomicBoolean first = new AtomicBoolean(false);
		filter.filter(exchange(signedRequest(now, "nonce-3", BODY)), chain(first, new AtomicReference<>())).block();
		assertTrue(first.get());

		AtomicBoolean second = new AtomicBoolean(false);
		ServerWebExchange replay = exchange(signedRequest(now, "nonce-3", BODY));
		filter.filter(replay, chain(second, new AtomicReference<>())).block();

		assertFalse(second.get(), "同一个 nonce 第二次必须被拒，否则重放攻击成立");
		assertEquals(HttpStatus.UNAUTHORIZED, replay.getResponse().getStatusCode());
	}

	@Test
	void tamperedBody_rejected() {
		long now = Instant.now().getEpochSecond();
		MockServerHttpRequest request = signedRequest(now, "nonce-4", BODY);
		// 用原始 body 签名，但发送时换成另一份：模拟中间人改包
		MockServerWebExchange exchange = MockServerWebExchange
			.from(MockServerHttpRequest.post(PATH).header("X-Agent-Signature", request.getHeaders()
				.getFirst("X-Agent-Signature"))
				.header("X-Agent-Timestamp", request.getHeaders().getFirst("X-Agent-Timestamp"))
				.header("X-Agent-Nonce", request.getHeaders().getFirst("X-Agent-Nonce"))
				.body("{\"agentId\":\"7\",\"query\":\"drop table\"}"));

		AtomicBoolean invoked = new AtomicBoolean(false);
		filter.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertFalse(invoked.get());
		assertEquals(HttpStatus.UNAUTHORIZED, exchange.getResponse().getStatusCode());
	}

	@Test
	void wrongSecret_rejected() {
		properties.setHmacSecret("another-secret");
		InternalAuthFilter strict = new InternalAuthFilter(properties);

		AtomicBoolean invoked = new AtomicBoolean(false);
		ServerWebExchange exchange = exchange(signedRequest(Instant.now().getEpochSecond(), "nonce-5", BODY));
		strict.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertFalse(invoked.get());
		assertEquals(HttpStatus.UNAUTHORIZED, exchange.getResponse().getStatusCode());
	}

	@Test
	void unconfiguredSecret_failsClosed() {
		properties.setHmacSecret("");
		InternalAuthFilter unconfigured = new InternalAuthFilter(properties);

		AtomicBoolean invoked = new AtomicBoolean(false);
		ServerWebExchange exchange = exchange(signedRequest(Instant.now().getEpochSecond(), "nonce-6", BODY));
		unconfigured.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertFalse(invoked.get(), "没配密钥时必须拒绝，而不是静默放行");
		assertEquals(HttpStatus.UNAUTHORIZED, exchange.getResponse().getStatusCode());
	}

	@Test
	void nonInternalPath_skipsVerification() {
		AtomicBoolean invoked = new AtomicBoolean(false);

		ServerWebExchange exchange = MockServerWebExchange
			.from(MockServerHttpRequest.post("/api/agent/7/datasource").body("{}"));
		filter.filter(exchange, chain(invoked, new AtomicReference<>())).block();

		assertTrue(invoked.get());
	}

	@Test
	void bodyIsReplayedToDownstream() {
		// 校验需要读 body，读完后必须放回去，否则 Controller 只能拿到空流
		AtomicReference<String> downstreamBody = new AtomicReference<>();

		ServerWebExchange exchange = exchange(signedRequest(Instant.now().getEpochSecond(), "nonce-7", BODY));
		filter.filter(exchange, chain(new AtomicBoolean(false), downstreamBody)).block();

		assertEquals(BODY, downstreamBody.get());
	}

	// ------------------------------------------------------------------ #

	private ServerWebExchange exchange(MockServerHttpRequest request) {
		return MockServerWebExchange.from(request);
	}

	private static WebFilterChain chain(AtomicBoolean invoked, AtomicReference<String> downstreamBody) {
		return exchange -> {
			invoked.set(true);
			return org.springframework.core.io.buffer.DataBufferUtils.join(exchange.getRequest().getBody())
				.map(buffer -> {
					byte[] bytes = new byte[buffer.readableByteCount()];
					buffer.read(bytes);
					org.springframework.core.io.buffer.DataBufferUtils.release(buffer);
					return new String(bytes, StandardCharsets.UTF_8);
				})
				.defaultIfEmpty("")
				.doOnNext(downstreamBody::set)
				.then();
		};
	}

	private static MockServerHttpRequest signedRequest(long timestamp, String nonce, String body) {
		String canonical = String.join("\n", String.valueOf(timestamp), nonce, "POST", PATH, sha256Hex(body));
		return MockServerHttpRequest.post(PATH)
			.header("X-Agent-Signature", hmac(canonical))
			.header("X-Agent-Timestamp", String.valueOf(timestamp))
			.header("X-Agent-Nonce", nonce)
			.body(body);
	}

	private static String hmac(String payload) {
		try {
			Mac mac = Mac.getInstance("HmacSHA256");
			mac.init(new SecretKeySpec(SECRET.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
			return HexFormat.of().formatHex(mac.doFinal(payload.getBytes(StandardCharsets.UTF_8)));
		}
		catch (Exception ex) {
			throw new IllegalStateException(ex);
		}
	}

	private static String sha256Hex(String body) {
		try {
			return HexFormat.of()
				.formatHex(MessageDigest.getInstance("SHA-256").digest(body.getBytes(StandardCharsets.UTF_8)));
		}
		catch (Exception ex) {
			throw new IllegalStateException(ex);
		}
	}

}

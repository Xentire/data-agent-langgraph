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
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.Ordered;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.core.io.buffer.DataBufferUtils;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.http.server.reactive.ServerHttpRequestDecorator;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 内部能力 API 的 HMAC 鉴权。
 *
 * <p>
 * 为什么不是 JWT：这条链路是**服务对服务**，没有用户会话；JWT 的过期/刷新/时钟漂移
 * 在机器之间只会增加噪音。HMAC + 时间戳 + nonce 更简单，且能防重放。
 *
 * <p>
 * 三层防护叠加（缺一不可）：
 * <ol>
 * <li>网络层：`/internal/**` 不出网关，nginx 只反代 `/api`、`/nl2sql`；</li>
 * <li>签名层：本过滤器，防伪造 + 防重放（±5min + nonce 去重）；</li>
 * <li>业务层：能力门面内部仍会按 agentId 校验租户归属（不信任调用方）。</li>
 * </ol>
 *
 * <p>
 * 注意：签名基于**原始字节**，所以这条链路必须禁用响应/请求压缩，
 * 否则 body 被 gzip 后哈希对不上。
 *
 * @author refactor
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class InternalAuthFilter implements WebFilter, Ordered {

	private static final String PREFIX = "/internal/agent/";

	private static final String HEADER_SIG = "X-Agent-Signature";

	private static final String HEADER_TS = "X-Agent-Timestamp";

	private static final String HEADER_NONCE = "X-Agent-Nonce";

	private static final long TOLERANCE_SECONDS = 300;

	private static final int NONCE_CACHE_LIMIT = 20_000;

	private final AgentRuntimeProperties properties;

	private final Map<String, Long> seenNonces = new ConcurrentHashMap<>();

	@Override
	public int getOrder() {
		// 尽早执行：不要等 body 被别的过滤器消费掉
		return Ordered.HIGHEST_PRECEDENCE + 20;
	}

	@Override
	public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
		String path = exchange.getRequest().getPath().value();
		if (!path.startsWith(PREFIX)) {
			return chain.filter(exchange);
		}
		if (properties.getHmacSecret() == null || properties.getHmacSecret().isBlank()) {
			return reject(exchange, "internal api hmac secret not configured");
		}

		return DataBufferUtils.join(exchange.getRequest().getBody()).defaultIfEmpty(
				exchange.getResponse().bufferFactory().wrap(new byte[0])).flatMap(buffer -> {
					byte[] body = new byte[buffer.readableByteCount()];
					buffer.read(body);
					DataBufferUtils.release(buffer);

					String error = verify(exchange, path, body);
					if (error != null) {
						return reject(exchange, error);
					}
					// 校验要读 body，读完就空了；必须把字节"放回去"，否则后续 Controller 拿到空流。
					// 这里用装饰器而不是 mutate().body(...)：ServerHttpRequest.Builder 在 Spring 6
					// 已经没有 body 方法，装饰器是官方推荐的 body 重放方式。
					ServerHttpRequest mutated = new ServerHttpRequestDecorator(exchange.getRequest()) {
						@Override
						public Flux<DataBuffer> getBody() {
							return Flux.just(exchange.getResponse().bufferFactory().wrap(body));
						}
					};
					return chain.filter(exchange.mutate().request(mutated).build());
				});
	}

	// ------------------------------------------------------------------ #

	private String verify(ServerWebExchange exchange, String path, byte[] body) {
		String signature = exchange.getRequest().getHeaders().getFirst(HEADER_SIG);
		String timestamp = exchange.getRequest().getHeaders().getFirst(HEADER_TS);
		String nonce = exchange.getRequest().getHeaders().getFirst(HEADER_NONCE);
		if (signature == null || timestamp == null || nonce == null) {
			return "missing signature headers";
		}

		long ts;
		try {
			ts = Long.parseLong(timestamp);
		}
		catch (NumberFormatException ex) {
			return "invalid timestamp";
		}
		if (Math.abs(Instant.now().getEpochSecond() - ts) > TOLERANCE_SECONDS) {
			return "timestamp expired";
		}
		if (seenNonces.putIfAbsent(nonce, ts) != null) {
			return "duplicated nonce";
		}
		evictNonces();

		String expected = hmac(properties.getHmacSecret(),
				canonical(timestamp, nonce, exchange.getRequest().getMethod().name(), path, body));
		if (!MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8),
				signature.getBytes(StandardCharsets.UTF_8))) {
			return "signature mismatch";
		}
		return null;
	}

	private static String canonical(String ts, String nonce, String method, String path, byte[] body) {
		return String.join("\n", ts, nonce, method.toUpperCase(), path, sha256Hex(body));
	}

	private static String hmac(String secret, String payload) {
		try {
			Mac mac = Mac.getInstance("HmacSHA256");
			mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
			return HexFormat.of().formatHex(mac.doFinal(payload.getBytes(StandardCharsets.UTF_8)));
		}
		catch (Exception ex) {
			throw new IllegalStateException("hmac init failed", ex);
		}
	}

	private static String sha256Hex(byte[] body) {
		try {
			return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(body));
		}
		catch (Exception ex) {
			throw new IllegalStateException("sha256 failed", ex);
		}
	}

	/** nonce 只保留窗口期内的，避免无界增长。 */
	private void evictNonces() {
		if (seenNonces.size() <= NONCE_CACHE_LIMIT) {
			return;
		}
		long deadline = Instant.now().getEpochSecond() - TOLERANCE_SECONDS;
		seenNonces.entrySet().removeIf(entry -> entry.getValue() < deadline);
	}

	private Mono<Void> reject(ServerWebExchange exchange, String reason) {
		log.warn("internal api rejected: path={}, reason={}", exchange.getRequest().getPath(), reason);
		exchange.getResponse().setStatusCode(HttpStatus.UNAUTHORIZED);
		exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
		byte[] payload = ("{\"code\":\"UNAUTHORIZED\",\"message\":\"" + reason + "\"}")
			.getBytes(StandardCharsets.UTF_8);
		DataBuffer buffer = exchange.getResponse().bufferFactory().wrap(payload);
		return exchange.getResponse().writeWith(Mono.just(buffer));
	}

}

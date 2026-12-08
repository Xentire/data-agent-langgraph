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
package com.alibaba.cloud.ai.dataagent.agentruntime.llm;

// New file in the DataAgent derivative (Copyright 2026 xentire). See NOTICE and docs/ATTRIBUTION.md.

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * Java 业务侧获取 LLM 推理结果的唯一出口：回调 Agent 服务。
 *
 * <p>
 * 方向上是**反向**的（Java 是客户端，Agent 是服务端），和 {@code InternalAgentController}
 * 正好相反。之所以要绕这一圈，而不是在 Java 里再建一个 ChatClient：
 *
 * <ul>
 * <li>模型配置只有一份（`model_config` 表），Agent 侧读它、Java 侧也读它，
 * 但**实例化模型**这件事只发生在一个进程里，"运营改了模型但某处没生效"这种问题从根上消失；</li>
 * <li>限流/成本统计/重试策略都集中在一处，不用两边各写一遍再对齐。</li>
 * </ul>
 *
 * <p>
 * 失败语义：**永远返回 null，不抛异常**。调用方都是非关键路径（当前是会话标题），
 * 让它自己降级比让异常穿透到业务线程池安全得多。
 *
 * @author refactor
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class LlmCapabilityClient {

	private static final Duration TIMEOUT = Duration.ofSeconds(15);

	private final WebClient agentWebClient;

	/**
	 * 非流式补全。
	 * @param system 系统提示词，可为空
	 * @param user 用户提示词
	 * @param modelSpec 模型配置（来自 `model_config`）；传 null 表示用 Agent 侧兜底配置
	 * @return 生成文本；失败返回 null
	 */
	public String complete(String system, String user, ModelSpecPayload modelSpec) {
		Map<String, Object> body = new LinkedHashMap<>();
		body.put("system", system == null ? "" : system);
		body.put("user", user);
		if (modelSpec != null) {
			body.put("modelSpec", modelSpec.toMap());
		}

		try {
			// 这里刻意不用 Mono.block()：本方法会被 WebFlux 的 reactive 链路调用
			// （例如 ModelConfigController.testConnection），那时当前线程是 parallel-N，
			// Reactor 会直接抛 "block() ... not supported in thread parallel-N"。
			// toFuture().get() 是 JDK 的等待，不经过 Reactor 的阻塞检查，
			// 请求本身仍由 Netty event loop 异步执行。
			LlmCompleteResponse response = agentWebClient.post()
				.uri("/agent/v1/capabilities/llm/complete")
				.bodyValue(body)
				.retrieve()
				.bodyToMono(LlmCompleteResponse.class)
				.toFuture()
				.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);

			if (response == null) {
				log.warn("llm capability returned empty body");
				return null;
			}
			if (response.error() != null) {
				// error 是业务侧可判定的失败原因（未配置模型 / 上游报错），不是异常
				log.warn("llm capability failed: {}", response.error());
				return null;
			}
			return response.text();
		}
		catch (InterruptedException ex) {
			Thread.currentThread().interrupt();
			log.warn("llm capability interrupted");
			return null;
		}
		catch (Exception ex) {
			// ExecutionException 的 message 只是 "java.net...: xxx"，把 cause 拆出来才看得到原因
			Throwable cause = ex.getCause() == null ? ex : ex.getCause();
			log.warn("llm capability call failed: {}", cause.getMessage());
			return null;
		}
	}

	/** Agent 侧 `LlmCompleteRequest.modelSpec` 的对应结构。 */
	public record ModelSpecPayload(String baseUrl, String apiKey, String model, Integer maxTokens) {

		Map<String, Object> toMap() {
			Map<String, Object> map = new LinkedHashMap<>();
			map.put("baseUrl", baseUrl);
			map.put("apiKey", apiKey);
			map.put("model", model);
			map.put("maxTokens", maxTokens);
			return map;
		}

	}

	record LlmCompleteResponse(String text, Map<String, Integer> usage, String error) {
	}

}

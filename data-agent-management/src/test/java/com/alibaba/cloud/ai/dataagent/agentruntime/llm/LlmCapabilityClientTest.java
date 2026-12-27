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

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

class LlmCapabilityClientTest {

	private static WebClient stubWebClient(String json) {
		return WebClient.builder()
			.exchangeFunction(request -> Mono.just(ClientResponse.create(HttpStatus.OK)
				.header("Content-Type", "application/json")
				.body(json)
				.build()))
			.build();
	}

	/**
	 * 回归：ModelConfigController.testConnection 跑在 WebFlux 的 parallel-N 线程上。
	 * 以前 complete() 内部用 Mono.block()，Reactor 3.7 会直接抛
	 * "block() ... not supported in thread parallel-N"，导致连接测试无论配置是否正确都失败。
	 */
	@Test
	void completeWorksOnReactorParallelThread() {
		LlmCapabilityClient client = new LlmCapabilityClient(
				stubWebClient("{\"text\":\"ok\",\"usage\":{},\"error\":null}"));
		LlmCapabilityClient.ModelSpecPayload spec = new LlmCapabilityClient.ModelSpecPayload(
				"https://api.example.com/v1", "sk-test", "test-model", 2000);

		String result = Mono.fromCallable(() -> client.complete("", "Hello", spec))
			.subscribeOn(Schedulers.parallel())
			.block();

		assertEquals("ok", result);
	}

	@Test
	void completeReturnsNullWhenAgentReportsModelNotConfigured() {
		LlmCapabilityClient client = new LlmCapabilityClient(
				stubWebClient("{\"text\":\"\",\"usage\":{},\"error\":\"MODEL_NOT_CONFIGURED\"}"));

		String result = client.complete("", "Hello", null);

		assertNull(result);
	}

}

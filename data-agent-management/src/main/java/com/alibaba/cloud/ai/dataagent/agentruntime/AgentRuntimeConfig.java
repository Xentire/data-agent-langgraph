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

import io.netty.channel.ChannelOption;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.netty.http.client.HttpClient;

/**
 * Agent 运行时装配。
 *
 * <p>
 * 只装配远程链路。老链路的 `GraphService`（JVM 内那张图）已经整体删除，
 * 所以这里不再有"两个 Bean 谁优先"的问题——Controller 注入的就是这一个。
 *
 * @author refactor
 */
@Configuration
@EnableConfigurationProperties(AgentRuntimeProperties.class)
public class AgentRuntimeConfig {

	/**
	 * 专用 WebClient：SSE 是长连接，必须关掉响应级超时（由 idleTimeout 兜底），
	 * 否则 Reactor Netty 默认的读写超时会把正常的长分析掐断。
	 */
	@Bean
	public WebClient agentWebClient(AgentRuntimeProperties properties) {
		HttpClient httpClient = HttpClient.create()
			.option(ChannelOption.CONNECT_TIMEOUT_MILLIS, (int) properties.getConnectTimeout().toMillis())
			.keepAlive(true);

		return WebClient.builder()
			.baseUrl(properties.getBaseUrl())
			.clientConnector(new ReactorClientHttpConnector(httpClient))
			.defaultHeader("X-Agent-Service-Token", properties.getServiceToken())
			.build();
	}

	@Bean
	public RemoteAgentRuntime remoteAgentRuntime(WebClient agentWebClient, SseProtocolAdapter adapter,
			AgentRuntimeProperties properties, AgentThreadRegistry threadRegistry) {
		return new RemoteAgentRuntime(agentWebClient, adapter, properties, threadRegistry);
	}

}

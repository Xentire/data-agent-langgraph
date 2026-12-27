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

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;

/**
 * Agent 服务连接参数。
 *
 * <p>
 * 灰度期的那批字段（enabled / mode / grayPercent / 白名单 / stickyTtl / fallbackToLegacy）
 * 已随"Java 侧不再有第二套 Agent 实现"一起删除：
 * 当只有一条链路时，"是否启用"这个开关唯一的实际作用就是让人误配之后服务不可用。
 *
 * <p>
 * 因此这里只保留"怎么连"和"等多久"，没有"走不走"。
 *
 * @author refactor
 */
@Data
@ConfigurationProperties(prefix = "agent.runtime")
public class AgentRuntimeProperties {

	/** Agent 服务地址（K8s 内网 Service）。 */
	private String baseUrl = "http://agent-service:8090";

	/** 网关 -> Agent 的服务令牌，对应 Agent 侧 AGENT_GATEWAY_SERVICE_TOKEN。 */
	private String serviceToken = "";

	/** Agent -> 网关（能力 API）的 HMAC 密钥，与 Agent 侧 AGENT_GATEWAY_HMAC_SECRET 保持一致。 */
	private String hmacSecret = "";

	private Duration connectTimeout = Duration.ofSeconds(3);

	/** 空闲超时：超过这么久没有心跳/事件则认为连接已死（Agent 侧 15s 一次心跳）。 */
	private Duration idleTimeout = Duration.ofSeconds(45);

	/** 单次 run 的硬上限，防止异常长尾占住连接。 */
	private Duration runTimeout = Duration.ofMinutes(30);

}

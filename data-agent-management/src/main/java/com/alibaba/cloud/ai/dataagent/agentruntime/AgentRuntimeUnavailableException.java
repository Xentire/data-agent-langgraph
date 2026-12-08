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
 * Agent 服务不可用（连不上、超时、流中断）。
 *
 * <p>
 * 灰度期它带过一个 `fallbackAllowed` 标志，用来决定"能不能悄悄切回老链路"。
 * 老链路删除后这个语义消失了：**没有第二套实现就没有"降级"这个选项**，
 * 剩下唯一正确的行为是如实告诉用户"这次分析失败了，请重试"。
 *
 * <p>
 * 保留这个独立异常类型仍然有价值：controller 可以据此区分
 * "Agent 服务故障（该报警）"和"业务错误（该提示用户改问法）"。
 *
 * @author refactor
 */
public class AgentRuntimeUnavailableException extends RuntimeException {

	public AgentRuntimeUnavailableException(String message) {
		super(message);
	}

	public AgentRuntimeUnavailableException(String message, Throwable cause) {
		super(message, cause);
	}

}

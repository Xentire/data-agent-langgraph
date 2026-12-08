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
package com.alibaba.cloud.ai.dataagent.agentruntime.capability;

// New file in the DataAgent derivative (Copyright 2026 xentire). See NOTICE and docs/ATTRIBUTION.md.

import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.ContextRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.ContextResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.KnowledgeRecallRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.KnowledgeRecallResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PromptRenderRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PromptRenderResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PythonExecuteRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PythonExecuteResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SchemaRecallRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SchemaRecallResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SqlExecuteRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SqlExecuteResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.UsageRequest;

/**
 * 能力门面：Agent 侧能"伸手"的全部范围。
 *
 * <p>
 * 这是整次重构最重要的一个接口——它把"Agent 需要什么"显式化了。
 * 只有这 7 个方法，说明 Agent **不需要**：JDBC、租户表、权限表、文件系统、报表表。
 * 换句话说：**边界是 7 个方法，不是一张架构图。**
 *
 * <p>
 * 实现约定：
 * <ul>
 * <li>所有方法必须是**只读或受控执行**：不得产生业务数据副作用（usage 上报除外）；</li>
 * <li>所有方法都必须内部完成租户/权限校验，不信任 `agentId` 来自哪里；</li>
 * <li>异常一律转成"可判定的失败"（返回带 error 的 DTO 或抛出 {@link CapabilityException}），
 * 不要抛 500 让 Agent 侧瞎猜。</li>
 * </ul>
 *
 * @author refactor
 */
public interface AgentCapabilityFacade {

	ContextResponse resolveContext(ContextRequest request);

	SchemaRecallResponse recallSchema(SchemaRecallRequest request);

	KnowledgeRecallResponse recallKnowledge(KnowledgeRecallRequest request);

	SqlExecuteResponse executeSql(SqlExecuteRequest request);

	PythonExecuteResponse executePython(PythonExecuteRequest request);

	PromptRenderResponse renderPrompt(PromptRenderRequest request);

	void reportUsage(UsageRequest request);

	/** 能力未接线（灰度期允许部分能力缺失，由 Agent 侧降级）。 */
	class CapabilityException extends RuntimeException {

		private final String code;

		public CapabilityException(String code, String message) {
			super(message);
			this.code = code;
		}

		public String getCode() {
			return code;
		}

	}

}

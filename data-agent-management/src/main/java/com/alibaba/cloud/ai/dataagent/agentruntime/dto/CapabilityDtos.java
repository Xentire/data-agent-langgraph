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
package com.alibaba.cloud.ai.dataagent.agentruntime.dto;

// New file in the DataAgent derivative (Copyright 2026 xentire). See NOTICE and docs/ATTRIBUTION.md.

import java.util.List;
import java.util.Map;

/**
 * 内部能力 API 的传输对象。
 *
 * <p>
 * 全部用 record：不可变、无 Lombok、字段即契约。
 * 与 Agent 侧的 pydantic 模型一一对应（camelCase），改字段必须同步改
 * {@code agent-service/app/repository/gateway_repository.py} 与 {@code app/domain/gateway.py}。
 *
 * @author refactor
 */
public final class CapabilityDtos {

	private CapabilityDtos() {
	}

	// ---------------- context ----------------

	public record ContextRequest(String agentId, String query) {
	}

	public record ModelSpec(String baseUrl, String apiKey, String model, Integer maxTokens) {
	}

	public record ContextResponse(String agentId, String dialect, ModelSpec model, Integer maxSqlRetry,
			Integer maxPythonRetry, boolean humanReviewDefault, Integer schemaTopK) {
	}

	// ---------------- schema / knowledge ----------------

	public record SchemaRecallRequest(String agentId, String query, Integer topK) {
	}

	public record SchemaRecallResponse(String schemaText, Integer tableCount) {
	}

	public record KnowledgeRecallRequest(String agentId, String query) {
	}

	public record KnowledgeRecallResponse(String evidence, Integer docCount) {
	}

	// ---------------- execution ----------------

	public record SqlExecuteRequest(String agentId, String sql, Integer maxRows, Integer timeoutMs) {
	}

	public record SqlExecuteResponse(List<String> columns, List<List<Object>> rows, boolean truncated, long elapsedMs,
			String error) {

		public static SqlExecuteResponse failed(String error) {
			return new SqlExecuteResponse(List.of(), List.of(), false, 0L, error);
		}

	}

	public record PythonExecuteRequest(String agentId, String code, String stdin, Integer timeoutMs) {
	}

	public record PythonExecuteResponse(String stdout, String stderr, int exitCode, String error) {
	}

	// ---------------- prompt / usage ----------------

	public record PromptRenderRequest(String agentId, String type, Map<String, Object> variables) {
	}

	public record PromptRenderResponse(String prompt) {
	}

	public record UsageRequest(String threadId, String agentId, String tenantId, List<Map<String, Object>> usage,
			Long elapsedMs) {
	}

}

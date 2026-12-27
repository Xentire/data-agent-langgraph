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

import com.alibaba.cloud.ai.dataagent.agentruntime.capability.AgentCapabilityFacade;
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
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 内部能力 API：Agent 通过它访问一切"事实"。
 *
 * <p>
 * 路径刻意用 `/internal/agent/v1/**`：
 * <ul>
 * <li>`/internal` 前缀不进任何对外反代规则（nginx 只转发 `/api`、`/nl2sql`）；</li>
 * <li>`v1` 版本化，未来 Agent 侧协议升级可以并行提供 v2。</li>
 * </ul>
 *
 * <p>
 * 每个接口都**不含业务编排**：只是把既有 Service 的能力暴露成一个稳定的、面向前端的窄接口。
 * 这样 Java 侧重构（换 ORM、换数据源实现）不会影响 Agent。
 *
 * @author refactor
 */
@Slf4j
@RestController
@RequestMapping("/internal/agent/v1")
@RequiredArgsConstructor
public class InternalAgentController {

	private final AgentCapabilityFacade capabilityFacade;

	@PostMapping("/context")
	public ContextResponse context(@RequestBody ContextRequest request) {
		return capabilityFacade.resolveContext(request);
	}

	@PostMapping("/schema/recall")
	public SchemaRecallResponse schemaRecall(@RequestBody SchemaRecallRequest request) {
		return capabilityFacade.recallSchema(request);
	}

	@PostMapping("/knowledge/recall")
	public KnowledgeRecallResponse knowledgeRecall(@RequestBody KnowledgeRecallRequest request) {
		return capabilityFacade.recallKnowledge(request);
	}

	@PostMapping("/sql/execute")
	public SqlExecuteResponse sqlExecute(@RequestBody SqlExecuteRequest request) {
		// 兜底参数：Agent 侧可能不传，这里给一个保守上限，保证"最坏情况"可控
		int maxRows = request.maxRows() == null ? 200 : Math.min(request.maxRows(), 1000);
		int timeoutMs = request.timeoutMs() == null ? 30_000 : Math.min(request.timeoutMs(), 60_000);
		return capabilityFacade
			.executeSql(new SqlExecuteRequest(request.agentId(), request.sql(), maxRows, timeoutMs));
	}

	@PostMapping("/python/execute")
	public PythonExecuteResponse pythonExecute(@RequestBody PythonExecuteRequest request) {
		int timeoutMs = request.timeoutMs() == null ? 90_000 : Math.min(request.timeoutMs(), 300_000);
		return capabilityFacade
			.executePython(new PythonExecuteRequest(request.agentId(), request.code(), request.stdin(), timeoutMs));
	}

	@PostMapping("/prompt/render")
	public PromptRenderResponse promptRender(@RequestBody PromptRenderRequest request) {
		return capabilityFacade.renderPrompt(request);
	}

	@PostMapping("/usage")
	public ResponseEntity<Void> usage(@RequestBody UsageRequest request) {
		capabilityFacade.reportUsage(request);
		return ResponseEntity.accepted().build();
	}

	/**
	 * 能力未接线 → 501。Agent 侧收到 4xx/5xx 会走各自的降级分支（空证据、失败步骤），
	 * 不会把 500 当成"模型出错"重试。
	 */
	@ExceptionHandler(AgentCapabilityFacade.CapabilityException.class)
	public ResponseEntity<Map<String, Object>> handleCapability(AgentCapabilityFacade.CapabilityException ex) {
		log.warn("capability not available: code={}, msg={}", ex.getCode(), ex.getMessage());
		return ResponseEntity.status(HttpStatus.NOT_IMPLEMENTED)
			.body(Map.of("code", ex.getCode(), "message", ex.getMessage()));
	}

}

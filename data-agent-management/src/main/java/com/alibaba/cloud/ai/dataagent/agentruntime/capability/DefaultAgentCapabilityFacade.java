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
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.ModelSpec;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PromptRenderRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PromptRenderResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PythonExecuteRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.PythonExecuteResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SchemaRecallRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SchemaRecallResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SqlExecuteRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.SqlExecuteResponse;
import com.alibaba.cloud.ai.dataagent.agentruntime.dto.CapabilityDtos.UsageRequest;
import com.alibaba.cloud.ai.dataagent.agentruntime.llm.ActiveModelSpecProvider;
import com.alibaba.cloud.ai.dataagent.agentruntime.llm.LlmCapabilityClient.ModelSpecPayload;
import com.alibaba.cloud.ai.dataagent.bo.DbConfigBO;
import com.alibaba.cloud.ai.dataagent.bo.schema.ResultSetBO;
import com.alibaba.cloud.ai.dataagent.connector.DbQueryParameter;
import com.alibaba.cloud.ai.dataagent.connector.accessor.Accessor;
import com.alibaba.cloud.ai.dataagent.constant.DocumentMetadataConstant;
import com.alibaba.cloud.ai.dataagent.dto.schema.SchemaDTO;
import com.alibaba.cloud.ai.dataagent.entity.AgentKnowledge;
import com.alibaba.cloud.ai.dataagent.mapper.AgentDatasourceMapper;
import com.alibaba.cloud.ai.dataagent.mapper.AgentKnowledgeMapper;
import com.alibaba.cloud.ai.dataagent.service.code.PythonCodeExecutorService;
import com.alibaba.cloud.ai.dataagent.service.code.PythonCodeExecutorService.TaskRequest;
import com.alibaba.cloud.ai.dataagent.service.code.PythonCodeExecutorService.TaskResponse;
import com.alibaba.cloud.ai.dataagent.service.prompt.UserPromptService;
import com.alibaba.cloud.ai.dataagent.service.schema.SchemaService;
import com.alibaba.cloud.ai.dataagent.service.vectorstore.AgentVectorStoreService;
import com.alibaba.cloud.ai.dataagent.util.DatabaseUtil;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.apache.commons.lang3.StringUtils;
import org.springframework.ai.document.Document;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 能力门面：Agent（Python）访问"事实"的**唯一**入口。
 *
 * <p>
 * 这个类是整个拆分里最关键的一层，它决定了边界是否真的成立。三条铁律：
 *
 * <ol>
 * <li>**没有推理**。这里不拼 prompt、不调模型、不做自然语言理解，只做"查/算/执行"。</li>
 * <li>**没有编排**。谁先谁后是 LangGraph 的事，这里每个方法都是独立、无状态的。</li>
 * <li>**失败要说人话**。抛 {@link CapabilityException} 带上机器可判定的 code，
 * Agent 侧据此决定"降级继续"还是"终止并提示用户"。</li>
 * </ol>
 *
 * <p>
 * 与旧实现的区别：所有 `TODO(wire)` 都已落地。旧版召回返回空串、SQL/Python 直接抛 `NOT_WIRED`，
 * 那是为了先冻结协议、让两边能并行开发；现在协议稳定了，空实现反而最危险——
 * 它会安静地让 Agent 拿到空 schema 然后胡编一条 SQL。
 *
 * @author refactor
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class DefaultAgentCapabilityFacade implements AgentCapabilityFacade {

	private final Environment environment;

	private final DatabaseUtil databaseUtil;

	private final SchemaService schemaService;

	private final AgentDatasourceMapper agentDatasourceMapper;

	private final AgentVectorStoreService vectorStoreService;

	private final AgentKnowledgeMapper agentKnowledgeMapper;

	private final PythonCodeExecutorService pythonCodeExecutor;

	private final ActiveModelSpecProvider modelSpecProvider;

	private final UserPromptService userPromptService;

	// ------------------------------------------------------------------ #
	// context
	// ------------------------------------------------------------------ #

	@Override
	public ContextResponse resolveContext(ContextRequest request) {
		String dialect = "MySQL";
		try {
			DbConfigBO dbConfig = databaseUtil.getAgentDbConfig(Long.valueOf(request.agentId()));
			if (StringUtils.isNotBlank(dbConfig.getDialectType())) {
				dialect = dbConfig.getDialectType();
			}
		}
		catch (Exception ex) {
			// 没配数据源不是"请求失败"：让 Agent 先跑起来，到 schema 召回时才给出准确提示。
			// 这里直接抛错的话，前端只能看到一句"服务异常"，而真正的原因是"你没配数据源"。
			log.warn("resolve context without datasource, agentId={}, reason={}", request.agentId(), ex.getMessage());
		}

		int maxSqlRetry = environment.getProperty("spring.ai.alibaba.data-agent.max-sql-retry-count", Integer.class, 3);
		int maxPythonRetry = environment.getProperty("spring.ai.alibaba.data-agent.code-executor.python-max-tries-count",
				Integer.class, 5);
		int schemaTopK = environment.getProperty("spring.ai.alibaba.data-agent.vector-store.table-topk-limit",
				Integer.class, 10);

		return new ContextResponse(request.agentId(), dialect, currentModelSpec(), maxSqlRetry, maxPythonRetry, false,
				schemaTopK);
	}

	// ------------------------------------------------------------------ #
	// schema / knowledge
	// ------------------------------------------------------------------ #

	@Override
	public SchemaRecallResponse recallSchema(SchemaRecallRequest request) {
		Long agentId = Long.valueOf(request.agentId());
		Integer datasourceId = agentDatasourceMapper.selectActiveDatasourceIdByAgentId(agentId);
		if (datasourceId == null) {
			throw new CapabilityException("NO_ACTIVE_DATASOURCE",
					"该智能体没有激活的数据源，请先在「数据源」里绑定并启用一个");
		}

		String query = StringUtils.defaultString(request.query());
		List<Document> tableDocuments = new ArrayList<>(
				schemaService.getTableDocumentsByDatasource(datasourceId, query));
		if (tableDocuments.isEmpty()) {
			// 空召回交给 Agent 决定怎么提示：它需要区分"库是空的"和"你的问题跟库无关"
			return new SchemaRecallResponse("", 0);
		}

		List<String> tableNames = tableDocuments.stream()
			.map(doc -> (String) doc.getMetadata().get(DocumentMetadataConstant.NAME))
			.filter(StringUtils::isNotBlank)
			.distinct()
			.toList();

		// 列文档必须按"召回到的表"再查一次：向量召回只给了表级线索，
		// 直接拿 query 去召回列会命中一堆无关表的同名列
		List<Document> columnDocuments = schemaService.getColumnDocumentsByTableName(datasourceId, tableNames);

		SchemaDTO schemaDTO = new SchemaDTO();
		schemaService.buildSchemaFromDocuments(request.agentId(), columnDocuments, tableDocuments, schemaDTO);
		schemaDTO.setName(resolveSchemaName(tableDocuments));

		String schemaText = SchemaTextBuilder.build(schemaDTO, true);
		log.info("schema recalled: agentId={}, tables={}, ddlLength={}", request.agentId(), tableNames.size(),
				schemaText.length());
		return new SchemaRecallResponse(schemaText, tableNames.size());
	}

	@Override
	public KnowledgeRecallResponse recallKnowledge(KnowledgeRecallRequest request) {
		String agentId = request.agentId();
		String query = StringUtils.defaultString(request.query());

		List<Document> businessTerms = safeRecall(agentId, query, DocumentMetadataConstant.BUSINESS_TERM);
		List<Document> agentKnowledges = safeRecall(agentId, query, DocumentMetadataConstant.AGENT_KNOWLEDGE);

		String evidence = formatEvidence(businessTerms, agentKnowledges);
		log.info("knowledge recalled: agentId={}, businessTerms={}, agentKnowledge={}", agentId, businessTerms.size(),
				agentKnowledges.size());
		return new KnowledgeRecallResponse(evidence, businessTerms.size() + agentKnowledges.size());
	}

	// ------------------------------------------------------------------ #
	// execution
	// ------------------------------------------------------------------ #

	@Override
	public SqlExecuteResponse executeSql(SqlExecuteRequest request) {
		// 先校验再连库：连库动作本身就要消耗连接，还会通过报错泄漏表结构信息
		String safeSql = SqlGuard.assertReadOnly(request.sql());

		Long agentId = Long.valueOf(request.agentId());
		int maxRows = request.maxRows() == null ? 200 : request.maxRows();
		long startedAt = System.currentTimeMillis();

		try {
			DbConfigBO dbConfig = databaseUtil.getAgentDbConfig(agentId);
			Accessor accessor = databaseUtil.getAgentAccessor(agentId);

			DbQueryParameter param = new DbQueryParameter();
			param.setSql(safeSql);
			param.setSchema(dbConfig.getSchema());

			ResultSetBO resultSet = accessor.executeSqlAndReturnObject(dbConfig, param);
			if (resultSet == null) {
				return new SqlExecuteResponse(List.of(), List.of(), false, System.currentTimeMillis() - startedAt, null);
			}
			if (StringUtils.isNotBlank(resultSet.getErrorMsg())) {
				// SQL 语义错误（列不存在、类型不匹配）是**正常的业务反馈**，
				// Agent 要靠它重写 SQL，所以放 error 字段而不是抛异常
				return new SqlExecuteResponse(List.of(), List.of(), false, System.currentTimeMillis() - startedAt,
						resultSet.getErrorMsg());
			}

			List<String> columns = resultSet.getColumn() == null ? List.of() : resultSet.getColumn();
			List<Map<String, String>> rawRows = resultSet.getData() == null ? List.of() : resultSet.getData();

			boolean truncated = rawRows.size() > maxRows;
			List<Map<String, String>> limited = truncated ? rawRows.subList(0, maxRows) : rawRows;

			List<List<Object>> rows = SqlGuard.mask(columns, toRows(columns, limited), maskColumnsFromConfig());

			return new SqlExecuteResponse(columns, rows, truncated, System.currentTimeMillis() - startedAt, null);
		}
		catch (CapabilityException ex) {
			throw ex;
		}
		catch (Exception ex) {
			// 连接失败/权限不足：给 Agent 一个可读原因，它会把这句话转述给用户
			log.error("sql execute failed, agentId={}, sql={}", request.agentId(), safeSql, ex);
			return new SqlExecuteResponse(List.of(), List.of(), false, System.currentTimeMillis() - startedAt,
					"SQL 执行失败：" + rootMessage(ex));
		}
	}

	@Override
	public PythonExecuteResponse executePython(PythonExecuteRequest request) {
		// 依赖清单不从这里传：沙箱的依赖白名单属于基础设施策略（PythonDependencyPolicy），
		// 让 Agent 决定装什么包，等于把沙箱的边界交给了模型
		TaskRequest taskRequest = new TaskRequest(request.code(), StringUtils.defaultString(request.stdin()), List.of());
		TaskResponse response = pythonCodeExecutor.runTask(taskRequest);

		return new PythonExecuteResponse(StringUtils.defaultString(response.stdOut()),
				StringUtils.defaultString(response.stdErr()), response.isSuccess() ? 0 : 1,
				response.isSuccess() ? null : response.exceptionMsg());
	}

	// ------------------------------------------------------------------ #
	// prompt / usage
	// ------------------------------------------------------------------ #

	@Override
	public PromptRenderResponse renderPrompt(PromptRenderRequest request) {
		// 管理端配置的"优化要求"仍然有效：它表达的是业务侧对输出口径的约束，
		// 属于事实而不是推理，所以配置留在 Java、拼装交给 Agent
		List<String> contents = userPromptService.getOptimizationConfigs(request.type(), Long.valueOf(request.agentId()))
			.stream()
			.map(config -> StringUtils.defaultString(config.getSystemPrompt()))
			.filter(StringUtils::isNotBlank)
			.toList();
		return new PromptRenderResponse(String.join("\n\n", contents));
	}

	@Override
	public void reportUsage(UsageRequest request) {
		// 计量目前只打日志：真正出账需要一张独立的计量表，属于产品决策而不是重构范围。
		// 这里先保证"有数据可查"，避免出问题时连一次 run 花了多少 token 都不知道。
		if (request.usage() == null || request.usage().isEmpty()) {
			return;
		}
		int totalTokens = request.usage().stream().mapToInt(entry -> asInt(entry.get("totalTokens"))).sum();
		log.info("agent usage: threadId={}, agentId={}, nodes={}, totalTokens={}, elapsedMs={}", request.threadId(),
				request.agentId(), request.usage().size(), totalTokens, request.elapsedMs());
	}

	// ------------------------------------------------------------------ #
	// 内部
	// ------------------------------------------------------------------ #

	/**
	 * 模型凭证从 `model_config` 表取（唯一来源，见 {@link ActiveModelSpecProvider}）。
	 *
	 * <p>
	 * 这里**不构造 ChatModel**：Java 侧已经没有任何模型客户端，
	 * 只把"用哪个模型"这份配置传给 Agent，由 Agent 自己实例化。
	 * 这样运营在管理端切模型，Agent 下一次 run 就生效，不存在"两边缓存不一致"。
	 */
	private ModelSpec currentModelSpec() {
		ModelSpecPayload payload = modelSpecProvider.current();
		return new ModelSpec(payload.baseUrl(), payload.apiKey(), payload.model(), payload.maxTokens());
	}

	private String resolveSchemaName(List<Document> tableDocuments) {
		// schema 名用于拼 `db.table`；取不到就留空，让 SQL 走当前默认库，比猜错库名安全
		return tableDocuments.stream()
			.map(doc -> doc.getMetadata().get("schema"))
			.filter(Object.class::isInstance)
			.map(Object::toString)
			.filter(StringUtils::isNotBlank)
			.findFirst()
			.orElse("");
	}

	private List<Document> safeRecall(String agentId, String query, String vectorType) {
		try {
			List<Document> documents = vectorStoreService.getDocumentsForAgent(agentId, query, vectorType);
			return documents == null ? List.of() : documents;
		}
		catch (Exception ex) {
			// 一类证据缺失不应该让整条链路中断：业务术语和智能体知识是互相补充的
			log.warn("recall {} failed for agent {}, continue with other sources: {}", vectorType, agentId,
					ex.getMessage());
			return List.of();
		}
	}

	/**
	 * 证据文本格式：`1. [来源: xxx] 内容`。
	 *
	 * <p>
	 * 来源必须显式带上：模型引用证据时需要能说出"依据哪份文档"，
	 * 不带来源的证据很容易被当成模型自己的推断。
	 */
	private String formatEvidence(List<Document> businessTerms, List<Document> agentKnowledges) {
		if (businessTerms.isEmpty() && agentKnowledges.isEmpty()) {
			return "";
		}
		List<String> lines = new ArrayList<>();
		int index = 1;
		for (Document doc : businessTerms) {
			lines.add(index++ + ". [来源: 业务术语] " + StringUtils.defaultString(doc.getText()));
		}
		for (Document doc : agentKnowledges) {
			lines.add(index++ + ". [来源: " + knowledgeSource(doc) + "] " + StringUtils.defaultString(doc.getText()));
		}
		return String.join("\n", lines);
	}

	private String knowledgeSource(Document doc) {
		Object knowledgeId = doc.getMetadata().get(DocumentMetadataConstant.DB_AGENT_KNOWLEDGE_ID);
		if (knowledgeId instanceof Number number) {
			try {
				AgentKnowledge knowledge = agentKnowledgeMapper.selectById(number.intValue());
				if (knowledge != null && StringUtils.isNotBlank(knowledge.getTitle())) {
					return StringUtils.isNotBlank(knowledge.getSourceFilename())
							? knowledge.getTitle() + "-" + knowledge.getSourceFilename() : knowledge.getTitle();
				}
			}
			catch (Exception ex) {
				log.debug("load knowledge title failed, id={}: {}", knowledgeId, ex.getMessage());
			}
		}
		return "知识库";
	}

	/**
	 * ResultSetBO 是 `List<Map<column, value>>`，Agent 侧要的是 `List<List<value>>`：
	 * 按列序拍平。顺序必须跟 columns 严格一致，否则前端表格会整体错列。
	 */
	private List<List<Object>> toRows(List<String> columns, List<Map<String, String>> rows) {
		List<List<Object>> result = new ArrayList<>(rows.size());
		for (Map<String, String> row : rows) {
			List<Object> line = new ArrayList<>(columns.size());
			for (String column : columns) {
				line.add(row.get(column));
			}
			result.add(line);
		}
		return result;
	}

	private Set<String> maskColumnsFromConfig() {
		String raw = environment.getProperty("agent.capability.mask-columns", "");
		if (StringUtils.isBlank(raw)) {
			return Set.of();
		}
		return new LinkedHashSet<>(
				Arrays.stream(raw.split(",")).map(String::trim).filter(StringUtils::isNotBlank).toList());
	}

	private static int asInt(Object value) {
		if (value instanceof Number number) {
			return number.intValue();
		}
		try {
			return value == null ? 0 : Integer.parseInt(value.toString());
		}
		catch (NumberFormatException ex) {
			return 0;
		}
	}

	private static String rootMessage(Throwable ex) {
		Throwable cursor = ex;
		while (cursor.getCause() != null && cursor.getCause() != cursor) {
			cursor = cursor.getCause();
		}
		return StringUtils.defaultIfBlank(cursor.getMessage(), cursor.getClass().getSimpleName());
	}

}

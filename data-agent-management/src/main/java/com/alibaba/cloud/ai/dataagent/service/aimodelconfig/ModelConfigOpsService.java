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
package com.alibaba.cloud.ai.dataagent.service.aimodelconfig;

// Modified by xentire, 2026-11: 模型配置变更后改为通过能力接口通知 Agent 侧刷新

import com.alibaba.cloud.ai.dataagent.agentruntime.llm.LlmCapabilityClient;
import com.alibaba.cloud.ai.dataagent.enums.ModelType;
import com.alibaba.cloud.ai.dataagent.converter.ModelConfigConverter;
import com.alibaba.cloud.ai.dataagent.dto.ModelConfigDTO;
import com.alibaba.cloud.ai.dataagent.entity.ModelConfig;
import lombok.AllArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.ai.embedding.EmbeddingModel;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.util.Objects;

@Slf4j
@Service
@AllArgsConstructor
public class ModelConfigOpsService {

	private final ModelConfigDataService modelConfigDataService;

	private final DynamicModelFactory modelFactory;

	private final AiModelRegistry aiModelRegistry;

	private final EmbeddingModelCompatibilityValidator embeddingModelCompatibilityValidator;

	private final LlmCapabilityClient llmCapabilityClient;

	/**
	 * 专门处理：更新配置并热刷新的聚合逻辑
	 */
	@Transactional(rollbackFor = Exception.class)
	public void updateAndRefresh(ModelConfigDTO dto) {
		ModelConfigDTO currentEmbedding = null;
		if (ModelType.EMBEDDING.getCode().equalsIgnoreCase(dto.getModelType())) {
			currentEmbedding = modelConfigDataService.getActiveConfigByType(ModelType.EMBEDDING);
			if (currentEmbedding != null && Objects.equals(currentEmbedding.getId(), dto.getId())) {
				embeddingModelCompatibilityValidator.validateModelChange(currentEmbedding, dto);
			}
		}
		// 1. 更新数据库
		ModelConfig entity = modelConfigDataService.updateConfigInDb(dto);

		// 2. 检查是否是激活状态
		if (Boolean.TRUE.equals(entity.getIsActive())) {
			try {
				// 3. 刷新内存模型
				log.info("Detected update on active config [{}], refreshing memory...", entity.getModelType());
				refreshMemoryModel(entity.getModelType());
			}
			catch (Exception e) {
				// 抛出异常回滚数据库事务
				throw new RuntimeException("配置更新失败: " + e.getMessage(), e);
			}
		}
	}

	/**
	 * 激活指定配置
	 */
	@Transactional(rollbackFor = Exception.class)
	public void activateConfig(Integer id) {
		// 1. 查数据
		ModelConfig entity = modelConfigDataService.findById(id);
		if (entity == null) {
			throw new RuntimeException("配置不存在");
		}
		if (ModelType.EMBEDDING.equals(entity.getModelType())) {
			ModelConfigDTO current = modelConfigDataService.getActiveConfigByType(ModelType.EMBEDDING);
			ModelConfigDTO target = ModelConfigConverter.toDTO(entity);
			embeddingModelCompatibilityValidator.validateModelChange(current, target);
		}

		// 2. 先更新数据库状态，避免缓存清空后并发请求重新加载旧配置
		log.info("Activating config ID={}, Type={}...", id, entity.getModelType());
		modelConfigDataService.switchActiveStatus(id, entity.getModelType());

		// 3. 清空内存模型，后续请求将从已切换的配置重新加载
		refreshMemoryModel(entity.getModelType());

		log.info("Config ID={} activated successfully.", id);
	}

	/**
	 * 私有方法：根据实体刷新内存代理。
	 *
	 * <p>
	 * 只有 EMBEDDING 需要刷新：Java 侧缓存了 EmbeddingModel 实例（建索引时用）。
	 * CHAT 配置改完**不必通知任何人** —— Agent 每次 run 都重新读 `model_config`，
	 * 这里刻意保留一个显式分支（打一行日志）而不是静默跳过，
	 * 是为了让看日志的人确认"聊天模型确实不需要刷新"，而不是以为哪里漏了。
	 */
	private void refreshMemoryModel(ModelType type) {
		if (ModelType.CHAT.equals(type)) {
			log.info("CHAT model config changed; agent side reads model_config per run, no local cache to refresh.");
		}
		else if (ModelType.EMBEDDING.equals(type)) {
			aiModelRegistry.refreshEmbedding();
		}
		else {
			throw new RuntimeException("未知的模型类型: " + type);
		}
	}

	/**
	 * 测试连接逻辑 注意：这里创建的模型是“临时”的，用完即丢，不会影响当前系统正在运行的模型
	 */
	public void testConnection(Integer id) {
		ModelConfig entity = modelConfigDataService.findById(id);
		if (entity == null) {
			throw new IllegalArgumentException("配置不存在");
		}
		if (entity.getModelType() == null) {
			throw new IllegalArgumentException("未知的模型类型: null");
		}
		testConnection(ModelConfigConverter.toDTO(entity));
	}

	private void testConnection(ModelConfigDTO config) {
		String modelType = config.getModelType();

		try {
			if (ModelType.CHAT.getCode().equalsIgnoreCase(modelType)) {
				testChatModel(config);
			}
			else if (ModelType.EMBEDDING.getCode().equalsIgnoreCase(modelType)) {
				testEmbeddingModel(config);
			}
			else {
				throw new IllegalArgumentException("未知的模型类型: " + modelType);
			}
		}
		catch (Exception e) {
			log.error("Failed to test model connection. Type: {}, provider: {}, model: {}", config.getModelType(),
					config.getProvider(), config.getModelName(), e);
			// 重新抛出异常，让 Controller 捕获并展示给前端
			// 如果是 OpenAiHttpException，通常包含具体的 API 错误信息
			throw new RuntimeException(parseErrorMessage(e));
		}
	}

	private void testChatModel(ModelConfigDTO config) {
		log.info("Testing Chat Model connection, provider: {}, modelName: {}", config.getProvider(),
				config.getModelName());

		// 以前这里 new 一个临时 ChatModel 直接 call("Hello")。现在改成走 Agent 的 LLM 出口，
		// 好处是：**测的就是真实调用路径**。临时 ChatModel 能通、线上路径不通，
		// 是这类"连接测试"最经典的误报来源。
		LlmCapabilityClient.ModelSpecPayload spec = new LlmCapabilityClient.ModelSpecPayload(config.getBaseUrl(),
				config.getApiKey(), config.getModelName(), config.getMaxTokens());
		String response = llmCapabilityClient.complete("", "Hello", spec);

		if (!StringUtils.hasText(response)) {
			throw new RuntimeException("模型未返回内容：请确认 Agent 服务可达，且 base-url / api-key / model 正确");
		}
		log.debug("Chat Model test passed. Response: {}", response);
	}

	private void testEmbeddingModel(ModelConfigDTO config) {
		log.info("Testing Embedding Model connection, provider: {} modelName: {}", config.getProvider(),
				config.getModelName());
		// 1. 创建临时模型
		EmbeddingModel tempModel = modelFactory.createEmbeddingModel(config);

		// 2. 发起请求
		float[] embedding = tempModel.embed("Test");

		// 3. 校验结果
		if (embedding == null || embedding.length == 0) {
			throw new RuntimeException("模型生成的向量为空");
		}
		embeddingModelCompatibilityValidator.validateDimension(embedding.length);
		log.info("Embedding Model test passed. Dimension: {}", embedding.length);
	}

	/**
	 * 辅助方法：提取更友好的错误信息 Spring AI 抛出的异常有时候嵌套很深
	 */
	private String parseErrorMessage(Exception e) {
		String message = e.getMessage();
		if (!StringUtils.hasText(message)) {
			return e.getClass().getSimpleName();
		}
		// 如果是 401，通常是 Key 错
		if (message.contains("401")) {
			return "鉴权失败 (401)，请检查 API Key 是否正确。";
		}
		// 如果是 404，通常是 BaseUrl 或 Path 错
		if (message.contains("404")) {
			return "接口未找到 (404)，请检查 Base URL 或者路径配置地址。";
		}
		// 如果是 429，额度没了
		if (message.contains("429")) {
			return "请求过多或余额不足 (429)，请检查厂商额度。";
		}
		// 其他错误直接返回原样
		return message;
	}

}

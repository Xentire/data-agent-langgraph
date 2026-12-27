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

import com.alibaba.cloud.ai.dataagent.dto.ModelConfigDTO;
import com.alibaba.cloud.ai.dataagent.enums.ModelType;
import com.alibaba.cloud.ai.dataagent.service.aimodelconfig.ModelConfigDataService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.apache.commons.lang3.StringUtils;
import org.springframework.stereotype.Component;

/**
 * 读取"当前生效的模型配置"。
 *
 * <p>
 * 这个类存在的理由只有一个：**模型配置只能有一个读法**。
 * 之前 Agent 侧从 Environment 读、业务侧从 `model_config` 表读，
 * 结果就是运营在管理端切了模型，分析接口生效了、会话标题还是旧模型，
 * 而这种"部分生效"没有任何报错，只会表现为"某天开始标题变难看了"。
 *
 * <p>
 * 现在 Java 侧所有需要模型信息的地方（能力 API 的 context、会话标题）都问这里，
 * 而模型实例的创建一律由 Agent 侧完成。
 *
 * @author refactor
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class ActiveModelSpecProvider {

	private final ModelConfigDataService modelConfigDataService;

	/**
	 * 返回当前激活的 CHAT 模型配置。
	 *
	 * <p>
	 * 查不到时返回 **空字段的 payload 而不是 null**：调用方（能力 API）需要一个结构完整的对象，
	 * 让 Agent 侧去决定"缺配置时用本地兜底还是直接失败"，判断权不应该在 Java。
	 */
	public LlmCapabilityClient.ModelSpecPayload current() {
		try {
			ModelConfigDTO config = modelConfigDataService.getActiveConfigByType(ModelType.CHAT);
			if (config == null) {
				log.warn("no active CHAT model configured");
				return new LlmCapabilityClient.ModelSpecPayload("", "", "", null);
			}
			return new LlmCapabilityClient.ModelSpecPayload(StringUtils.defaultString(config.getBaseUrl()),
					StringUtils.defaultString(config.getApiKey()), StringUtils.defaultString(config.getModelName()),
					config.getMaxTokens());
		}
		catch (Exception ex) {
			log.warn("failed to read active model config: {}", ex.getMessage());
			return new LlmCapabilityClient.ModelSpecPayload("", "", "", null);
		}
	}

}

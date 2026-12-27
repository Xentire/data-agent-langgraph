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

import com.alibaba.cloud.ai.dataagent.dto.ModelConfigDTO;
import com.alibaba.cloud.ai.dataagent.enums.ModelType;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.ai.embedding.EmbeddingModel;
import org.springframework.stereotype.Component;

/**
 * 当前生效模型的注册表。
 *
 * <p>
 * 只保留 **Embedding**，删掉了原来的 ChatClient：向量化是数据加工（建索引发生在业务侧），
 * 而对话推理已经整体下沉到 Agent 服务。保留一个没人调用的 `getChatClient()`
 * 是最坏的选择——它会让下一个人以为"Java 还能直接调模型"，然后又把 prompt 写回业务层。
 *
 * <p>
 * 于是"改模型"这件事在两侧的心智模型变得很简单：
 * <ul>
 * <li>Embedding 改了 → 需要重建索引（这里清缓存，业务侧重新初始化数据源）；</li>
 * <li>Chat 改了 → 什么都不用做，Agent 下一次 run 读 `model_config` 自然生效。</li>
 * </ul>
 *
 * @author vlsmb
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class AiModelRegistry {

	private final DynamicModelFactory modelFactory;

	private final ModelConfigDataService modelConfigDataService;

	// 缓存对象 (volatile 保证可见性)
	private volatile EmbeddingModel currentEmbeddingModel;

	/**
	 * 获取 EmbeddingModel (懒加载 + 缓存)。
	 */
	public EmbeddingModel getEmbeddingModel() {
		if (currentEmbeddingModel == null) {
			synchronized (this) {
				if (currentEmbeddingModel == null) {
					log.info("Initializing global EmbeddingModel...");
					try {
						ModelConfigDTO config = modelConfigDataService.getActiveConfigByType(ModelType.EMBEDDING);
						if (config != null) {
							currentEmbeddingModel = modelFactory.createEmbeddingModel(config);
						}
					}
					catch (Exception e) {
						throw new IllegalStateException("Failed to initialize the active EMBEDDING model", e);
					}

					if (currentEmbeddingModel == null) {
						throw new IllegalStateException(
								"No active EMBEDDING model configured. Please configure it in the dashboard.");
					}
				}
			}
		}
		return currentEmbeddingModel;
	}

	// =========================================================
	// 刷新/重置缓存 (用于热切换)
	// =========================================================

	public void refreshEmbedding() {
		this.currentEmbeddingModel = null;
		log.info("Embedding cache cleared.");
	}

}

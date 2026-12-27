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

import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;

import java.util.Map;
import java.util.Optional;

/**
 * conversationId -> threadId 的进程内映射。
 *
 * <p>
 * 为什么需要它：前端"停止生成"按钮只能保证带上 conversationId，threadId 是 SSE 事件里
 * 后到的（见 `data-agent-frontend-nuxt/app/services/graph/index.ts` 的 `latestThreadId`）。
 * 用户在首帧之前点停止时，Java 手里只有 conversationId，而 Agent 侧只认 threadId。
 *
 * <p>
 * 为什么不用 Redis：这里存的是**纯路由信息**，丢了最坏结果是"这一次停止没生效"，
 * 下一次刷新就会重建。为了这种可丢弃的数据引入一次跨网络读，得不偿失。
 *
 * <p>
 * 容量上限 10k：多实例部署时天然不共享，所以这只是一个**尽力而为**的优化，
 * 不做 TTL 扫描（扫描本身的开销比数据本身更大），靠 LRU 淘汰。
 *
 * @author refactor
 */
@Component
public class AgentThreadRegistry {

	private static final int MAX_ENTRIES = 10_000;

	private final Map<String, String> conversationToThread = new java.util.LinkedHashMap<>(256, 0.75f, true) {

		@Override
		protected boolean removeEldestEntry(Map.Entry<String, String> eldest) {
			return size() > MAX_ENTRIES;
		}

	};

	public void register(String conversationId, String threadId) {
		if (!StringUtils.hasText(conversationId) || !StringUtils.hasText(threadId)) {
			return;
		}
		synchronized (conversationToThread) {
			conversationToThread.put(conversationId, threadId);
		}
	}

	public Optional<String> threadOf(String conversationId) {
		if (!StringUtils.hasText(conversationId)) {
			return Optional.empty();
		}
		synchronized (conversationToThread) {
			return Optional.ofNullable(conversationToThread.get(conversationId));
		}
	}

	/** 会话结束后清理，避免长期运行把这张表撑到上限。 */
	public void forget(String conversationId) {
		if (!StringUtils.hasText(conversationId)) {
			return;
		}
		synchronized (conversationToThread) {
			conversationToThread.remove(conversationId);
		}
	}

	int size() {
		synchronized (conversationToThread) {
			return conversationToThread.size();
		}
	}

}

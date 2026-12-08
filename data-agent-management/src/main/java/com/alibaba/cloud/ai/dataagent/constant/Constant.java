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
package com.alibaba.cloud.ai.dataagent.constant;

/**
 * 业务侧常量。
 *
 * <p>
 * 这里原本有 40 多个 `XXX_NODE_OUTPUT` / `PLAN_*` 常量，它们是 JVM 内那张图的 state key。
 * 图搬去 Python 之后，这些 key 的持有者变成了 LangGraph 的 state schema，
 * Java 再留一份就等于维护两套真相——所以整批删掉，只保留业务表/向量元数据真正用到的三个。
 *
 * @author zhangshenghang
 */
public final class Constant {

	private Constant() {

	}

	public static final String PROJECT_PROPERTIES_PREFIX = "spring.ai.alibaba.data-agent";

	/** 向量文档元数据里的智能体 id，召回时按它做租户隔离。 */
	public static final String AGENT_ID = "agentId";

	/** 向量文档元数据里的数据源 id。 */
	public static final String DATASOURCE_ID = "datasourceId";

}

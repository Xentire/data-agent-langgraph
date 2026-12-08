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

import com.alibaba.cloud.ai.dataagent.dto.schema.ColumnDTO;
import com.alibaba.cloud.ai.dataagent.dto.schema.SchemaDTO;
import com.alibaba.cloud.ai.dataagent.dto.schema.TableDTO;
import org.apache.commons.collections.CollectionUtils;
import org.apache.commons.lang3.BooleanUtils;
import org.apache.commons.lang3.StringUtils;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.stream.Collectors;

/**
 * 把 {@link SchemaDTO} 序列化成给模型看的表结构文本。
 *
 * <p>
 * 这段逻辑原先长在 `PromptHelper#buildMixMacSqlDbPrompt` 里，和一堆 prompt 模板混在一起。
 * 它其实是**纯格式化**——不含任何 LLM 调用、没有任何模板变量，因此留在 Java 侧完全合理：
 * Agent 需要的是"这个库有哪些列"，而不是"prompt 长什么样"。
 *
 * <p>
 * 格式刻意保持与原实现逐字一致（`# Table: xxx` + 括号包列的伪 DDL）：
 * 模型对训练期见过的格式更敏感，为了"看起来更规范"改格式，通常换来的是 SQL 准确率下降。
 *
 * @author refactor
 */
public final class SchemaTextBuilder {

	private SchemaTextBuilder() {
	}

	/** @param withColumnType 是否带列类型；不带能让 prompt 短一半，但生成的 CAST 往往不准 */
	public static String build(SchemaDTO schemaDTO, boolean withColumnType) {
		if (schemaDTO == null || CollectionUtils.isEmpty(schemaDTO.getTable())) {
			return "";
		}
		StringBuilder sb = new StringBuilder();
		sb.append("【DB_ID】 ").append(StringUtils.defaultString(schemaDTO.getName(), "")).append("\n");
		for (TableDTO tableDTO : schemaDTO.getTable()) {
			sb.append(buildTable(tableDTO, withColumnType)).append("\n");
		}
		if (CollectionUtils.isNotEmpty(schemaDTO.getForeignKeys())) {
			sb.append("【Foreign keys】\n").append(StringUtils.join(schemaDTO.getForeignKeys(), "\n"));
		}
		return sb.toString();
	}

	public static String buildTable(TableDTO tableDTO, boolean withColumnType) {
		StringBuilder sb = new StringBuilder();
		sb.append("# Table: ").append(tableDTO.getName());
		if (!StringUtils.equals(tableDTO.getName(), tableDTO.getDescription())) {
			sb.append(StringUtils.isBlank(tableDTO.getDescription()) ? "" : ", " + tableDTO.getDescription())
				.append("\n");
		}
		else {
			sb.append("\n");
		}
		sb.append("[\n");

		List<String> columnLines = new ArrayList<>();
		for (ColumnDTO columnDTO : tableDTO.getColumn()) {
			StringBuilder line = new StringBuilder();
			line.append("(")
				.append(columnDTO.getName())
				.append(withColumnType
						? ":" + StringUtils.defaultString(columnDTO.getType(), "").toUpperCase(Locale.ROOT) : "");
			if (!StringUtils.equals(columnDTO.getDescription(), columnDTO.getName())) {
				line.append(", ").append(StringUtils.defaultString(columnDTO.getDescription(), ""));
			}
			if (CollectionUtils.isNotEmpty(tableDTO.getPrimaryKeys())
					&& tableDTO.getPrimaryKeys().contains(columnDTO.getName())) {
				line.append(", Primary Key");
			}
			// 枚举值示例对"该用哪个状态码"这类问题极有效，但最多给 3 个：
			// 全量示例会把 prompt 撑爆，反而稀释了表结构本身
			List<String> enumData = Optional.ofNullable(columnDTO.getData())
				.orElse(new ArrayList<>())
				.stream()
				.filter(d -> !StringUtils.isEmpty(d))
				.collect(Collectors.toList());
			if (CollectionUtils.isNotEmpty(enumData) && !"id".equals(columnDTO.getName())) {
				line.append(", Examples: [");
				line.append(StringUtils.join(enumData.subList(0, Math.min(3, enumData.size())), ",")).append("]");
			}
			line.append(")");
			columnLines.add(line.toString());
		}
		sb.append(StringUtils.join(columnLines, ",\n"));
		sb.append("\n]");
		return sb.toString();
	}

	static boolean isTrue(Boolean value) {
		return BooleanUtils.isTrue(value);
	}

}

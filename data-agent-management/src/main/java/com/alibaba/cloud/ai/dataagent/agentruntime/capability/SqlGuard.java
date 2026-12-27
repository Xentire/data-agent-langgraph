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

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * SQL 执行前的最后一道闸门。
 *
 * <p>
 * 为什么这一层必须留在 Java，而不是交给 Agent 侧"自觉只生成 SELECT"：
 * 模型是概率系统，**任何"靠提示词保证安全"的设计都等于没有安全**。
 * 生成 SQL 的是 Python，但真正握着数据源凭证、能连库的是 Java ——
 * 谁有权限，谁就必须自己校验，这是不可委托的责任。
 *
 * <p>
 * 三道检查：
 * <ol>
 * <li>**只读**：必须以 SELECT / WITH 开头，且不含写操作关键字；</li>
 * <li>**单语句**：拒绝 `;` 后还有内容，防 `SELECT 1; DROP TABLE x` 这类叠加；</li>
 * <li>**脱敏**：结果集里命中敏感列的取值替换为掩码。</li>
 * </ol>
 *
 * <p>
 * 刻意不做的事：**不解析 SQL 语法树**。完整的 SQL 解析器体积极大，而这里要防的是
 * "模型误生成写操作"，不是"恶意构造的注入"——后者由数据源账号的最小权限兜底。
 */
public final class SqlGuard {

	/** 允许的起始关键字。EXPLAIN / DESC 也放行：它们只读，且排查慢查询时常用。 */
	private static final Set<String> ALLOWED_HEAD = Set.of("SELECT", "WITH", "EXPLAIN", "DESC", "DESCRIBE", "SHOW");

	/**
	 * 写操作/权限操作关键字。
	 *
	 * <p>
	 * 用 {@code \b} 而不是 {@code contains}：`update_time`、`create_by` 这类列名极常见，
	 * 朴素匹配会把正常查询全部拒掉，最后被迫关掉校验——那才是真正的风险。
	 */
	private static final Pattern FORBIDDEN = Pattern.compile(
			"\\b(INSERT|UPDATE|DELETE|MERGE|UPSERT|DROP|ALTER|TRUNCATE|CREATE|RENAME|GRANT|REVOKE|CALL|EXEC|EXECUTE|LOAD|COPY|VACUUM|ANALYZE)\\b",
			Pattern.CASE_INSENSITIVE);

	/** 读文件 / 写文件 / 命令执行：只读账号也拦不住这类，必须在语句层面拒绝。 */
	private static final Pattern DANGEROUS_FILE = Pattern.compile(
			"\\b(INTO\\s+OUTFILE|INTO\\s+DUMPFILE|LOAD_FILE|pg_read_file|pg_ls_dir|xp_cmdshell|sp_executesql)\\b",
			Pattern.CASE_INSENSITIVE);

	/** 行/列注释：先剥掉再判断，否则注释里的关键字会误伤。 */
	private static final Pattern LINE_COMMENT = Pattern.compile("--[^\\n]*");

	private static final Pattern BLOCK_COMMENT = Pattern.compile("/\\*.*?\\*/", Pattern.DOTALL);

	/**
	 * 默认脱敏列：按列名包含匹配（小写）。
	 *
	 * <p>
	 * 只放"泄露即事故"的凭证类字段。手机号、邮箱没有默认打开：
	 * 它们恰恰是用户做客户分析时真正要看的维度，默认遮掉会让功能变得不可用；
	 * 需要更严格时通过 `agent.capability.mask-columns` 追加。
	 */
	private static final Set<String> DEFAULT_MASK_TOKENS = Set.of("password", "passwd", "pwd", "secret", "token",
			"api_key", "apikey", "access_key", "secret_key", "private_key", "salt", "credential", "id_card", "idcard",
			"bank_card", "bankcard");

	private static final String MASK = "***";

	private SqlGuard() {
	}

	/**
	 * 只读校验。通过返回清洗后的 SQL（已剥注释、去尾分号）。
	 * @throws AgentCapabilityFacade.CapabilityException 非只读语句
	 */
	public static String assertReadOnly(String sql) {
		if (sql == null || sql.isBlank()) {
			throw new AgentCapabilityFacade.CapabilityException("SQL_EMPTY", "SQL 为空");
		}
		String cleaned = BLOCK_COMMENT.matcher(LINE_COMMENT.matcher(sql).replaceAll(" ")).replaceAll(" ").trim();
		while (cleaned.endsWith(";")) {
			cleaned = cleaned.substring(0, cleaned.length() - 1).trim();
		}
		if (cleaned.isBlank()) {
			throw new AgentCapabilityFacade.CapabilityException("SQL_EMPTY", "SQL 为空");
		}

		// 多语句：去掉尾分号后还剩分号，说明拼接了第二条语句
		if (cleaned.indexOf(';') >= 0) {
			throw new AgentCapabilityFacade.CapabilityException("SQL_MULTI_STATEMENT", "只允许执行单条 SQL");
		}

		String head = cleaned.split("\\s+", 2)[0].toUpperCase(Locale.ROOT);
		if (!ALLOWED_HEAD.contains(head)) {
			throw new AgentCapabilityFacade.CapabilityException("SQL_NOT_READONLY",
					"只允许执行查询语句，当前语句以 " + head + " 开头");
		}
		if (FORBIDDEN.matcher(cleaned).find()) {
			throw new AgentCapabilityFacade.CapabilityException("SQL_NOT_READONLY", "语句中包含写操作关键字，已拒绝执行");
		}
		if (DANGEROUS_FILE.matcher(cleaned).find()) {
			throw new AgentCapabilityFacade.CapabilityException("SQL_FORBIDDEN_FUNCTION", "语句中包含文件/命令类函数，已拒绝执行");
		}
		return cleaned;
	}

	/**
	 * 结果集脱敏。返回掩码后的行，**不修改传入的集合**（调用方可能还要用原始数据落库）。
	 */
	public static List<List<Object>> mask(List<String> columns, List<List<Object>> rows, Set<String> extraTokens) {
		if (columns == null || columns.isEmpty() || rows == null || rows.isEmpty()) {
			return rows == null ? List.of() : rows;
		}
		Set<String> tokens = new LinkedHashSet<>(DEFAULT_MASK_TOKENS);
		if (extraTokens != null) {
			extraTokens.stream().filter(t -> t != null && !t.isBlank()).map(t -> t.trim().toLowerCase(Locale.ROOT))
				.forEach(tokens::add);
		}

		List<Integer> maskIndexes = new ArrayList<>();
		for (int i = 0; i < columns.size(); i++) {
			String name = columns.get(i) == null ? "" : columns.get(i).toLowerCase(Locale.ROOT);
			boolean hit = tokens.stream().anyMatch(name::contains);
			if (hit) {
				maskIndexes.add(i);
			}
		}
		if (maskIndexes.isEmpty()) {
			return rows;
		}

		List<List<Object>> masked = new ArrayList<>(rows.size());
		for (List<Object> row : rows) {
			List<Object> copy = new ArrayList<>(row);
			for (int index : maskIndexes) {
				if (index < copy.size() && copy.get(index) != null) {
					copy.set(index, MASK);
				}
			}
			masked.add(copy);
		}
		return masked;
	}

}

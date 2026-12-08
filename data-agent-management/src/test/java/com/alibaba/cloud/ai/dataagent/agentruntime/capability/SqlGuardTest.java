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

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

/**
 * 只读闸门的回归测试。
 *
 * <p>
 * 生成 SQL 的是模型，执行 SQL 的是 Java。这一层是"模型被诱导写库"与"生产数据被删"
 * 之间唯一的东西，所以用例要同时覆盖两个方向：**该拒的必须拒**、**该放的必须放**。
 * 后者同样重要——误杀太狠，最后一定会有人把校验关掉。
 */
class SqlGuardTest {

	@Test
	void select_passes() {
		assertEquals("SELECT * FROM orders", SqlGuard.assertReadOnly("  SELECT * FROM orders  "));
	}

	@Test
	void cte_passes() {
		String sql = "WITH t AS (SELECT id FROM orders) SELECT count(*) FROM t";
		assertEquals(sql, SqlGuard.assertReadOnly(sql));
	}

	@Test
	void explainAndShow_pass() {
		assertNotNull(SqlGuard.assertReadOnly("EXPLAIN SELECT * FROM orders"));
		assertNotNull(SqlGuard.assertReadOnly("SHOW TABLES"));
		assertNotNull(SqlGuard.assertReadOnly("DESC orders"));
	}

	@Test
	void trailingSemicolon_isStripped() {
		assertEquals("SELECT 1", SqlGuard.assertReadOnly("SELECT 1;"));
	}

	@Test
	void columnNamesContainingKeywords_pass() {
		// update_time / create_by 这类列名极常见，朴素匹配会把正常查询全拒掉
		String sql = "SELECT update_time, create_by, deleted_at FROM orders";
		assertEquals(sql, SqlGuard.assertReadOnly(sql));
	}

	@Test
	void keywordsInsideComments_areIgnored() {
		String sql = "SELECT id FROM orders -- 不要 DELETE 数据";
		assertEquals("SELECT id FROM orders", SqlGuard.assertReadOnly(sql));
	}

	@Test
	void blockComment_isStripped() {
		assertEquals("SELECT 1", SqlGuard.assertReadOnly("/* DROP TABLE x */ SELECT 1"));
	}

	@Test
	void update_isRejected() {
		assertCode("SQL_NOT_READONLY", "UPDATE orders SET amount = 0");
	}

	@Test
	void delete_isRejected() {
		assertCode("SQL_NOT_READONLY", "DELETE FROM orders");
	}

	@Test
	void drop_isRejected() {
		assertCode("SQL_NOT_READONLY", "DROP TABLE orders");
	}

	@Test
	void selectWithSubqueryWrite_isRejected() {
		// 首个关键字是 SELECT，但整体仍是写操作（MySQL 允许 SELECT ... INTO OUTFILE）
		assertCode("SQL_FORBIDDEN_FUNCTION", "SELECT * FROM orders INTO OUTFILE '/tmp/dump.txt'");
	}

	@Test
	void stackedStatements_areRejected() {
		assertCode("SQL_MULTI_STATEMENT", "SELECT 1; DROP TABLE orders");
	}

	@Test
	void blankSql_isRejected() {
		assertCode("SQL_EMPTY", "   ");
		assertCode("SQL_EMPTY", null);
		assertCode("SQL_EMPTY", "-- 只有注释");
	}

	// ------------------------------------------------------------------ #
	// 脱敏
	// ------------------------------------------------------------------ #

	@Test
	void mask_hidesCredentialColumns() {
		List<String> columns = List.of("id", "user_name", "password", "api_key");
		List<List<Object>> rows = List.of(new ArrayList<>(Arrays.asList("1", "alice", "p@ss", "sk-1")));

		List<List<Object>> masked = SqlGuard.mask(columns, rows, Set.of());

		assertEquals(List.of("1", "alice", "***", "***"), masked.get(0));
	}

	@Test
	void mask_doesNotMutateInput() {
		List<String> columns = List.of("password");
		List<List<Object>> rows = new ArrayList<>();
		rows.add(new ArrayList<>(List.of("p@ss")));

		SqlGuard.mask(columns, rows, Set.of());

		assertEquals("p@ss", rows.get(0).get(0), "调用方可能还要用原始数据，不能就地改");
	}

	@Test
	void mask_extraColumnsFromConfig() {
		List<String> columns = List.of("phone", "amount");
		List<List<Object>> rows = List.of(new ArrayList<>(Arrays.asList("13800000000", "100")));

		List<List<Object>> masked = SqlGuard.mask(columns, rows, Set.of("PHONE"));

		assertEquals(List.of("***", "100"), masked.get(0));
	}

	@Test
	void mask_noSensitiveColumn_returnsRowsUnchanged() {
		List<String> columns = List.of("region", "amount");
		List<List<Object>> rows = List.of(new ArrayList<>(Arrays.asList("华东", "100")));

		assertSame(rows, SqlGuard.mask(columns, rows, Set.of()));
	}

	@Test
	void mask_nullValue_staysNull() {
		List<String> columns = List.of("password");
		List<List<Object>> rows = List.of(new ArrayList<>(Arrays.asList((Object) null)));

		assertNull(SqlGuard.mask(columns, rows, Set.of()).get(0).get(0));
	}

	private static void assertCode(String expectedCode, String sql) {
		AgentCapabilityFacade.CapabilityException ex = assertThrows(
				AgentCapabilityFacade.CapabilityException.class, () -> SqlGuard.assertReadOnly(sql));
		assertEquals(expectedCode, ex.getCode(), "拒绝原因要机器可判定，Agent 侧据此决定是否重试");
	}

}

# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""SQL 执行（唯一真正跑数据库的节点）。

两个重要的容量控制：

1. **结果集不进 checkpoint 全量**：`sql_result` 只留前 50 行给前端，step_results 里留前 200 行给下游计算。
   checkpoint 每个节点完成就写一次，塞 5000 行进 Redis 会把单次写放大到 MB 级。
2. **执行失败不重试，重试的是"重新生成 SQL"**（路由回 sql_generate，而不是重跑同一条）。
   重跑一条语法错误的 SQL 只会得到同一个错误，还多花一次数据库往返。

Repository 层对 SQL 是 `retries=0`，与这里的设计是一致的：重试语义归图，不归 HTTP 客户端。
"""

from __future__ import annotations

import json
from typing import Any

from app.domain.gateway import GatewayError
from app.domain.names import NodeName
from app.domain.text_type import TextType
from app.graph.deps import GraphDeps
from app.graph.emit import emit, get_writer
from app.graph.nodes.common import SQL_MAX_ROWS, UI_ROWS, step_result
from app.graph.state import AgentState


def build_sql_execute_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        sql = state.get("sql") or ""
        try:
            result = await deps.gateway.execute_sql(state["agent_id"], sql, max_rows=SQL_MAX_ROWS)
        except GatewayError as exc:
            return {
                "sql_error": f"执行通道异常：{exc}",
                "sql_retry": int(state.get("sql_retry") or 0) + 1,
                "node_errors": [{"node": NodeName.SQL_EXECUTE, "error": exc.code}],
            }

        if not result.ok:
            return {
                "sql_error": result.error or "SQL 执行失败",
                "sql_retry": int(state.get("sql_retry") or 0) + 1,
            }

        ui_rows = result.rows[:UI_ROWS]
        payload = {
            "columns": result.columns,
            "rows": ui_rows,
            "rowCount": len(result.rows),
            "truncated": result.truncated or len(result.rows) > len(ui_rows),
            "elapsedMs": result.elapsed_ms,
        }
        emit(
            get_writer(),
            "token",
            node=NodeName.SQL_EXECUTE,
            text=json.dumps(payload, ensure_ascii=False, default=str),
            textType=TextType.RESULT_SET.value,
            final=True,
        )

        step = step_result(
            state,
            node=NodeName.SQL_EXECUTE,
            ok=True,
            summary=f"查询返回 {len(result.rows)} 行",
            sql=sql,
            columns=result.columns,
            rows=result.rows,
            row_count=len(result.rows),
            truncated=result.truncated,
            elapsed_ms=result.elapsed_ms,
        )
        return {
            "sql_result": payload,
            "sql_retry": 0,
            "sql_error": "",
            "step_results": [step],
        }

    return node

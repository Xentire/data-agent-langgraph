# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""语义一致性校验（对应 Java 的 SemanticConsistencyNode）：用模型给自己的 SQL 做 code review。

这道检查查的不是语法（语法错执行器会告诉你），而是**语义漂移**：
"按品类统计营收" 生成了 `SUM(cost)`；时间范围说的是"上月"写成了近 7 天。
这类错误执行器查不出来，用户看到的却是一个完全合理的数字。

**先用机械规则过一遍，再问模型。** 顺序不能反：
- 机械规则是确定性的（`domain/sql_checks.py`），命中就等于"这条 SQL 一定算不出同比"，
  没有必要再花一次模型调用去问"你觉得一致吗"——模型面对一条语法漂亮、口径错误的 SQL
  经常答 consistent=true（真实案例：窗口截成 12 个月 + `LAG(x,12)`，问答双向都"一致"）。
- 模型那一层负责机械规则覆盖不到的部分（指标选错、维度漏掉、时间范围理解偏）。
两层是互补关系，不是替代关系。

默认通过（`consistent` 缺省 True）：模型偶尔不按 JSON 回答时，
不能因为解析失败就把一条其实正确的 SQL 判死。
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.domain.llm import LlmUsage, to_messages
from app.domain.names import NodeName
from app.domain.sql_checks import check_sql
from app.graph.deps import GraphDeps
from app.graph.nodes.common import current_instruction
from app.graph.parse import as_bool, as_text, json_object
from app.graph.prompts import local
from app.graph.state import AgentState

log = get_logger(__name__)


def build_semantic_check_node(deps: GraphDeps):
    async def node(state: AgentState) -> dict[str, Any]:
        # ---- 第一层：机械校验（确定性，不花 token） ---- #
        # 注意最后一个判断：重试用尽后**放行**，不再拦。
        # 拦到底会让 route_after_semantic 走 END，用户拿到的是一句"没有生成有效结论"；
        # 而这条 SQL 往往只有同比那一列是错的，GMV / 明细 / 报告都还有价值。
        # 让报告如实写"同比不可用"，比整轮失败更接近可用。
        retry = int(state.get("sql_retry") or 0)
        issues = check_sql(state.get("sql", ""))
        if issues and retry < deps.settings.max_sql_retry:
            log.info(
                "sql mechanical check failed: thread=%s attempt=%d rules=%s",
                state.get("thread_id"),
                retry + 1,
                [issue.rule for issue in issues],
            )
            return {
                "sql_retry": retry + 1,
                "sql_error": "SQL 机械校验未通过：" + " ".join(issue.message for issue in issues),
            }

        # ---- 第二层：模型语义校验 ---- #
        usage = LlmUsage()
        raw = await deps.complete(
            state,
            to_messages(
                None,
                local(
                    "semantic-check",
                    instruction=current_instruction(state),
                    sql=state.get("sql", ""),
                ),
            ),
            usage,
            temperature=0,
        )
        data = json_object(raw) or {}
        consistent = as_bool(data.get("consistent"), default=True)
        out: dict[str, Any] = {"usage": [deps.usage_entry(NodeName.SEMANTIC_CHECK, usage)]}
        if not consistent:
            out["sql_retry"] = int(state.get("sql_retry") or 0) + 1
            out["sql_error"] = f"语义校验未通过：{as_text(data.get('reason'), 200)}"
        return out

    return node

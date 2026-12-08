# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.

"""Prompt 模板（本地兜底）。

优先级：**网关 `user_prompt_config` 中已启用的优化配置 > 本地模板**。
本地模板只保证"没有配置也能跑"，不追求最优；运营想调 prompt，改 DB 即可，不用发版。

变量占位统一用 `${var}`（`string.Template`），避免模型输出里的 `{}` 与 `str.format` 打架。
"""

from __future__ import annotations

from string import Template

INTENT = Template(
    """你是数据分析入口的分类器。判断用户问题属于哪一类，只输出一个词：
- analysis：需要对数据库做查询/统计/分析/对比
- chitchat：寒暄、感谢、能力询问
- unsupported：与数据无关的请求（写代码、闲聊八卦、越权请求）

用户问题：
${query}

只输出 analysis / chitchat / unsupported 之一。"""
)

QUERY_ENHANCE = Template(
    """把用户当前问题改写成**可以独立检索与执行**的完整问题。

规则：
1. 补全多轮对话中被省略的主语、时间范围、维度。
2. 保留原始业务口径，不要臆造字段。
3. 只输出改写后的问题本身，不要解释。

多轮上下文：
${history}

当前问题：
${query}"""
)

RELATION = Template(
    """判断给定问题能否用下面的表结构回答，并指出缺失内容。

问题：
${query}

可用表结构：
${schema}

输出 JSON（不要代码围栏）：
{"relation_ok": true/false, "reason": "缺失的表或字段，或用一句话说明为什么可以回答"}"""
)

FEASIBILITY = Template(
    """判断这个问题能否用给定表结构**做出来**，并为缺失的口径补默认值。

## 判定规则（严格按此执行）
只有下面两种情况可以判 feasible=false：
1. 问题必需的**表或字段在表结构中完全不存在**（例：问"退货率"，但没有任何退货/退款相关字段）；
2. 问题与可用数据无关，或要求在库里写入、修改、删除数据。

**时间范围、聚合粒度、指标口径、状态过滤、比较方式没写清楚，不算不可执行。**
这类问题应当由你按下面的默认规则补全后照常分析，而不是让用户回去补问题：
- 时间范围未给：以数据中的最新日期为终点往前推 12 个自然月（"近一年"按此理解），并在 assumptions 里写明实际区间口径。
- 销售额口径：优先用订单主表的金额字段；仅在需按商品/品类拆分且主表无该维度时才用「单价×数量」。
- 订单状态：默认剔除已取消、已退款，只统计已完成订单。
- 聚合粒度：默认按月。
- 增长指标：默认同比（对上年同期），并补充环比；两者口径都要写明。
- 指标未指定：默认以销售额为主指标，订单量作为辅助。
- 若表结构注释、业务知识或语义模型里已经定义了口径，**以已有定义为准**，不要另造假设。

## 输出 JSON（不要代码围栏）
{"feasible": true/false,
 "assumptions": ["按上述规则补全的每一条口径，一句话一条；没有则空数组"],
 "reason": "feasible=false 时写明缺哪张表或哪个字段；feasible=true 时一句话说明为什么可以回答"}

## 问题
${query}

## 表结构
${schema}

## 业务知识
${evidence}"""
)

PLANNER = Template(
    """你是资深数据分析师，负责把业务问题拆成可执行的步骤。

## 可用工具
- SQL_GENERATE_NODE：生成并执行 SQL。tool_parameters.instruction 写清楚"要查什么、按什么分组、口径是什么"。
- PYTHON_GENERATE_NODE：基于上一步 SQL 结果做计算/建模/图表数据准备。tool_parameters.instruction 写清楚计算逻辑。
- REPORT_GENERATOR_NODE：汇总生成分析报告，必须是最后一步。tool_parameters.summary_and_recommendations 写报告大纲。

## 规则
1. 步骤号从 1 连续递增；最多 8 步；报告必须且只能是最后一步。
2. 能用 SQL 直接算出来的，不要拆 Python 步骤。
3. 占比、排名、同比、环比、累计值优先在 SQL 里用窗口函数（LAG / SUM OVER）一次算完，不要先取明细再交给 Python。
4. Python 步骤跑在沙箱容器里，是整条链路最容易失败的一环；能用 SQL 表达的计算就不要依赖它。
5. **只能使用下面给出的表和字段**，不得臆造。
6. 问题末尾若带「已确定的分析口径」，每一步的 instruction 必须落实其中的时间范围、指标字段与过滤条件。
7. 只输出 JSON，不要代码围栏、不要解释。

## 输出格式
{
  "thought_process": "先说明你检查了哪些表和字段，以及为什么这样拆步骤",
  "execution_plan": [
    {"step": 1, "tool_to_use": "SQL_GENERATE_NODE",
     "tool_parameters": {"instruction": "统计 2023-2025 年华东区各品类的销售额与成本"}},
    {"step": 2, "tool_to_use": "PYTHON_GENERATE_NODE",
     "tool_parameters": {"instruction": "按品类计算毛利率并排序，输出前 10 名"}},
    {"step": 3, "tool_to_use": "REPORT_GENERATOR_NODE",
     "tool_parameters": {"summary_and_recommendations": "结论、异常点、三条可执行建议"}}
  ]
}

## 用户问题
${question}

## 表结构
${schema}

## 语义模型（指标口径，优先遵守）
${semantic_model}

## 业务知识
${evidence}

${repair_hint}"""
)

PLANNER_REPAIR_HINT = Template(
    """## 上一版计划未通过校验，请只修正以下问题
${error}

上一版计划：
${previous_plan}"""
)

SQL_GENERATE = Template(
    """你是 ${dialect} 专家。根据需求生成**一条**可执行的查询 SQL。

## 硬性要求
1. 只输出 SQL 本身，不要代码围栏、不要解释、不要分号结尾。
2. 只能使用下面表结构中的表和字段，字段名必须完全一致。
3. 默认加合理的时间范围与 LIMIT（明细类不超过 500 行）。
4. 除 SELECT / WITH 外禁止任何写操作。
5. 要算同比/环比时，必须**先把基期一并查出来，再筛展示区间**。
   同比要覆盖上年同期（至少往前取 24 个月，或自连接对齐去年同月），环比要上一个月。
   不要把时间窗口先截成 12 个月再写 `LAG(x, 12)`——那样基期永远是 NULL。
6. 基期确实不存在时保留 NULL（用 NULLIF 防除零即可），**不要**用 `COALESCE(..., 0)`
   把"无基期"变成 0.00，0 会被读成"零增长"。
7. 金额类指标必须与口径声明的过滤条件一致。口径写"已完成订单金额"时，
   金额也要按状态过滤：`SUM(CASE WHEN status='completed' THEN total_amount ELSE 0 END)`。
   不要出现"数量按 completed 过滤、金额却对 total_amount 整体 SUM"这种口径错配。
8. 取"近 N 个自然月"时注意边界：`month >= DATE_FORMAT(DATE_SUB(基准, INTERVAL N MONTH))`
   会把首尾都算进去，得到 N+1 个月。应写成
   `month > DATE_FORMAT(DATE_SUB(基准, INTERVAL N MONTH))` 或
   `month >= DATE_FORMAT(DATE_SUB(基准, INTERVAL N-1 MONTH))`，保证恰好 N 个月。
9. 归因/比率类指标要保证可与主表对账：活动归因成交金额不应超过同期订单 GMV，
   转化率的分母（UV）与分子（订单）必须来自同一时间区间与同一渠道。

## 需求
${instruction}

## 表结构
${schema}

## 已生成的 SQL（供复用口径）
${previous_sql}
${error_hint}"""
)

SQL_ERROR_HINT = Template(
    """## 上一次执行失败，请修正
错误信息：
${error}
失败的 SQL：
${failed_sql}"""
)

SEMANTIC_CHECK = Template(
    """判断这条 SQL 是否真正回答了需求。

需求：
${instruction}

SQL：
${sql}

输出 JSON（不要代码围栏）：
{"consistent": true/false, "reason": "不一致时说明差在哪（口径、维度、时间范围、聚合层级）"}"""
)

PYTHON_GENERATE = Template(
    """你是数据分析工程师。写一段 Python 代码完成下面的计算。

## 运行环境
- Python 3.11，可用 pandas / numpy。
- 数据从 **stdin** 读入：`{"columns": [...], "rows": [[...], ...]}`。
- 结果必须 `print(json.dumps({...}, ensure_ascii=False))` 输出到 stdout，且**只能输出这一行**。
- 若需要第三方库，用 PEP 723 注释块声明在文件最上方（`# /// script`）。
- 禁止网络请求、禁止读写本地文件。

## 任务
${instruction}

## 输入数据样例
${sample}
${error_hint}"""
)

PYTHON_ERROR_HINT = Template(
    """## 上一次执行失败，请修正
错误：
${error}
上一次的代码：
${code}"""
)

PYTHON_ANALYZE = Template(
    """把下面的代码运行结果转写成给业务同事看的中文结论。

要求：
1. 只描述数据事实，不要编造未计算出的数字。
2. 3-6 条要点，每条一句话。
3. 如果结果为空或异常，直接说明，不要臆测。

任务：
${instruction}

运行输出：
${output}"""
)

REPORT = Template(
    """你是数据分析师，基于已完成的执行结果写一份 Markdown 分析报告。

## 结构
1. `## 结论`：3 条以内，直接回答用户问题，带关键数字。
2. `## 分析过程`：按步骤说明查了什么、怎么算的（引用 SQL 的关键条件，不要贴全量 SQL）。
3. `## 数据明细`：表格，最多 20 行。
4. `## 建议`：2-3 条可执行建议，区分"数据支持"与"需业务验证"。

## 要求
- 只用下面执行结果中出现的数字，禁止推测。
- 数字带单位与时间范围。
- 引用同比/环比时必须同时写出基期数值（例：同比 -21.33%，上年同月 46,689.48 元）。
  基期明显偏高或偏低时要点明这是基数效应，不要把增速直接当成趋势。
- 若同比/环比列整列为空或全为 0，说明"该指标因基期缺失不可用"，不要归因为业务异常，也不要自行推算补全。
- 描述数据区间时只能用结果里实际出现的最小/最大月份，"近 N 个月"必须真的是 N 个月；
  不要凭印象写"数据最新日期"，也不要写与结果不符的行数。
- 比率类指标必须做量级自检后再下结论：
  ROI/ROAS 是"每 1 元花费带来的成交额"，ROAS 大于 2 属正常区间，**不能**称为"低效"或建议暂停；
  要判断投放是否亏，先说清毛利率对应的盈亏平衡 ROAS（例如毛利率 38% 时约为 1/0.38≈2.6），
  再对比活动 ROAS 是高于还是低于它。
  活动归因成交金额合计若超过同期订单 GMV，说明归因口径不可信，要指出来，不要照抄结论。
- 转化率等比率若低到不合常理（如万分之一量级），要提示可能是流量口径或埋点问题，而不是直接当成业务结论。
- 若问题带「已确定的分析口径」，报告首行必须是 `> 分析口径：…`（把假设压成一句），便于用户纠正。
- 不要输出代码围栏包裹整篇报告。

## 用户问题
${question}

## 计划
${plan}

## 执行结果
${results}

## 分析结论
${analysis}"""
)


_TEMPLATES: dict[str, Template] = {
    "intent": INTENT,
    "rewrite": QUERY_ENHANCE,
    "relation": RELATION,
    "feasibility": FEASIBILITY,
    "planner": PLANNER,
    "sql-generator": SQL_GENERATE,
    "sql_error": SQL_ERROR_HINT,
    "semantic-check": SEMANTIC_CHECK,
    "python-generator": PYTHON_GENERATE,
    "python_error": PYTHON_ERROR_HINT,
    "python-analyze": PYTHON_ANALYZE,
    "report-generator": REPORT,
}


def local(name: str, **variables: object) -> str:
    """渲染本地模板；缺变量时保留占位符而不是抛异常（宁可让模型看到 ${x} 也不要 500）。"""
    template = _TEMPLATES.get(name)
    if template is None:
        raise KeyError(f"unknown prompt template: {name}")
    return template.safe_substitute({k: "" if v is None else v for k, v in variables.items()})


def has_template(name: str) -> bool:
    return name in _TEMPLATES


ASSUMPTION_HEADER = "## 已确定的分析口径（系统按默认规则补全，必须遵守）"


def render_question(question: str, assumptions: str = "") -> str:
    """把口径假设拼进问题正文。

    为什么拼进 `question` 而不是新增一个模板变量：planner / report 的 prompt 允许被运营在
    网关侧 `user_prompt_config` 覆盖，覆盖后的模板里不会有新变量；只有写进 `${question}`
    才能保证假设一定送达模型（否则用户看到的分析口径与实际执行口径静默不一致）。
    """
    body = assumptions.strip()
    if not body:
        return question
    return f"{question}\n\n{ASSUMPTION_HEADER}\n{body}"

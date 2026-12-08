-- ============================================================================
-- seed_user_prompt_config.sql
--
-- 目的：把代码侧 4 个「可被运营覆盖」的节点 prompt 快照写入 user_prompt_config，
--       让配置台里有内容可查（否则演示时表是空的，看不出这套配置能力存在）。
--
-- ⚠️ 全部 enabled = 0（禁用）。原因见下，不要改成 1：
--
--   app/graph/deps.py:93 的实现是 `if remote: return remote`——DB 有启用配置时
--   **整体替换**模板，而不是追加；且 data-agent-management 的 renderPrompt()
--   只读了 type 和 agentId，**不渲染 variables**。
--   一旦把带 ${question}/${schema}/${instruction} 的模板启用，
--   这些占位符会以字面量原样发给模型，对应节点等于失能。
--
--   所以这些行的定位是：**配置台里的版本快照 / 对照基线**，
--   不是"线上生效中的 prompt"。运营要真正调，应该另建一条**不含 ${} 变量**的
--   完整 prompt 并验证后再启用。
--
-- 可重复执行：靠 name LIKE '[骨架快照]%' + prompt_type + agent_id 判重。
-- ============================================================================

SET NAMES utf8mb4;

-- ---------------------------------------------------------------------------
-- 一、全局配置（agent_id = NULL）
--     注意：Python 侧 render_prompt() 总会带上 agent_id，
--     而 mapper 的 SQL 在 agentId 非空时会追加 `AND agent_id = #{agentId}`，
--     所以 agent_id IS NULL 的行**运行时查不到**，只作展示用。
-- ---------------------------------------------------------------------------

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), '[骨架快照] 全局 · planner', 'planner', NULL,
'你是资深数据分析师，负责把业务问题拆成可执行的步骤。

## 可用工具
- SQL_GENERATE_NODE：生成并执行 SQL。tool_parameters.instruction 写清楚"要查什么、按什么分组、口径是什么"。
- PYTHON_GENERATE_NODE：基于上一步 SQL 结果做计算/建模/图表数据准备。tool_parameters.instruction 写清楚计算逻辑。
- REPORT_GENERATOR_NODE：汇总生成分析报告，必须是最后一步。tool_parameters.summary_and_recommendations 写报告大纲。

## 规则
1. 步骤号从 1 连续递增；最多 8 步；报告必须且只能是最后一步。
2. 能用 SQL 直接算出来的，不要拆 Python 步骤。
3. 占比、排名、同比、环比、累计值优先在 SQL 里用窗口函数（LAG / SUM OVER）一次算完，不要先取明细再交给 Python。
4. Python 步骤跑在沙箱容器里，是整条链路最容易失败的一环；能用 SQL 表达的计算就不要依赖它。
5. 只能使用下面给出的表和字段，不得臆造。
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

${repair_hint}',
0, '代码侧骨架模板快照（prompts.py:93 PLANNER）。启用前必须先去掉所有 ${var} 占位——renderPrompt 不渲染变量。',
0, 1, 'seed'
FROM DUAL
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config
  WHERE prompt_type = 'planner' AND agent_id IS NULL AND name LIKE '[骨架快照]%'
);

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), '[骨架快照] 全局 · sql-generator', 'sql-generator', NULL,
'你是 ${dialect} 专家。根据需求生成**一条**可执行的查询 SQL。

## 硬性要求
1. 只输出 SQL 本身，不要代码围栏、不要解释、不要分号结尾。
2. 只能使用下面表结构中的表和字段，字段名必须完全一致。
3. 默认加合理的时间范围与 LIMIT（明细类不超过 500 行）。
4. 除 SELECT / WITH 外禁止任何写操作。
5. 要算同比/环比时，必须先把基期一并查出来，再筛展示区间。
   同比要覆盖上年同期（至少往前取 24 个月，或自连接对齐去年同月），环比要上一个月。
   不要把时间窗口先截成 12 个月再写 LAG(x, 12)——那样基期永远是 NULL。
6. 基期确实不存在时保留 NULL（用 NULLIF 防除零即可），不要用 COALESCE(..., 0)
   把"无基期"变成 0.00，0 会被读成"零增长"。
7. 金额类指标必须与口径声明的过滤条件一致。口径写"已完成订单金额"时，
   金额也要按状态过滤：SUM(CASE WHEN status=''completed'' THEN total_amount ELSE 0 END)。
   不要出现"数量按 completed 过滤、金额却对 total_amount 整体 SUM"这种口径错配。
8. 取"近 N 个自然月"时注意边界：month >= DATE_FORMAT(DATE_SUB(基准, INTERVAL N MONTH))
   会把首尾都算进去，得到 N+1 个月。应写成
   month > DATE_FORMAT(DATE_SUB(基准, INTERVAL N MONTH)) 或
   month >= DATE_FORMAT(DATE_SUB(基准, INTERVAL N-1 MONTH))，保证恰好 N 个月。
9. 归因/比率类指标要保证可与主表对账：活动归因成交金额不应超过同期订单 GMV，
   转化率的分母（UV）与分子（订单）必须来自同一时间区间与同一渠道。

## 需求
${instruction}

## 表结构
${schema}

## 已生成的 SQL（供复用口径）
${previous_sql}
${error_hint}',
0, '代码侧骨架模板快照（prompts.py:146 SQL_GENERATE）。启用前必须内联 ${instruction}/${schema}。',
0, 2, 'seed'
FROM DUAL
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config
  WHERE prompt_type = 'sql-generator' AND agent_id IS NULL AND name LIKE '[骨架快照]%'
);

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), '[骨架快照] 全局 · python-generator', 'python-generator', NULL,
'你是数据分析工程师。写一段 Python 代码完成下面的计算。

## 运行环境
- Python 3.11，可用 pandas / numpy。
- 数据从 **stdin** 读入：{"columns": [...], "rows": [[...], ...]}。
- 结果必须 print(json.dumps({...}, ensure_ascii=False)) 输出到 stdout，且**只能输出这一行**。
- 若需要第三方库，用 PEP 723 注释块声明在文件最上方（# /// script）。
- 禁止网络请求、禁止读写本地文件。

## 任务
${instruction}

## 输入数据样例
${sample}
${error_hint}',
0, '代码侧骨架模板快照（prompts.py:201 PYTHON_GENERATE）。启用前必须内联 ${instruction}/${sample}。',
0, 3, 'seed'
FROM DUAL
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config
  WHERE prompt_type = 'python-generator' AND agent_id IS NULL AND name LIKE '[骨架快照]%'
);

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), '[骨架快照] 全局 · report-generator', 'report-generator', NULL,
'你是数据分析师，基于已完成的执行结果写一份 Markdown 分析报告。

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
  ROI/ROAS 是"每 1 元花费带来的成交额"，ROAS 大于 2 属正常区间，不能称为"低效"或建议暂停；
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
${analysis}',
0, '代码侧骨架模板快照（prompts.py:242 REPORT）。启用前必须内联 ${question}/${plan}/${results}。',
0, 4, 'seed'
FROM DUAL
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config
  WHERE prompt_type = 'report-generator' AND agent_id IS NULL AND name LIKE '[骨架快照]%'
);

-- ---------------------------------------------------------------------------
-- 二、按现有 agent 各插一份（这才是运行时真正能查到的形态）
--     如果 agent 表为空，这一段插入 0 行——先建一个智能体再执行。
-- ---------------------------------------------------------------------------

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), CONCAT('[骨架快照] ', a.name, ' · planner'), 'planner', a.id,
       g.system_prompt, 0,
       CONCAT('代码侧骨架模板快照；agent=', a.id, '。启用前必须去掉所有 ${var} 占位。'),
       0, 1, 'seed'
FROM agent a
JOIN user_prompt_config g
  ON g.prompt_type = 'planner' AND g.agent_id IS NULL AND g.name = '[骨架快照] 全局 · planner'
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config c
  WHERE c.prompt_type = 'planner' AND c.agent_id = a.id AND c.name LIKE '[骨架快照]%'
);

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), CONCAT('[骨架快照] ', a.name, ' · sql-generator'), 'sql-generator', a.id,
       g.system_prompt, 0,
       CONCAT('代码侧骨架模板快照；agent=', a.id, '。启用前必须内联 ${instruction}/${schema}。'),
       0, 2, 'seed'
FROM agent a
JOIN user_prompt_config g
  ON g.prompt_type = 'sql-generator' AND g.agent_id IS NULL AND g.name = '[骨架快照] 全局 · sql-generator'
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config c
  WHERE c.prompt_type = 'sql-generator' AND c.agent_id = a.id AND c.name LIKE '[骨架快照]%'
);

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), CONCAT('[骨架快照] ', a.name, ' · python-generator'), 'python-generator', a.id,
       g.system_prompt, 0,
       CONCAT('代码侧骨架模板快照；agent=', a.id, '。启用前必须内联 ${instruction}/${sample}。'),
       0, 3, 'seed'
FROM agent a
JOIN user_prompt_config g
  ON g.prompt_type = 'python-generator' AND g.agent_id IS NULL AND g.name = '[骨架快照] 全局 · python-generator'
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config c
  WHERE c.prompt_type = 'python-generator' AND c.agent_id = a.id AND c.name LIKE '[骨架快照]%'
);

INSERT INTO user_prompt_config
(id, name, prompt_type, agent_id, system_prompt, enabled, description, priority, display_order, creator)
SELECT REPLACE(UUID(), '-', ''), CONCAT('[骨架快照] ', a.name, ' · report-generator'), 'report-generator', a.id,
       g.system_prompt, 0,
       CONCAT('代码侧骨架模板快照；agent=', a.id, '。启用前必须内联 ${question}/${plan}/${results}。'),
       0, 4, 'seed'
FROM agent a
JOIN user_prompt_config g
  ON g.prompt_type = 'report-generator' AND g.agent_id IS NULL AND g.name = '[骨架快照] 全局 · report-generator'
WHERE NOT EXISTS (
  SELECT 1 FROM user_prompt_config c
  WHERE c.prompt_type = 'report-generator' AND c.agent_id = a.id AND c.name LIKE '[骨架快照]%'
);

-- ---------------------------------------------------------------------------
-- 三、校验：应有 4 条全局 + 4×agent 数
-- ---------------------------------------------------------------------------

SELECT prompt_type,
       COUNT(*)                                   AS total,
       SUM(enabled = 1)                           AS enabled_cnt,
       SUM(agent_id IS NULL)                      AS global_cnt,
       MAX(CHAR_LENGTH(system_prompt))            AS max_prompt_len
FROM user_prompt_config
GROUP BY prompt_type
ORDER BY prompt_type;

SELECT id, name, prompt_type, agent_id, enabled, CHAR_LENGTH(system_prompt) AS len
FROM user_prompt_config
ORDER BY prompt_type, agent_id IS NOT NULL, name;

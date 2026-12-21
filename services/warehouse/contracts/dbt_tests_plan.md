# dbt tests 清单与口径断言（DES-01 · v1）

WH-01 照此落成 dbt tests；口径函数以 `services/warehouse/hermes_warehouse/criteria.py` 为准
（每条断言同时存在于 `tests/test_criteria.py`，dbt 侧用 SQL 表达式复算同一输入，交叉断言 = 两边结果一致）。

## A. 结构类 schema tests（models/schema.yml）

| # | 对象 | test | 列 |
|---|---|---|---|
| S1 | stg_announcements | unique + not_null | `url` |
| S2 | stg_announcements | not_null | `source`, `title`, `first_seen`, `last_seen` |
| S3 | stg_announcements | accepted_values | `source` ∈ (qgsydw, beisen, guopin, xscb, offline) |
| S4 | stg_positions | unique + not_null | `dedupe_key` |
| S5 | stg_positions | not_null | `announcement_url`, `unit`, `name`, `source` |
| S6 | stg_positions | relationships | `announcement_url` → `stg_announcements.url` |
| S7 | mart_jobs_active | unique + not_null | `row_id` |
| S8 | mart_jobs_active | not_null | `source_url`（为空会触发 Copilot NO_CITATION 拒答，必须挡住） |
| S9 | mart_jobs_active | not_null | `source`, `region`, `unit`, `name`, `degree_ok`, `fresh_ok`, `major_unlimited`, `major_cs`, `match`, `data_as_of` |
| S10 | mart_jobs_daily | unique 组合 | `(stat_date, region, source)` |
| S11 | mart_data_quality | accepted_values | `source` 同上 |

## B. 口径断言（≥15 条，对应 criteria.py）

| # | 断言（输入 → 期望） | criteria 函数 | dbt 落地写法（stg/singular test） |
|---|---|---|---|
| C1 | `专业不限` → `major_unlimited=1, major_cs=0` | `parse_major` | `CASE WHEN major_raw LIKE '%专业不限%' AND major_raw NOT LIKE '%计算机类不限%' THEN major_unlimited=1` |
| C2 | `计算机类不限` → `major_unlimited=0, major_cs=1` | `parse_major` | `major_raw LIKE '%计算机类不限%' THEN major_unlimited=0 AND major_cs=1` |
| C3 | `类内不限` → `major_unlimited=0, major_cs=1` | `parse_major` | `major_raw LIKE '%类内不限%' THEN major_unlimited=0 AND major_cs=1` |
| C4 | `计算机类（含计算机科学与技术…）` → `major_cs=1, major_unlimited=0` | `parse_major` | `major_raw LIKE '%计算机%' AND NOT LIKE '%专业不限%' THEN major_cs=1` |
| C5 | `会计学、财务管理` → `major_unlimited=0, major_cs=0` | `parse_major` | 非 CS 枚举且非不限 → `match=0` |
| C6 | 空/NULL 专业 → `0/0` 不报错 | `parse_major` | `coalesce(major_raw,'')='' THEN major_unlimited=0 AND major_cs=0` |
| C7 | `本科及以上` / `大学本科及以上学历` → `degree_ok=1` | `parse_degree` | `education_raw LIKE '%本科%及以上%' OR LIKE '%本科以上%' THEN degree_ok=1` |
| C8 | `大专及以上` / `专科及以上` → `degree_ok=1` | `parse_degree` | 同上模式 |
| C9 | `硕士研究生及以上` → `degree_ok=0` | `parse_degree` | `LIKE '%硕士%及以上%' AND NOT LIKE '%本科%' THEN degree_ok=0` |
| C10 | `高层次人才引进（博士）`（无本科放宽）→ `degree_ok=0` | `parse_degree` | `(LIKE '%高层次%' OR LIKE '%人才引进%' OR LIKE '%博士%') AND NOT LIKE '%本科%' THEN degree_ok=0` |
| C11 | `学历不限` → `degree_ok=1` | `parse_degree` | `LIKE '%学历不限%' OR LIKE '%不限学历%' THEN degree_ok=1` |
| C12 | 含 `选聘/选调/遴选/调动/在职在编` → `fresh_ok=0` | `parse_fresh` | 任一关键词命中 → `fresh_ok=0` |
| C13 | `应届毕业生` / `2025-2027届` → `fresh_ok=1` | `parse_fresh` | `LIKE '%应届%' OR LIKE '%毕业生%' OR REGEXP '20\d{2}\s*[-—~～至]\s*20\d{2}\s*届' THEN fresh_ok=1` |
| C14 | `报名时间：2026年11月1日至2026年11月7日` → `deadline=2026-11-07` | `parse_deadline` | stg 层正则取区间靠后日期 |
| C15 | `报名截止时间：2026-11-07` → `deadline=2026-11-07` | `parse_deadline` | stg 层正则取截止日期 |
| C16 | `详见公告` / 非法日期 → `deadline IS NULL` 且 `needs_manual_review=1` | `parse_deadline` | `deadline IS NULL → needs_manual_review=true` |
| C17 | deadline NULL → `active=1`（默认在报，带 unknown 标记） | `is_active` | `deadline IS NULL THEN active=1` |
| C18 | deadline ≥ current_date → active=1；< → active=0 | `is_active` | `deadline >= current_date` |
| C19 | `（茶陵县财政局,综合管理岗,湖南）` 与带全角括号/空格版本 → 同一 `dedupe_key` | `make_dedupe_key` | `row_id` 唯一性测试 + 归一化样例 fixture |
| C20 | `match = major_unlimited OR major_cs` | 派生 | mart 层断言 `match = (major_unlimited OR major_cs)` 无例外 |

## C. 幂等与重跑（WH-01 验收）

| # | 断言 | 做法 |
|---|---|---|
| I1 | 同一份 fixture 跑两次 `dbt build`：stg/mart 行数不变 | 两次 `count(*)` 对比 |
| I2 | 关键表内容 hash 不变（排除 `last_seen`/`data_as_of` 等时间列） | 按主键排序后拼接字段算 md5 对比 |
| I3 | `announcements.first_seen`/`positions.first_seen` 重跑不变、`last_seen` 更新 | upsert 语义测试（ING-01 store 的测试或 dbt 来源表快照） |

## D. 交叉断言（dbt 结果 == criteria.py 结果）

- 用同一组样例（C1–C18 的输入文本）生成 fixture 表 `criteria_cases`，dbt singular test 输出 `(case_id, dbt_{major_unlimited,major_cs,degree_ok,fresh_ok,deadline,active})`，pytest 调 `criteria.py` 算同一组并逐列比对；不一致列出 `case_id + 列名 + 两侧值`，测试失败。
- 变更规则：只要改 `criteria.py` 或 `dbt_tests_plan.md` 任一，必须同一提交改另一边 + `tests/test_criteria.py`（ADR-0005 §4）。

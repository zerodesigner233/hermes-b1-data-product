# services/warehouse —— B1 数据建模层（dbt + DuckDB + 口径规则）

**状态：WH-01 dbt 模型 + WH-02 口径回归已完成**
- `hermes_warehouse/criteria.py`：`parse_major / parse_degree / parse_fresh / parse_deadline / is_active / make_dedupe_key` 唯一口径实现，被 ingest / copilot / portal 共用。关键点：`计算机类不限` 不算“专业不限”；`选聘/选调/遴选/调动` 不算应届。
- `tests/test_criteria.py`：45 条单测（WH-02 增补 22 条边界/回归用例，≥30 条新断言）。
- `docs/data_dictionary.md`：字段含义、口径表、空值语义（WH-02）。

## 截图

- `docs/evidence/e2e/`：Playwright 浏览器 E2E 截图证据（D2 为 audio_analyzer）
- 对应 case study：`docs/case-studies/b1.md`

## 已知限制

- 仅 fixture 数据；生产 DuckDB 路径走 `HERMES_WAREHOUSE_PATH`。
- `as_of_date` 默认 `2026-12-20`，生产需 `--vars '{"as_of_date":"YYYY-MM-DD"}'` 覆盖。
- ING-02 只读 API 未做；portal 看板接 DuckDB 生产连接待 PT-04/PT-05。
- DuckDB 2.x：lambda 必须用 `lambda x: ...`（旧 `x -> ...` 已废弃）；`asof` 是保留字不可做 CTE 名。

## dbt 项目（WH-01）

```
services/warehouse/
  dbt_project.yml  profiles.yml       # DuckDB 路径走 HERMES_WAREHOUSE_PATH
  seeds/                              # 测试固件（fixture）：raw_announcements / raw_positions / expected_criteria / dead_letters_snapshot
  seeds/build_seeds.py                # 用 criteria.py 生成 expected_criteria（交叉断言基准）+ dedupe_key
  models/staging/stg_announcements.sql  stg_positions.sql     # 清洗 + 口径 SQL 表达式 + dedupe
  models/marts/mart_jobs_active.sql  mart_jobs_daily.sql  mart_data_quality.sql
  models/schema.yml                   # unique / not_null / accepted_values / relationships
  tests/                              # singular 口径断言（0 行 = 通过）
    assert_major_unlimited_vs_class_unlimited.sql   # 计算机类不限 ≠ 专业不限
    assert_selection_excluded_from_fresh.sql        # 选聘/选调/遴选/调动/在职在编 → fresh_ok=false
    assert_criteria_matches_expected.sql            # dbt SQL == criteria.py（15 个岗位逐列比对）
    assert_no_unexpected_positions.sql  assert_daily_unique_grain.sql  assert_active_only.sql
  scripts/snapshot.py                 # 幂等验证：两次 build 的 (行数, hash) 对比
```

**口径可复现**：`as_of_date` 是 dbt var（默认 `2026-12-20`），`is_active / days_to_deadline` 都按它算；生产用 `--vars '{"as_of_date":"YYYY-MM-DD"}'` 覆盖。

### 运行

```bash
cd services/warehouse
# 改 seeds 后先生成期望表：  D:/python/python.exe seeds/build_seeds.py
D:/python/Scripts/dbt.exe build --profiles-dir .      # 58 PASS / 0 ERROR
# 幂等验证（同数据重跑两次行数与关键字段 hash 不变）：
D:/python/python.exe scripts/snapshot.py > s1.json && D:/python/Scripts/dbt.exe build --profiles-dir . && D:/python/python.exe scripts/snapshot.py > s2.json && diff s1.json s2.json
```

结果（fixture）：`stg_announcements=5, stg_positions=15（去重合并 1 条 P13→P01）, mart_jobs_active=12,
mart_jobs_daily=21（7 天×地区×来源）, mart_data_quality=3`；dbt build 58 checks PASS；两次构建 snapshot 完全一致。

### 口径 SQL 与 criteria.py 对齐方式（易错点）

| 规则 | SQL 位置 | 交叉断言 |
|---|---|---|
| 计算机类不限 → major_unlimited=false, major_cs=true | `stg_positions.sql` 的 `class_ul` / `plain_ul` / `cs_kw` | `assert_major_unlimited_vs_class_unlimited.sql` + `assert_criteria_matches_expected.sql` |
| 选聘/选调/遴选/调动/在职在编 → fresh_ok=false | `stg_positions.sql` fresh CASE 第一分支 | `assert_selection_excluded_from_fresh.sql` |
| 报名时间区间取后一个日期；无日期→NULL+人工复核 | `stg_announcements.sql` `dlist` 正则 + CASE | `assert_criteria_matches_expected.sql` 的 deadline 列 |
| deadline NULL 默认在报 | `stg_announcements.is_active` | `assert_active_only.sql` |
| dedupe_key 唯一/跨来源去重 | `stg_positions` row_number 取 first_seen 最早 | `unique` 测试 + `assert_no_unexpected_positions.sql` |

注意 DuckDB 2.x：lambda 用 `lambda x: ...`（旧 `x -> ...` 已废弃）；`asof` 是保留字不要做 CTE 名。

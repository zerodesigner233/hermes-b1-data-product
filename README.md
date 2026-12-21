# recruitment-data-platform

[![ci](https://github.com/zerodesigner233/recruitment-data-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/zerodesigner233/recruitment-data-platform/actions/workflows/ci.yml)

**B1 · 招聘情报数据产品 v2（采集 + 唯一口径 + dbt 分层 + 只读 API）**

采集（qgsydw 适配器、xls 伪装 HTML/两行表头解析、幂等 upsert、死信重放）→ 唯一口径（`hermes_warehouse/criteria.py`：专业不限≠计算机类不限、选聘/选调不算应届）→ dbt stg/mart → 只读 API（/jobs /stats /reports/latest /ops/replay /ops/reindex）。

---

- 来源：由 `hermes` 单仓库按项目拆分导出（commit `924da74`，2026-12-21）；共享内核 `platform/hermes_platform`、`requirements/`（SDLC W8 需求）、`design/`（SDLC W9 设计）、`docs/adr/` 已随仓库打包。
- 许可：MIT（根 `LICENSE`）。

## 快速开始

```bash
# 本仓库单测（scripts/run_tests.py，缺省目录自动跳过；Windows 用 D:/python/python.exe，Linux/mac 用 python3）
python scripts/run_tests.py

# dbt 构建 + schema/口径断言（需 dbt-duckdb）
cd services/warehouse && dbt build --profiles-dir .

# 本地起只读 API
cd services/ingest && PYTHONPATH=../../platform:../warehouse:. python -m uvicorn hermes_ingest.api.main:app --port 8002
```

## 本仓库要点

口径唯一实现 `services/warehouse/hermes_warehouse/criteria.py`（被 ingest/copilot/portal/dbt 交叉引用），数据字典见 `docs/data_dictionary.md`。

## 目录

| 路径 | 说明 |
|---|---|
| `platform/hermes_platform/` | 共享内核（config / errors / rbac / audit / logging / metrics / retry / idempotency） |
| `services/` 或 `audio/` `contrib/` | 本项目代码（见上） |
| `requirements/` | SDLC W8 需求分析：价值评估/优先级/画像/合规矩阵/风险登记册/MVP 边界/需求规格 |
| `design/` | SDLC W9 系统设计：基础设施/各项目子系统/OpenAPI/ER+迁移/可观测性 |
| `docs/adr/` | 架构决策 0001–0009 |
| `docs/00-整合总览.md` `docs/01-功能综合对照表.md` `docs/06-全生命周期覆盖与缺口.md` | 架构、原项目落点映射、生命周期核对 |
| `docs/qa/` `docs/case-studies/` | 质量报告、案例 |

## 与其他项目仓库的关系

hermes 为单仓库（1 共享内核 + 6 服务 + 1 Rust workspace）。为单独展示/部署拆成 8 个仓库：`recruitment-data-copilot`、`recruitment-announcement-qa`、`recruitment-data-platform`、`audio-plugin-knowledge-base`、`digital-goods-storefront`、`recruitment-insights-dashboard`、`deepgliss-audio-toolkit`、`audio-feature-analyzer`。A1/A2 共用 `services/copilot`，C1/C2 共用 `services/portal`，因此对应仓库含同一服务的完整副本；`platform/hermes_platform` 在各仓库是同一份副本，改动以主仓库为准再重新导出（`scripts/split_repos.py`）。

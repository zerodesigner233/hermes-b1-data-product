#!/usr/bin/env python3
"""WH-01 幂等验证：对 DuckDB 里的 stg/mart 表算 (行数, 内容 hash)，两次构建对比。

用法：
  python scripts/snapshot.py > /tmp/s1.json     # 构建前
  dbt build --profiles-dir .
  python scripts/snapshot.py > /tmp/s2.json     # 构建后
  python scripts/compare_snapshots.py s1.json s2.json
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parents[1] / "platform"))  # noqa: F401  (保持与其它脚本一致的路径习惯)

TABLES = ["stg_announcements", "stg_positions", "mart_jobs_active", "mart_jobs_daily", "mart_data_quality"]


def snapshot() -> dict:
    import duckdb

    db_path = os.environ.get("HERMES_WAREHOUSE_PATH", str(ROOT / "warehouse.duckdb"))
    con = duckdb.connect(db_path, read_only=True)
    out = {}
    for t in TABLES:
        rows = con.execute(f"select * from {t} order by all").fetchall()
        cols = [d[0] for d in con.description]
        payload = json.dumps({"cols": cols, "rows": [[str(v) for v in r] for r in rows]}, ensure_ascii=False, sort_keys=True)
        out[t] = {"rows": len(rows), "hash": hashlib.md5(payload.encode("utf-8")).hexdigest()[:16]}
    con.close()
    return out


if __name__ == "__main__":
    print(json.dumps(snapshot(), ensure_ascii=False, indent=2))

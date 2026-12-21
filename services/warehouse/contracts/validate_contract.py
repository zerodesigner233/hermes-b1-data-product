#!/usr/bin/env python3
"""DES-01 契约校验：3 个 schema JSON 可解析 + dbt_tests_plan ≥15 条口径断言 + ADR 覆盖 brief 提到的字段名。

用法：D:/python/python.exe services/warehouse/contracts/validate_contract.py
"""
from __future__ import annotations

import json
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADR = (ROOT / "docs" / "adr" / "0005-data-model.md").read_text(encoding="utf-8")
PLAN = (HERE / "dbt_tests_plan.md").read_text(encoding="utf-8")

# briefs（ING-01 / WH-01 / CP-01）里提到的字段/模型名，必须能在 ADR-0005 里查到
BRIEF_TERMS = [
    "first_seen", "last_seen", "dedupe_key", "degree_ok", "fresh_ok", "major_unlimited", "major_cs", "match",
    "stg_announcements", "stg_positions", "mart_jobs_active", "mart_jobs_daily", "mart_data_quality",
    "row_id", "source_url", "data_as_of", "dead_letters", "audit_log",
]


def main() -> int:
    errs: list[str] = []
    for f in ("announcements.schema.json", "positions.schema.json", "mart_jobs_active.schema.json"):
        try:
            doc = json.loads((HERE / f).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{f}: JSON 解析失败: {exc}")
            continue
        if doc.get("x-hermes-schema-version") != "v1":
            errs.append(f"{f}: x-hermes-schema-version != v1")
        if not doc.get("properties"):
            errs.append(f"{f}: properties 为空")

    plan_ids = re.findall(r"^\| (C\d+) \|", PLAN, flags=re.M)
    if len(plan_ids) < 15:
        errs.append(f"dbt_tests_plan 口径断言只有 {len(plan_ids)} 条（要求 ≥15）")
    if len(plan_ids) != len(set(plan_ids)):
        errs.append("dbt_tests_plan 断言 id 有重复")

    missing = [t for t in BRIEF_TERMS if t not in ADR]
    if missing:
        errs.append(f"ADR-0005 缺少 brief 提到的字段: {missing}")

    # criteria 函数名必须出现在 ADR 的口径映射里
    for fn in ("parse_major", "parse_degree", "parse_fresh", "parse_deadline", "is_active", "make_dedupe_key"):
        if fn not in ADR:
            errs.append(f"ADR-0005 未引用 criteria 函数 {fn}")

    print(f"schemas=3 plan_assertions={len(plan_ids)} brief_terms={len(BRIEF_TERMS)}")
    if errs:
        print("DATA MODEL CONTRACT VALIDATION FAILED:")
        for e in errs:
            print(" -", e)
        return 1
    print("DATA MODEL CONTRACT VALIDATION OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

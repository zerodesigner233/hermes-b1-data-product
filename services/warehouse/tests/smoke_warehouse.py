"""warehouse 冒烟测试（ST-01，unittest，不依赖 pytest）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_ROOT.parents[1]

for _p in (REPO_ROOT / "platform", SERVICE_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class TestWarehouseSmoke(unittest.TestCase):
    def test_import(self) -> None:
        import hermes_warehouse
        from hermes_warehouse import criteria

        self.assertIsNotNone(hermes_warehouse)
        self.assertTrue(hasattr(criteria, "parse_major"))

    def test_criteria_major_distinction(self) -> None:
        from hermes_warehouse.criteria import parse_major

        unlimited = parse_major("专业不限")
        self.assertTrue(unlimited.major_unlimited)
        self.assertFalse(unlimited.major_cs)

        cs_only = parse_major("计算机类不限")
        self.assertFalse(cs_only.major_unlimited)
        self.assertTrue(cs_only.major_cs)

    def test_dbt_project_exists(self) -> None:
        dbt_yml = SERVICE_ROOT / "dbt_project.yml"
        self.assertTrue(dbt_yml.is_file(), f"missing {dbt_yml}")
        self.assertIn("hermes_warehouse", dbt_yml.read_text(encoding="utf-8"))

    def test_negative_empty_inputs(self) -> None:
        from hermes_warehouse.criteria import parse_degree, parse_major

        empty_major = parse_major("")
        self.assertFalse(empty_major.major_unlimited)
        self.assertFalse(empty_major.major_cs)
        self.assertEqual(empty_major.reason, "empty")

        empty_degree = parse_degree("")
        self.assertFalse(empty_degree.degree_ok)


if __name__ == "__main__":
    unittest.main()

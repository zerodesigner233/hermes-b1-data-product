"""ingest 冒烟测试（ST-01，unittest，不依赖 pytest）。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_ROOT.parents[1]

for _p in (REPO_ROOT / "platform", REPO_ROOT / "services" / "warehouse", SERVICE_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class TestIngestSmoke(unittest.TestCase):
    def test_import(self) -> None:
        import hermes_ingest
        from hermes_ingest import store, xls_parser
        from hermes_ingest.adapters import qgsydw

        self.assertIsNotNone(hermes_ingest)
        self.assertTrue(hasattr(qgsydw, "QgsydwAdapter"))
        self.assertTrue(hasattr(store, "IngestStore"))
        self.assertTrue(hasattr(xls_parser, "sniff_format"))

    def test_store_idempotent_upsert(self) -> None:
        from hermes_ingest.adapters.base import AnnouncementRecord
        from hermes_ingest.store import IngestStore

        s = IngestStore(":memory:")
        rec = AnnouncementRecord(
            url="https://example.invalid/notice/1",
            source="qgsydw",
            source_id="1",
            region="smoke",
            title="冒烟测试公告",
            publish_date=date(2026, 12, 1),
            deadline=date(2026, 12, 31),
            headcount=1,
            positions=[],
        )
        first = s.upsert_announcement(rec, now="2026-12-20T00:00:00+00:00", as_of=date(2026, 12, 20))
        second = s.upsert_announcement(rec, now="2026-12-20T01:00:00+00:00", as_of=date(2026, 12, 20))
        self.assertTrue(first)
        self.assertFalse(second)

    def test_sniff_html_table(self) -> None:
        from hermes_ingest.xls_parser import sniff_format

        self.assertEqual(sniff_format("<table><tr><td>单位</td></tr></table>"), "html_table")

    def test_negative_binary_xlsx_rejected(self) -> None:
        from hermes_ingest.xls_parser import XlsParseError, sniff_format

        with self.assertRaises(XlsParseError):
            sniff_format(b"PK\x03\x04fake-xlsx-content")

    def test_negative_binary_ole2_rejected(self) -> None:
        from hermes_ingest.xls_parser import XlsParseError, sniff_format

        with self.assertRaises(XlsParseError):
            sniff_format(b"\xd0\xcf\x11\xe0fake-ole2-content")


if __name__ == "__main__":
    unittest.main()

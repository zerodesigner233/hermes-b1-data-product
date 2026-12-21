"""ING-01 采集层单测（离线，只用 fixtures，不打真实网络）。"""
from __future__ import annotations

import unittest
from datetime import date
from pathlib import Path

from hermes_ingest.adapters.base import ListItem
from hermes_ingest.adapters.qgsydw import QgsydwAdapter
from hermes_ingest.store import IngestStore, ingest_items
from hermes_ingest.xls_parser import XlsParseError, parse_position_table, sniff_format
from hermes_platform.errors import ParseError
from hermes_warehouse.criteria import make_dedupe_key

FIXTURES = Path(__file__).parent / "fixtures"
DETAIL_URL = "https://www.qgsydw.com/notice/2027-hn-001.html"
AS_OF = date(2026, 12, 20)


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class XlsParserTest(unittest.TestCase):
    def test_sniff_html_disguised_xls(self):
        raw = fixture_bytes("positions_disguised_html.xls")
        self.assertEqual(sniff_format(raw), "html_table")

    def test_disguised_html_rows(self):
        rows = parse_position_table(fixture_bytes("positions_disguised_html.xls"))
        self.assertEqual(len(rows), 3)
        r0 = rows[0]
        self.assertEqual(r0["unit"], "茶陵县发改局")
        self.assertEqual(r0["name"], "综合管理岗")
        self.assertEqual(r0["headcount"], 1)
        self.assertEqual(r0["education_raw"], "学历不限")
        self.assertEqual(r0["major_raw"], "专业不限")
        self.assertEqual(r0["target_raw"], "公开选调")
        self.assertEqual(rows[1]["major_raw"], "")  # 空专业单元格

    def test_two_row_header_merged(self):
        rows = parse_position_table(fixture_bytes("positions_two_row_header.xls"))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["unit"], "株洲市教育局")
        self.assertEqual(rows[0]["headcount"], 1)
        self.assertEqual(rows[0]["education_raw"], "本科及以上")
        self.assertEqual(rows[0]["major_raw"], "汉语言文学")
        self.assertEqual(rows[0]["target_raw"], "应届毕业生")

    def test_empty_values_are_none_or_empty(self):
        rows = parse_position_table(fixture_bytes("positions_two_row_header.xls"))
        r = rows[1]
        self.assertEqual(r["unit"], "株洲市农科所")
        self.assertIsNone(r["headcount"])
        self.assertEqual(r["target_raw"], "")
        self.assertEqual(r["major_raw"], "计算机类不限")

    def test_unsupported_binary_raises(self):
        for raw in (b"PK\x03\x04xxxx", b"\xd0\xcf\x11\xe0xxxx", b"just some text without table"):
            with self.assertRaises(XlsParseError):
                parse_position_table(raw)

    def test_delimited_text_supported(self):
        raw = "单位,岗位,人数,学历,专业,其他条件\n某局,综合岗,1,本科及以上,计算机,应届毕业生\n".encode()
        rows = parse_position_table(raw)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["unit"], "某局")
        self.assertEqual(rows[0]["headcount"], 1)


class QgsydwAdapterTest(unittest.TestCase):
    def setUp(self):
        self.adapter = QgsydwAdapter(http_get=lambda url: b"")

    def test_decode_gb18030(self):
        html = fixture_text("qgsydw_detail_hn001.html")
        raw = html.encode("gb18030")
        self.assertEqual(self.adapter.decode(raw), html)
        self.assertIn("株洲市事业单位", self.adapter.decode(raw))

    def test_parse_list(self):
        items = self.adapter.parse_list(fixture_text("qgsydw_list.html"))
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].url, DETAIL_URL)
        self.assertEqual(items[0].source_id, "2027-hn-001")
        self.assertEqual(items[0].title, "2027年株洲市事业单位公开招聘公告")
        self.assertEqual(items[0].publish_date, date(2026, 11, 20))
        self.assertEqual(items[1].url, "https://www.qgsydw.com/notice/2027-jx-003.html")

    def test_parse_list_empty_raises(self):
        with self.assertRaises(ParseError):
            self.adapter.parse_list("<html><body>no list</body></html>")

    def test_parse_detail_record(self):
        rec = self.adapter.parse_detail(fixture_text("qgsydw_detail_hn001.html"), DETAIL_URL)
        self.assertEqual(rec.title, "2027年株洲市事业单位公开招聘公告")
        self.assertEqual(rec.region, "湖南")
        self.assertEqual(rec.publish_date, date(2026, 11, 20))
        self.assertEqual(rec.deadline, date(2026, 12, 31))  # 报名时间区间取后一个
        self.assertFalse(rec.needs_manual_review)
        self.assertEqual(len(rec.positions), 5)
        self.assertEqual(rec.headcount, 5)  # 1+2+1+1（第 5 行人数空）
        p0 = rec.positions[0]
        self.assertEqual(p0.unit, "株洲市财政局")
        self.assertEqual(p0.dedupe_key, make_dedupe_key("株洲市财政局", "综合管理岗", "湖南"))
        self.assertEqual(len(p0.dedupe_key), 16)

    def test_parse_detail_missing_title_raises(self):
        with self.assertRaises(ParseError):
            self.adapter.parse_detail("<html><body>nothing</body></html>", "http://x")

    def test_parse_detail_no_positions_table_raises(self):
        with self.assertRaises(ParseError):
            self.adapter.parse_detail("<h1>标题</h1><div class='content'>正文</div>", "http://x")


class IngestStoreTest(unittest.TestCase):
    def setUp(self):
        self.adapter = QgsydwAdapter(http_get=lambda url: b"")
        self.store = IngestStore(":memory:")
        self.rec = self.adapter.parse_detail(fixture_text("qgsydw_detail_hn001.html"), DETAIL_URL)

    def test_ingest_applies_criteria(self):
        self.store.ingest([self.rec], now="2026-12-20T08:00:00+00:00", as_of=AS_OF)
        self.assertEqual(self.store.count("announcements"), 1)
        self.assertEqual(self.store.count("positions"), 5)
        p0 = self.store.position_row(self.rec.positions[0].dedupe_key)  # 专业不限
        self.assertEqual((p0["major_unlimited"], p0["major_cs"], p0["match"]), (1, 0, 1))
        self.assertEqual((p0["degree_ok"], p0["fresh_ok"]), (1, 1))
        p1 = self.store.position_row(self.rec.positions[1].dedupe_key)  # 计算机类不限
        self.assertEqual((p1["major_unlimited"], p1["major_cs"]), (0, 1))
        p3 = self.store.position_row(self.rec.positions[3].dedupe_key)  # 硕士研究生及以上
        self.assertEqual((p3["degree_ok"], p3["fresh_ok"]), (0, 0))
        p4 = self.store.position_row(self.rec.positions[4].dedupe_key)  # 高层次博士（无本科放宽）、人数空
        self.assertIsNone(p4["headcount"])
        self.assertEqual(p4["degree_ok"], 0)
        self.assertEqual(p4["major_cs"], 1)

    def test_ingest_twice_same_counts_and_hash(self):
        key0 = self.rec.positions[0].dedupe_key
        self.store.ingest([self.rec], now="2026-12-20T08:00:00+00:00", as_of=AS_OF)
        h1 = (self.store.content_hash("announcements"), self.store.content_hash("positions"))
        ann_first = self.store.first_seen_of("announcements", DETAIL_URL)
        pos_first = self.store.first_seen_of("positions", key0)

        stats = self.store.ingest([self.rec], now="2026-12-21T09:30:00+00:00", as_of=AS_OF)

        h2 = (self.store.content_hash("announcements"), self.store.content_hash("positions"))
        self.assertEqual(h1, h2)  # 关键字段 hash 不变
        self.assertEqual(self.store.count("announcements"), 1)
        self.assertEqual(self.store.count("positions"), 5)
        self.assertEqual(self.store.first_seen_of("announcements", DETAIL_URL), ann_first)  # first_seen 不变
        self.assertEqual(self.store.first_seen_of("positions", key0), pos_first)
        self.assertEqual(self.store.last_seen_of("announcements", DETAIL_URL), "2026-12-21T09:30:00+00:00")
        self.assertEqual(self.store.last_seen_of("positions", key0), "2026-12-21T09:30:00+00:00")
        self.assertEqual(stats["announcements_created"], 0)
        self.assertEqual(stats["announcements_updated"], 1)
        self.assertEqual(stats["positions_updated"], 5)

    def test_is_active_flips_after_deadline(self):
        self.store.ingest([self.rec], now="2026-12-20T08:00:00+00:00", as_of=AS_OF)
        self.assertEqual(self.store.announcement_row(DETAIL_URL)["is_active"], 1)
        self.store.ingest([self.rec], now="2027-01-05T08:00:00+00:00", as_of=date(2027, 1, 5))
        self.assertEqual(self.store.announcement_row(DETAIL_URL)["is_active"], 0)

    def test_parse_failure_goes_to_dead_letter_and_replay(self):
        bad_items = [ListItem(url="https://www.qgsydw.com/notice/bad.html", title="坏页")]
        adapter = QgsydwAdapter(http_get=lambda url: b"<html><body><h1>no table</h1></body></html>")
        stats = ingest_items(adapter, bad_items, self.store, now="2026-12-20T08:00:00+00:00", as_of=AS_OF)
        self.assertEqual(stats, {"ok": 0, "failed": 1})
        self.assertEqual(self.store.dlq.count_open(), 1)
        dl = self.store.dlq.list("open")[0]
        self.assertEqual(dl.task_type, "parse_announcement")
        self.assertEqual(dl.source, "qgsydw")

        replayed: list[tuple[str, str]] = []
        ok, bad = self.store.dlq.replay_all(lambda tt, pl: replayed.append((tt, pl["url"])))
        self.assertEqual((ok, bad), (1, 0))
        self.assertEqual(self.store.dlq.count_open(), 0)
        self.assertEqual(replayed[0], ("parse_announcement", "https://www.qgsydw.com/notice/bad.html"))

    def test_ingest_items_mixed_ok_and_fail(self):
        list_items = self.adapter.parse_list(fixture_text("qgsydw_list.html"))
        pages = {
            list_items[0].url: fixture_text("qgsydw_detail_hn001.html").encode("gb18030"),
            list_items[1].url: b"<html><body>garbage without table</body></html>",
        }
        adapter = QgsydwAdapter(http_get=lambda u: pages[u])
        stats = ingest_items(adapter, list_items, self.store, now="2026-12-20T08:00:00+00:00", as_of=AS_OF)
        self.assertEqual(stats, {"ok": 1, "failed": 1})
        self.assertEqual(self.store.count("announcements"), 1)
        self.assertEqual(self.store.count("positions"), 5)
        self.assertEqual(self.store.dlq.count_open(), 1)


if __name__ == "__main__":
    unittest.main()

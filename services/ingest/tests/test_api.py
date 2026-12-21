"""ING-02 API 单测：只读接口 /jobs /stats /reports/latest + RBAC + 审计 + 指标 + 死信重放/重建索引。"""
from __future__ import annotations

import re
import unittest

from fastapi.testclient import TestClient
from hermes_ingest.api.main import create_ingest_app
from hermes_ingest.store import IngestStore


class _Base(unittest.TestCase):
    def setUp(self):
        self.app = create_ingest_app(audit_db_path=":memory:")
        self.client = TestClient(self.app)
        self.audit = self.app.state.audit
        self.store = self.app.state.store
        self.dlq = self.app.state.dlq

    def headers(self, role: str | None) -> dict[str, str]:
        return {} if role is None else {"x-hermes-role": role}

    def get(self, path: str, role: str | None = "viewer", **kwargs):
        return self.client.get(path, headers=self.headers(role), **kwargs)

    def post(self, path: str, role: str | None = "viewer", **kwargs):
        return self.client.post(path, headers=self.headers(role), **kwargs)

    def metric_text(self) -> str:
        r = self.get("/metrics", role="admin")
        self.assertEqual(r.status_code, 200)
        return r.text


class ReadOnlyEndpointsTest(_Base):
    def test_healthz_public(self):
        for role in (None, "viewer", "user", "admin"):
            r = self.get("/healthz", role=role)
            self.assertEqual(r.status_code, 200)
            j = r.json()
            self.assertEqual(j["status"], "ok")
            self.assertEqual(j["service"], "ingest")

    def test_jobs_viewer_ok_with_data_as_of_and_criteria(self):
        r = self.get("/jobs", role="viewer")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertGreaterEqual(j["total"], 1)
        self.assertEqual(j["count"], len(j["items"]))
        self.assertEqual(j["limit"], 100)
        self.assertEqual(j["offset"], 0)
        self.assertTrue(j["data_as_of"])
        self.assertTrue(j["criteria"])
        self.assertTrue(j["criteria_notes"])
        self.assertIn("major_unlimited", j["definitions"])
        self.assertIn("match", j["definitions"])
        for item in j["items"]:
            for key in ("row_id", "source", "source_url", "unit", "name", "data_as_of"):
                self.assertIn(key, item)
            for key in ("degree_ok", "fresh_ok", "major_unlimited", "major_cs", "match"):
                self.assertIsInstance(item[key], bool)
            self.assertEqual(item["data_as_of"], j["data_as_of"])

    def test_jobs_filters(self):
        j = self.get("/jobs", role="viewer", params={"region": "江西"}).json()
        self.assertEqual(j["total"], 1)
        self.assertEqual(j["items"][0]["unit"], "江西省科学院")

        j = self.get("/jobs", role="viewer", params={"source": "qgsydw"}).json()
        self.assertEqual(j["total"], 4)

        j = self.get("/jobs", role="viewer", params={"match": "1"}).json()
        self.assertEqual(j["total"], 4)
        self.assertTrue(all(item["match"] for item in j["items"]))

        j = self.get("/jobs", role="viewer", params={"major_unlimited": "1"}).json()
        self.assertEqual(j["total"], 1)
        item = j["items"][0]
        self.assertEqual(item["name"], "综合管理岗")
        self.assertTrue(item["major_unlimited"])
        self.assertFalse(item["major_cs"])

        j = self.get("/jobs", role="viewer", params={"major_cs": "1"}).json()
        self.assertEqual(j["total"], 3)
        self.assertTrue(all(item["major_cs"] and not item["major_unlimited"] for item in j["items"]))

        j = self.get("/jobs", role="viewer", params={"fresh_ok": "1"}).json()
        self.assertEqual(j["total"], 2)
        self.assertTrue(all(item["fresh_ok"] for item in j["items"]))
        names = {item["name"] for item in j["items"]}
        self.assertNotIn("项目管理岗", names)  # 选调不算应届

        j = self.get("/jobs", role="viewer", params={"degree_ok": "1"}).json()
        self.assertEqual(j["total"], 3)
        self.assertTrue(all(item["degree_ok"] for item in j["items"]))

        j = self.get("/jobs", role="viewer", params={"keyword": "财政"}).json()
        self.assertEqual(j["total"], 1)
        self.assertEqual(j["items"][0]["unit"], "株洲市财政局")

        j = self.get("/jobs", role="viewer", params={"q": "大数据"}).json()
        self.assertEqual(j["total"], 1)
        self.assertEqual(j["items"][0]["name"], "信息技术岗")

        j = self.get("/jobs", role="viewer", params={"active": "false"}).json()
        self.assertEqual(j["total"], 0)

        j = self.get("/jobs", role="viewer", params={"active": "all"}).json()
        self.assertEqual(j["total"], 4)

    def test_jobs_limit_offset(self):
        full = self.get("/jobs", role="viewer").json()
        p1 = self.get("/jobs", role="viewer", params={"limit": 1, "offset": 0}).json()
        p2 = self.get("/jobs", role="viewer", params={"limit": 1, "offset": 1}).json()
        self.assertEqual(p1["count"], 1)
        self.assertEqual(p1["total"], full["total"])
        self.assertEqual(p2["count"], 1)
        self.assertNotEqual(p1["items"][0]["row_id"], p2["items"][0]["row_id"])

    def test_invalid_params_422(self):
        for params in (
            {"limit": 0},
            {"limit": 501},
            {"offset": -1},
            {"match": "maybe"},
            {"fresh_ok": "2"},
            {"include_expired": "perhaps"},
        ):
            r = self.get("/jobs", role="viewer", params=params)
            self.assertEqual(r.status_code, 422, params)
            self.assertEqual(r.json()["code"], "INVALID_PARAM", params)

    def test_sql_injection_payload_is_bound_not_executed(self):
        before = self.store.count("positions")
        r = self.get("/jobs", role="viewer", params={"region": "' OR 1=1 --"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["total"], 0)
        r2 = self.get("/jobs", role="viewer", params={"keyword": "'; DROP TABLE positions; --"})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["total"], 0)
        self.assertEqual(self.store.count("positions"), before)

    def test_stats_and_reports_latest(self):
        r = self.get("/stats", role="viewer")
        self.assertEqual(r.status_code, 200)
        s = r.json()
        self.assertEqual(s["announcements"], 2)
        self.assertEqual(s["positions"], 4)
        self.assertEqual(s["active_positions"], 4)
        self.assertEqual(s["match_positions"], 4)
        self.assertEqual(s["major_unlimited_positions"], 1)
        self.assertEqual(s["major_cs_positions"], 3)
        self.assertEqual(s["degree_ok_positions"], 3)
        self.assertEqual(s["fresh_ok_positions"], 2)
        self.assertEqual(s["dead_letters_open"], 0)
        self.assertTrue(s["data_as_of"])
        self.assertTrue(s["criteria"])
        self.assertIn("qgsydw", s["by_source"])
        self.assertIn("湖南", s["by_region"])

        r = self.get("/reports/latest", role="viewer")
        self.assertEqual(r.status_code, 200)
        rep = r.json()
        self.assertEqual(rep["report_id"], "latest")
        self.assertTrue(rep["data_as_of"])
        self.assertTrue(rep["criteria"])
        self.assertIn("definitions", rep)
        self.assertEqual(rep["totals"]["positions"], 4)
        self.assertEqual(rep["dead_letters"]["open"], 0)
        self.assertIn("quality", rep)

    def test_empty_store_ok(self):
        empty_store = IngestStore(":memory:")
        app = create_ingest_app(store=empty_store, audit_db_path=":memory:")
        client = TestClient(app)
        r = client.get("/jobs", headers={"x-hermes-role": "viewer"})
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["total"], 0)
        self.assertEqual(j["items"], [])
        self.assertTrue(j["data_as_of"])
        self.assertTrue(j["criteria"])
        r = client.get("/stats", headers={"x-hermes-role": "viewer"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["positions"], 0)
        self.assertTrue(r.json()["data_as_of"])
        r = client.get("/reports/latest", headers={"x-hermes-role": "viewer"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["data_as_of"])


class RbacAndMetricsTest(_Base):
    def test_permission_matrix(self):
        read_paths = ("/jobs", "/stats", "/reports/latest")
        ops_paths = ("/ops/replay", "/ops/reindex")
        for path in read_paths:
            self.assertEqual(self.get(path, role=None).status_code, 401, path)
            for role in ("viewer", "user", "admin"):
                self.assertEqual(self.get(path, role=role).status_code, 200, (path, role))
        self.assertEqual(self.get("/metrics", role=None).status_code, 401)
        self.assertEqual(self.get("/metrics", role="viewer").status_code, 403)
        self.assertEqual(self.get("/metrics", role="user").status_code, 403)
        self.assertEqual(self.get("/metrics", role="admin").status_code, 200)
        for path in ops_paths:
            self.assertEqual(self.post(path, role=None).status_code, 401, path)
            self.assertEqual(self.post(path, role="viewer").status_code, 403, path)
            self.assertEqual(self.post(path, role="user").status_code, 403, path)
            self.assertEqual(self.post(path, role="admin").status_code, 200, path)
        self.assertEqual(self.get("/jobs", role="superuser").status_code, 403)

    def test_metrics_has_at_least_four_hermes_metrics(self):
        self.get("/jobs", role="viewer")
        self.get("/stats", role="viewer")
        text = self.metric_text()
        names = set(re.findall(r"(?m)^hermes_[a-z0-9_]+(?=\{|\s)", text))
        self.assertGreaterEqual(len(names), 4)
        for expected in (
            "hermes_requests_total",
            "hermes_request_latency_ms",
            "hermes_dead_letters_open",
            "hermes_ingest_announcements",
            "hermes_ingest_positions",
            "hermes_up",
            "hermes_ops_replays_total",
        ):
            self.assertIn(expected, text)
        samples = re.findall(r"(?m)^hermes_[a-z0-9_]+(?:\{[^}]*\})? [0-9.eE+-]+$", text)
        self.assertGreaterEqual(len(samples), 4)


class OpsReplayAuditTest(_Base):
    def test_viewer_replay_forbidden_and_dead_letter_untouched(self):
        dl_id = self.store.record_failure(
            "parse_announcement", {"url": "https://x/bad.html"}, "ParseError: bad", "qgsydw"
        )
        self.assertEqual(self.dlq.count_open(), 1)
        r = self.post("/ops/replay", role="viewer")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "PERMISSION_DENIED")
        self.assertEqual(self.dlq.count_open(), 1)
        self.assertEqual(self.dlq.list("open")[0].id, dl_id)
        self.assertEqual(len(self.audit.query(action="ops.replay", limit=50)), 0)

    def test_admin_replay_resolves_dead_letters_and_audits(self):
        self.store.record_failure(
            "parse_announcement", {"url": "https://x/bad1.html"}, "ParseError: bad1", "qgsydw"
        )
        self.dlq.add("parse_announcement", {"url": "https://x/bad2.html"}, "ParseError: bad2", "qgsydw")
        self.assertEqual(self.dlq.count_open(), 2)

        r = self.post("/ops/replay", role="admin")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["ok"], 2)
        self.assertEqual(j["failed"], 0)
        self.assertEqual(j["replayed"], 2)
        self.assertEqual(j["resolved"], 2)
        self.assertEqual(j["remaining_open"], 0)
        self.assertTrue(j["data_as_of"])
        self.assertTrue(j["criteria"])

        self.assertEqual(self.dlq.count_open(), 0)
        self.assertEqual(self.dlq.list("open"), [])
        all_rows = self.dlq.list(None)
        self.assertEqual(len(all_rows), 2)
        self.assertTrue(all(dl.status == "resolved" for dl in all_rows))
        self.assertTrue(all(dl.retry_count == 1 for dl in all_rows))

        rows = self.audit.query(action="ops.replay", limit=50)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["actor"], "role:admin")
        self.assertEqual(row["role"], "admin")
        self.assertEqual(row["resource"], "dead_letter")
        self.assertEqual(row["before"], {"open": 2})
        self.assertEqual(row["after"], {"open": 0})
        self.assertEqual(row["meta"]["replayed_ok"], 2)
        self.assertEqual(row["meta"]["replayed_failed"], 0)
        self.assertEqual(row["meta"]["resolved"], 2)
        self.assertTrue(row["request_id"])

        text = self.metric_text()
        self.assertRegex(text, r"(?m)^hermes_ops_replays_total 1(?:\.0)?$")
        self.assertRegex(text, r"(?m)^hermes_dead_letters_open 0(?:\.0)?$")

        r2 = self.post("/ops/replay", role="admin")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["replayed"], 0)
        self.assertEqual(len(self.audit.query(action="ops.replay", limit=50)), 2)

    def test_replay_failure_keeps_dead_letter_open(self):
        def failing_handler(task_type: str, payload: dict):
            raise RuntimeError("boom")

        app = create_ingest_app(audit_db_path=":memory:", replay_handler=failing_handler)
        client = TestClient(app)
        app.state.dlq.add("parse_announcement", {"url": "https://x/bad.html"}, "err", "qgsydw")
        r = client.post("/ops/replay", headers={"x-hermes-role": "admin"})
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["ok"], 0)
        self.assertEqual(j["failed"], 1)
        self.assertEqual(j["replayed"], 1)
        self.assertEqual(j["resolved"], 0)
        self.assertEqual(j["remaining_open"], 1)
        self.assertEqual(app.state.dlq.count_open(), 1)
        dl = app.state.dlq.list("open")[0]
        self.assertEqual(dl.retry_count, 1)
        self.assertIn("boom", dl.error)
        rows = app.state.audit.query(action="ops.replay", limit=10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["meta"]["replayed_failed"], 1)

    def test_every_request_audited_with_request_id(self):
        r1 = self.get("/healthz", role=None)
        r2 = self.get("/jobs", role="viewer")
        r3 = self.post("/ops/replay", role="viewer")
        r4 = self.post("/ops/replay", role="admin")
        for r in (r1, r2, r3, r4):
            self.assertTrue(r.headers.get("x-request-id"))
        rows = self.audit.query(action="api.request", limit=100)
        self.assertEqual(len(rows), 4)
        statuses = sorted(row["meta"]["status_code"] for row in rows)
        self.assertEqual(statuses, [200, 200, 200, 403])
        self.assertTrue(all(row["request_id"] for row in rows))
        replay_req_ids = {row["request_id"] for row in rows if row["resource_id"] == "/ops/replay"}
        self.assertIn(r4.headers["x-request-id"], replay_req_ids)


class ReindexAndReadOnlyTest(_Base):
    def test_admin_reindex_does_not_write_business_tables(self):
        ann_hash = self.store.content_hash("announcements")
        pos_hash = self.store.content_hash("positions")
        before_row = self.store.announcement_row("https://www.qgsydw.com/notice/2027-hn-001.html")
        r = self.post("/ops/reindex", role="admin")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["index"], "positions")
        self.assertEqual(j["reindexed"], 4)
        self.assertEqual(j["announcements"], 2)
        self.assertEqual(j["positions"], 4)
        self.assertTrue(j["data_as_of"])
        self.assertTrue(j["criteria"])
        self.assertEqual(self.store.content_hash("announcements"), ann_hash)
        self.assertEqual(self.store.content_hash("positions"), pos_hash)
        after_row = self.store.announcement_row("https://www.qgsydw.com/notice/2027-hn-001.html")
        self.assertEqual(after_row["last_seen"], before_row["last_seen"])
        rows = self.audit.query(action="ops.reindex", limit=10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["role"], "admin")
        self.assertEqual(rows[0]["after"]["positions"], 4)

    def test_no_business_write_endpoints(self):
        write_routes = set()
        for route in self.app.routes:
            methods = getattr(route, "methods", set()) or set()
            path = getattr(route, "path", "")
            for method in methods:
                if method in {"POST", "PUT", "PATCH", "DELETE"}:
                    write_routes.add((method, path))
        self.assertEqual(write_routes, {("POST", "/ops/replay"), ("POST", "/ops/reindex")})

    def test_get_jobs_does_not_write_business_tables(self):
        ann_hash = self.store.content_hash("announcements")
        pos_hash = self.store.content_hash("positions")
        before = self.store.announcement_row("https://www.qgsydw.com/notice/2027-hn-001.html")
        self.assertEqual(self.get("/jobs", role="viewer").status_code, 200)
        self.assertEqual(self.get("/stats", role="viewer").status_code, 200)
        self.assertEqual(self.get("/reports/latest", role="viewer").status_code, 200)
        self.assertEqual(self.store.content_hash("announcements"), ann_hash)
        self.assertEqual(self.store.content_hash("positions"), pos_hash)
        after = self.store.announcement_row("https://www.qgsydw.com/notice/2027-hn-001.html")
        self.assertEqual(after["last_seen"], before["last_seen"])


if __name__ == "__main__":
    unittest.main()

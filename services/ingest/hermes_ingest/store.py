"""落库与幂等（ING-01）：sqlite 版 upsert（first_seen 不变 / last_seen 更新 / dedupe_key 唯一）；
解析失败落 hermes_platform.retry.DeadLetterQueue，可列出与重放。

表结构与 docs/adr/0005-data-model.md §1 对齐（announcements / positions）。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, date, datetime

from hermes_platform.errors import ParseError
from hermes_platform.retry import DeadLetterQueue
from hermes_warehouse.criteria import is_active, parse_degree, parse_fresh, parse_major

from .adapters.base import AnnouncementRecord, PositionRecord, SourceAdapter

SCHEMA = """
CREATE TABLE IF NOT EXISTS announcements (
    url TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT,
    region TEXT,
    title TEXT NOT NULL,
    publish_date TEXT,
    deadline TEXT,
    headcount INTEGER,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    is_active INTEGER NOT NULL,
    needs_manual_review INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    announcement_url TEXT NOT NULL,
    source TEXT NOT NULL,
    region TEXT,
    unit TEXT NOT NULL,
    name TEXT NOT NULL,
    headcount INTEGER,
    education_raw TEXT,
    major_raw TEXT,
    target_raw TEXT,
    degree_ok INTEGER NOT NULL,
    fresh_ok INTEGER NOT NULL,
    major_unlimited INTEGER NOT NULL,
    major_cs INTEGER NOT NULL,
    match INTEGER NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    dedupe_key TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_positions_source ON positions(source);
"""

ANN_HASH_COLS = (
    "url, source, source_id, region, title, publish_date, deadline, headcount, first_seen, is_active, needs_manual_review"
)
POS_HASH_COLS = (
    "announcement_url, source, region, unit, name, headcount, education_raw, major_raw, target_raw, "
    "degree_ok, fresh_ok, major_unlimited, major_cs, match, first_seen, dedupe_key"
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class IngestStore:
    def __init__(self, db_path: str = ":memory:", dlq: DeadLetterQueue | None = None):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()
        self.dlq = dlq or DeadLetterQueue(":memory:")

    # ---------- upsert ----------
    def upsert_announcement(self, rec: AnnouncementRecord, now: str, as_of: date | None = None) -> bool:
        as_of = as_of or date.today()
        active, _reason = is_active(rec.deadline, as_of)
        with self._lock:
            exists = self._conn.execute("SELECT 1 FROM announcements WHERE url = ?", (rec.url,)).fetchone() is not None
            self._conn.execute(
                """
                INSERT INTO announcements (url, source, source_id, region, title, publish_date, deadline, headcount,
                                           first_seen, last_seen, is_active, needs_manual_review)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(url) DO UPDATE SET
                    source = excluded.source, source_id = excluded.source_id, region = excluded.region,
                    title = excluded.title, publish_date = excluded.publish_date, deadline = excluded.deadline,
                    headcount = excluded.headcount, last_seen = excluded.last_seen,
                    is_active = excluded.is_active, needs_manual_review = excluded.needs_manual_review
                """,
                (
                    rec.url, rec.source, rec.source_id, rec.region, rec.title,
                    rec.publish_date.isoformat() if rec.publish_date else None,
                    rec.deadline.isoformat() if rec.deadline else None,
                    rec.headcount, now, now, int(active), int(rec.needs_manual_review),
                ),
            )
            self._conn.commit()
        return not exists

    def upsert_position(self, rec: PositionRecord, now: str) -> bool:
        mj = parse_major(rec.major_raw)
        dg = parse_degree(rec.education_raw)
        fr = parse_fresh(rec.target_raw)
        match = mj.major_unlimited or mj.major_cs
        with self._lock:
            exists = (
                self._conn.execute("SELECT 1 FROM positions WHERE dedupe_key = ?", (rec.dedupe_key,)).fetchone()
                is not None
            )
            self._conn.execute(
                """
                INSERT INTO positions (announcement_url, source, region, unit, name, headcount, education_raw,
                                       major_raw, target_raw, degree_ok, fresh_ok, major_unlimited, major_cs, match,
                                       first_seen, last_seen, dedupe_key)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(dedupe_key) DO UPDATE SET
                    source = excluded.source, region = excluded.region, unit = excluded.unit, name = excluded.name,
                    headcount = excluded.headcount, education_raw = excluded.education_raw,
                    major_raw = excluded.major_raw, target_raw = excluded.target_raw,
                    degree_ok = excluded.degree_ok, fresh_ok = excluded.fresh_ok,
                    major_unlimited = excluded.major_unlimited, major_cs = excluded.major_cs,
                    match = excluded.match, last_seen = excluded.last_seen
                """,
                (
                    rec.announcement_url, rec.source, rec.region, rec.unit, rec.name, rec.headcount,
                    rec.education_raw, rec.major_raw, rec.target_raw,
                    int(dg.degree_ok), int(fr.fresh_grad), int(mj.major_unlimited), int(mj.major_cs), int(match),
                    now, now, rec.dedupe_key,
                ),
            )
            self._conn.commit()
        return not exists

    def ingest(self, records: Iterable[AnnouncementRecord], now: str | None = None, as_of: date | None = None) -> dict:
        now = now or _now_iso()
        stats = {"announcements_created": 0, "announcements_updated": 0, "positions_created": 0, "positions_updated": 0}
        for rec in records:
            if self.upsert_announcement(rec, now, as_of):
                stats["announcements_created"] += 1
            else:
                stats["announcements_updated"] += 1
            for pos in rec.positions:
                if self.upsert_position(pos, now):
                    stats["positions_created"] += 1
                else:
                    stats["positions_updated"] += 1
        return stats

    # ---------- 失败 → 死信 ----------
    def record_failure(self, task_type: str, payload: dict, error: str, source: str = "") -> int:
        return self.dlq.add(task_type=task_type, payload=payload, error=error, source=source)

    # ---------- 查询 / 校验 ----------
    def count(self, table: str) -> int:
        if table not in ("announcements", "positions"):
            raise ValueError(table)
        with self._lock:
            return int(self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def content_hash(self, table: str) -> str:
        """关键字段 hash（排除 last_seen）：两次重跑必须一致。"""
        cols = ANN_HASH_COLS if table == "announcements" else POS_HASH_COLS
        with self._lock:
            rows = self._conn.execute(f"SELECT {cols} FROM {table} ORDER BY 1, 2").fetchall()
        payload = json.dumps([[None if v is None else str(v) for v in r] for r in rows], ensure_ascii=False)
        return hashlib.md5(payload.encode("utf-8")).hexdigest()[:16]

    def first_seen_of(self, table: str, key: str) -> str | None:
        col = "url" if table == "announcements" else "dedupe_key"
        with self._lock:
            row = self._conn.execute(f"SELECT first_seen FROM {table} WHERE {col} = ?", (key,)).fetchone()
        return row[0] if row else None

    def last_seen_of(self, table: str, key: str) -> str | None:
        col = "url" if table == "announcements" else "dedupe_key"
        with self._lock:
            row = self._conn.execute(f"SELECT last_seen FROM {table} WHERE {col} = ?", (key,)).fetchone()
        return row[0] if row else None

    def position_row(self, dedupe_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM positions WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
        return dict(row) if row else None

    def announcement_row(self, url: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM announcements WHERE url = ?", (url,)).fetchone()
        return dict(row) if row else None

    def close(self) -> None:
        self._conn.close()


def ingest_items(adapter: SourceAdapter, items, store: IngestStore, now: str | None = None, as_of: date | None = None) -> dict:
    """列表项 → 详情 → 落库；单条解析失败进死信、不中断批次。"""
    now = now or _now_iso()
    stats = {"ok": 0, "failed": 0}
    for item in items:
        try:
            rec = adapter.fetch_detail(item)
        except ParseError as exc:
            store.record_failure("parse_announcement", {"url": item.url, "title": item.title}, str(exc), adapter.source)
            stats["failed"] += 1
            continue
        store.ingest([rec], now=now, as_of=as_of)
        stats["ok"] += 1
    return stats

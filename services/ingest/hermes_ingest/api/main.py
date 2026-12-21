"""Ingest 只读 API（ING-02）：/healthz /metrics /jobs /stats /reports/latest + admin /ops/replay /ops/reindex。

鉴权（DES-02 权限矩阵）：请求头 `X-Hermes-Role: viewer|user|admin`（`Settings.role_header`）；
缺省/空 → 401 UNAUTHENTICATED；权限或角色门槛不足 → 403 PERMISSION_DENIED（hermes_platform.rbac）。
审计：每个请求写 `api.request`（中间件，100% 覆盖）；重放写 `ops.replay`，重建索引写 `ops.reindex`。
指标：/metrics 走 hermes_platform.metrics.Registry，输出 ≥ 4 个 hermes_* 指标。
只读：业务表（announcements / positions）只做 SELECT；/ops/reindex 只刷新进程内索引快照，不写业务表。
"""
from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from hermes_platform.audit import AuditLog
from hermes_platform.config import Settings
from hermes_platform.errors import HermesError, InvalidParamError, PermissionDeniedError
from hermes_platform.logging import BoundLogger, get_logger, request_context
from hermes_platform.metrics import Registry
from hermes_platform.rbac import Permission, Role, has_permission, parse_role
from hermes_platform.retry import DeadLetterQueue
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from ..adapters.base import AnnouncementRecord, PositionRecord
from ..store import IngestStore
from .schemas import (
    HealthResponse,
    JobsResponse,
    ReindexResponse,
    ReplayResponse,
    ReportResponse,
    StatsResponse,
)

__version__ = "0.1.0"
ROLE_LEVEL: dict[Role, int] = {Role.VIEWER: 0, Role.USER: 1, Role.ADMIN: 2}
MAX_LIMIT = 500

CRITERIA_NOTES: list[str] = [
    "major_unlimited（专业不限）只认明确“专业不限/不限专业/专业要求不限”；“计算机类不限/类内不限”只算 major_cs。",
    "match = major_unlimited OR major_cs（计算机类考生可报）。",
    "degree_ok 表示本科可报：本科/大专及以上/学历不限为真；仅硕博或高层次人才引进（无本科放宽）为假。",
    "fresh_ok 表示应届可报：出现选聘/选调/遴选/调动/在职在编一律为假；应届/毕业生/届别为真。",
    "deadline 取报名区间结束日或“报名截止时间”；无法解析为 NULL 且 needs_manual_review=1；deadline 为空按在报处理（待人工确认）。",
    "data_as_of = max(last_seen)::date（无数据时取当前 UTC 日期）。",
]

DEFINITIONS: dict[str, str] = {
    "major_unlimited": "专业不限（仅明确“专业不限/不限专业/不限”）",
    "major_cs": "计算机类不限或计算机相关专业（不含“专业不限”）",
    "match": "计算机类考生可报 = major_unlimited OR major_cs",
    "degree_ok": "本科可报（大专及以上/学历不限也算）",
    "fresh_ok": "应届可报（选聘/选调/遴选/调动/在职在编不算）",
    "deadline": "报名截止日；区间取结束日；NULL=无法识别（待人工确认）",
    "is_active": "在报：deadline 为空或 >= 当前日期",
    "data_as_of": "数据快照日 = max(last_seen)::date",
}

_TRUE_VALUES = {"1", "true", "yes", "y", "on"}
_FALSE_VALUES = {"0", "false", "no", "n", "off"}
_ALL_VALUES = {"all", "any", "*"}

_log = BoundLogger(get_logger("hermes_ingest.api"))


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_bool_param(name: str, raw: str | None) -> bool | None:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s == "":
        return None
    if s in _TRUE_VALUES:
        return True
    if s in _FALSE_VALUES:
        return False
    raise InvalidParamError(
        f"参数 {name} 必须是布尔值（true/false/1/0）", param=name, value=str(raw)[:40]
    )


def _escape_like(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _run_query(store: IngestStore, sql: str, args: tuple[Any, ...] = (), metrics: dict | None = None):
    t0 = time.perf_counter()
    with store._lock:
        rows = store._conn.execute(sql, list(args)).fetchall()
    if metrics is not None:
        metrics["sql_latency_ms"].observe((time.perf_counter() - t0) * 1000.0)
    return rows


def _scalar(store: IngestStore, sql: str, args: tuple[Any, ...] = (), metrics: dict | None = None) -> int:
    rows = _run_query(store, sql, args, metrics)
    if not rows or rows[0][0] is None:
        return 0
    return int(rows[0][0])


def _data_as_of(store: IngestStore, metrics: dict | None = None) -> str:
    rows = _run_query(
        store,
        "SELECT MAX(last_seen) FROM ("
        "SELECT last_seen FROM announcements UNION ALL SELECT last_seen FROM positions"
        ")",
        (),
        metrics,
    )
    if rows and rows[0][0]:
        return str(rows[0][0])[:10]
    return datetime.now(UTC).date().isoformat()


def _role_or_none(request: Request, role_header: str) -> Role | None:
    raw = request.headers.get(role_header)
    if raw is None or not raw.strip():
        return None
    return parse_role(raw)


class _ObsMiddleware(BaseHTTPMiddleware):
    """请求计数 + 延迟 + request_id + 结构化日志 + 全量 api.request 审计。"""

    async def dispatch(self, request: Request, call_next):
        t0 = time.perf_counter()
        app = request.app
        rid_header = getattr(app.state.settings, "request_id_header", "x-request-id")
        rid = (request.headers.get(rid_header) or "").strip()[:64] or uuid.uuid4().hex[:12]
        request.state.request_id = rid
        with request_context(rid):
            response = await call_next(request)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            path = request.url.path
            app.state.metrics["requests_total"].inc(path=path, status=str(response.status_code))
            app.state.metrics["request_latency_ms"].observe(elapsed_ms)
            raw_role = (request.headers.get(app.state.role_header) or "").strip().lower()
            role_label = raw_role if raw_role in ("viewer", "user", "admin") else (raw_role or "anonymous")
            app.state.audit.record(
                actor=f"role:{role_label}",
                role=role_label[:16],
                action="api.request",
                resource="ingest",
                resource_id=path,
                request_id=rid,
                status_code=response.status_code,
                elapsed_ms=round(elapsed_ms, 2),
            )
            _log.info(
                "http.request",
                method=request.method,
                path=path,
                status=response.status_code,
                elapsed_ms=round(elapsed_ms, 2),
            )
            response.headers.setdefault("x-request-id", rid)
            response.headers.setdefault("x-content-type-options", "nosniff")
            return response


def _seed_demo(store: IngestStore, now: str | None = None) -> None:
    """默认内存库的离线演示数据（覆盖 专业不限 / 计算机类不限 / 学历 / 应届 口径）。"""
    now = now or _utc_now()
    today = datetime.now(UTC).date()
    publish = today - timedelta(days=10)
    deadline = today + timedelta(days=30)
    records = [
        AnnouncementRecord(
            url="https://www.qgsydw.com/notice/2027-hn-001.html",
            source="qgsydw",
            title="2027年株洲市事业单位公开招聘公告",
            region="湖南",
            source_id="2027-hn-001",
            publish_date=publish,
            deadline=deadline,
            headcount=3,
            positions=[
                PositionRecord(
                    announcement_url="https://www.qgsydw.com/notice/2027-hn-001.html",
                    source="qgsydw",
                    region="湖南",
                    unit="株洲市财政局",
                    name="综合管理岗",
                    headcount=1,
                    education_raw="本科及以上",
                    major_raw="专业不限",
                    target_raw="应届毕业生",
                ),
                PositionRecord(
                    announcement_url="https://www.qgsydw.com/notice/2027-hn-001.html",
                    source="qgsydw",
                    region="湖南",
                    unit="株洲市大数据中心",
                    name="信息技术岗",
                    headcount=2,
                    education_raw="本科及以上",
                    major_raw="计算机类不限",
                    target_raw="应届毕业生",
                ),
                PositionRecord(
                    announcement_url="https://www.qgsydw.com/notice/2027-hn-001.html",
                    source="qgsydw",
                    region="湖南",
                    unit="株洲市发改委",
                    name="项目管理岗",
                    headcount=1,
                    education_raw="本科及以上",
                    major_raw="计算机类（含软件工程）",
                    target_raw="公开选调",
                ),
            ],
        ),
        AnnouncementRecord(
            url="https://www.qgsydw.com/notice/2027-jx-003.html",
            source="qgsydw",
            title="2027年江西省高层次人才引进公告",
            region="江西",
            source_id="2027-jx-003",
            publish_date=publish,
            deadline=None,
            headcount=1,
            needs_manual_review=True,
            positions=[
                PositionRecord(
                    announcement_url="https://www.qgsydw.com/notice/2027-jx-003.html",
                    source="qgsydw",
                    region="江西",
                    unit="江西省科学院",
                    name="技术岗",
                    headcount=1,
                    education_raw="硕士研究生及以上",
                    major_raw="计算机类不限",
                    target_raw="",
                )
            ],
        ),
    ]
    store.ingest(records, now=now, as_of=today)


def _job_dict(row, data_as_of: str, today: date) -> dict[str, Any]:
    d = dict(row)
    for key in ("degree_ok", "fresh_ok", "major_unlimited", "major_cs", "match"):
        d[key] = bool(d.get(key))
    d["is_active"] = True if d.get("is_active") is None else bool(d.get("is_active"))
    d["needs_manual_review"] = bool(d.get("needs_manual_review")) or d.get("deadline") is None
    if d.get("deadline"):
        d["days_to_deadline"] = (date.fromisoformat(str(d["deadline"])[:10]) - today).days
    else:
        d["days_to_deadline"] = None
    d["data_as_of"] = data_as_of
    return d


def _stats_payload(store: IngestStore, dlq: DeadLetterQueue, metrics: dict) -> dict[str, Any]:
    data_as_of = _data_as_of(store, metrics)
    generated_at = _utc_now()
    ann = _run_query(
        store,
        "SELECT COUNT(*) AS total, COALESCE(SUM(is_active), 0) AS active,"
        " COALESCE(SUM(needs_manual_review), 0) AS manual FROM announcements",
        (),
        metrics,
    )[0]
    pos = _run_query(
        store,
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(CASE WHEN COALESCE(a.is_active, 1) = 1 THEN 1 ELSE 0 END), 0) AS active,"
        " COALESCE(SUM(p.match), 0) AS match_n,"
        " COALESCE(SUM(p.degree_ok), 0) AS degree_n,"
        " COALESCE(SUM(p.fresh_ok), 0) AS fresh_n,"
        " COALESCE(SUM(p.major_unlimited), 0) AS unlimited_n,"
        " COALESCE(SUM(p.major_cs), 0) AS cs_n"
        " FROM positions p LEFT JOIN announcements a ON a.url = p.announcement_url",
        (),
        metrics,
    )[0]

    by_source: dict[str, dict[str, int]] = {}
    for r in _run_query(
        store,
        "SELECT p.source AS source, COUNT(*) AS positions,"
        " COALESCE(SUM(CASE WHEN COALESCE(a.is_active, 1) = 1 THEN 1 ELSE 0 END), 0) AS active_positions,"
        " COALESCE(SUM(p.match), 0) AS match_positions"
        " FROM positions p LEFT JOIN announcements a ON a.url = p.announcement_url"
        " GROUP BY p.source ORDER BY p.source",
        (),
        metrics,
    ):
        key = str(r["source"] or "unknown")
        by_source[key] = {
            "announcements": 0,
            "positions": int(r["positions"]),
            "active_positions": int(r["active_positions"]),
            "match_positions": int(r["match_positions"]),
        }
    for r in _run_query(
        store,
        "SELECT source, COUNT(*) AS announcements, COALESCE(SUM(is_active), 0) AS active_announcements"
        " FROM announcements GROUP BY source ORDER BY source",
        (),
        metrics,
    ):
        key = str(r["source"] or "unknown")
        entry = by_source.setdefault(
            key, {"announcements": 0, "positions": 0, "active_positions": 0, "match_positions": 0}
        )
        entry["announcements"] = int(r["announcements"])
        entry["active_announcements"] = int(r["active_announcements"])

    by_region: dict[str, dict[str, int]] = {}
    for r in _run_query(
        store,
        "SELECT COALESCE(p.region, a.region, 'unknown') AS region, COUNT(*) AS positions,"
        " COALESCE(SUM(CASE WHEN COALESCE(a.is_active, 1) = 1 THEN 1 ELSE 0 END), 0) AS active_positions,"
        " COALESCE(SUM(p.match), 0) AS match_positions"
        " FROM positions p LEFT JOIN announcements a ON a.url = p.announcement_url"
        " GROUP BY COALESCE(p.region, a.region, 'unknown') ORDER BY 1",
        (),
        metrics,
    ):
        by_region[str(r["region"])] = {
            "positions": int(r["positions"]),
            "active_positions": int(r["active_positions"]),
            "match_positions": int(r["match_positions"]),
        }

    open_dead = dlq.count_open()
    total_dead = len(dlq.list(None))
    return {
        "announcements": int(ann["total"]),
        "positions": int(pos["total"]),
        "active_announcements": int(ann["active"]),
        "active_positions": int(pos["active"]),
        "match_positions": int(pos["match_n"]),
        "degree_ok_positions": int(pos["degree_n"]),
        "fresh_ok_positions": int(pos["fresh_n"]),
        "major_unlimited_positions": int(pos["unlimited_n"]),
        "major_cs_positions": int(pos["cs_n"]),
        "needs_manual_review_announcements": int(ann["manual"]),
        "dead_letters_open": open_dead,
        "dead_letters_total": total_dead,
        "by_source": by_source,
        "by_region": by_region,
        "generated_at": generated_at,
        "data_as_of": data_as_of,
        "criteria": list(CRITERIA_NOTES),
        "criteria_notes": list(CRITERIA_NOTES),
        "definitions": dict(DEFINITIONS),
    }


def create_ingest_app(
    *,
    store: IngestStore | None = None,
    dlq: DeadLetterQueue | None = None,
    audit_db_path: str = ":memory:",
    settings: Settings | None = None,
    role_header: str | None = None,
    replay_handler: Callable[[str, dict], object] | None = None,
    seed_demo: bool = True,
) -> FastAPI:
    settings = settings or Settings.from_env()
    role_header = role_header or settings.role_header

    if store is None:
        store = IngestStore(":memory:", dlq=dlq)
        if seed_demo:
            _seed_demo(store)
    if dlq is None:
        dlq = store.dlq
    else:
        store.dlq = dlq
    audit = AuditLog(audit_db_path)
    handler = replay_handler or (lambda task_type, payload: {"task_type": task_type, "replayed": True})

    mreg = Registry()
    metrics = {
        "requests_total": mreg.counter("hermes_requests_total", "HTTP 请求总数", ("path", "status")),
        "refusals_total": mreg.counter("hermes_refusals_total", "拒答次数", ("reason",)),
        "tool_errors_total": mreg.counter("hermes_tool_errors_total", "工具/执行器错误数", ("code",)),
        "sql_latency_ms": mreg.histogram(
            "hermes_sql_latency_ms",
            "SQL 执行耗时(ms)",
            buckets=(1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000),
        ),
        "request_latency_ms": mreg.histogram(
            "hermes_request_latency_ms",
            "端到端请求耗时(ms)",
            buckets=(10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        ),
        "dead_letters_open": mreg.gauge("hermes_dead_letters_open", "未处理死信数"),
        "up": mreg.gauge("hermes_up", "服务存活（1=up）"),
        "announcements": mreg.gauge("hermes_ingest_announcements", "公告总数"),
        "positions": mreg.gauge("hermes_ingest_positions", "岗位总数"),
        "ops_replays_total": mreg.counter("hermes_ops_replays_total", "死信重放总次数"),
        "ops_reindex_total": mreg.counter("hermes_ops_reindex_total", "重建索引总次数"),
    }
    metrics["up"].set(1)
    metrics["dead_letters_open"].set(dlq.count_open())
    metrics["announcements"].set(_scalar(store, "SELECT COUNT(*) FROM announcements"))
    metrics["positions"].set(_scalar(store, "SELECT COUNT(*) FROM positions"))

    app = FastAPI(title="hermes ingest", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.role_header = role_header
    app.state.store = store
    app.state.dlq = dlq
    app.state.audit = audit
    app.state.metrics = metrics
    app.state.metrics_registry = mreg
    app.state.replay_handler = handler
    app.state.search_index = {"positions": int(metrics["positions"].value()), "built_at": _utc_now()}
    app.add_middleware(_ObsMiddleware)

    class _Unauthenticated(Exception):
        pass

    def _guard(request: Request, perm: Permission, *, min_role: Role) -> Role:
        role = _role_or_none(request, role_header)
        if role is None:
            raise _Unauthenticated
        if not has_permission(role, perm) or ROLE_LEVEL[role] < ROLE_LEVEL[min_role]:
            raise PermissionDeniedError(
                f"角色 {role.value} 无权访问 {request.url.path}", role=role.value, permission=perm.value
            )
        return role

    def _refresh_gauges() -> None:
        metrics["dead_letters_open"].set(dlq.count_open())
        metrics["announcements"].set(_scalar(store, "SELECT COUNT(*) FROM announcements"))
        metrics["positions"].set(_scalar(store, "SELECT COUNT(*) FROM positions"))

    @app.exception_handler(_Unauthenticated)
    async def _unauth(request: Request, exc: _Unauthenticated):
        return JSONResponse(
            {"code": "UNAUTHENTICATED", "message": f"缺少 {role_header} 请求头（viewer/user/admin）"},
            status_code=401,
        )

    @app.exception_handler(PermissionDeniedError)
    async def _forbidden(request: Request, exc: PermissionDeniedError):
        metrics["tool_errors_total"].inc(code=exc.code)
        return JSONResponse(
            {"code": exc.code, "message": exc.message, "details": exc.details}, status_code=403
        )

    @app.exception_handler(InvalidParamError)
    async def _invalid_param(request: Request, exc: InvalidParamError):
        metrics["tool_errors_total"].inc(code=exc.code)
        return JSONResponse(
            {"code": exc.code, "message": exc.message, "details": exc.details}, status_code=exc.http_status
        )

    @app.exception_handler(HermesError)
    async def _hermes_error(request: Request, exc: HermesError):
        metrics["tool_errors_total"].inc(code=exc.code)
        return JSONResponse(
            {"code": exc.code, "message": exc.message, "details": exc.details}, status_code=exc.http_status
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        metrics["tool_errors_total"].inc(code="INVALID_PARAM")
        return JSONResponse(
            {
                "code": "INVALID_PARAM",
                "message": "请求参数校验失败",
                "details": {"errors": jsonable_encoder(exc.errors())},
            },
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, f"HTTP_{exc.status_code}")
        return JSONResponse({"code": code, "message": str(exc.detail)}, status_code=exc.status_code)

    @app.get("/healthz", response_model=HealthResponse)
    async def healthz():
        return {"status": "ok", "service": "ingest", "version": __version__}

    @app.get("/metrics")
    async def metrics_endpoint(request: Request):
        _guard(request, Permission.ADMIN, min_role=Role.ADMIN)
        _refresh_gauges()
        return PlainTextResponse(
            mreg.render(), media_type="text/plain; version=0.0.4; charset=utf-8"
        )

    @app.get("/jobs", response_model=JobsResponse)
    async def jobs_endpoint(
        request: Request,
        region: Annotated[str | None, Query(max_length=64)] = None,
        source: Annotated[str | None, Query(max_length=32)] = None,
        keyword: Annotated[str | None, Query(max_length=100)] = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
        degree_ok: Annotated[str | None, Query(max_length=8)] = None,
        fresh_ok: Annotated[str | None, Query(max_length=8)] = None,
        major_unlimited: Annotated[str | None, Query(max_length=8)] = None,
        major_cs: Annotated[str | None, Query(max_length=8)] = None,
        match: Annotated[str | None, Query(max_length=8)] = None,
        active: Annotated[str | None, Query(max_length=8)] = None,
        is_active: Annotated[str | None, Query(max_length=8)] = None,
        include_expired: Annotated[str | None, Query(max_length=8)] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        _guard(request, Permission.QUERY, min_role=Role.VIEWER)
        where: list[str] = []
        args: list[Any] = []

        if region:
            pat = f"%{_escape_like(region.strip())}%"
            where.append("COALESCE(p.region, a.region, '') LIKE ? ESCAPE '\\'")
            args.append(pat)
        if source:
            where.append("p.source = ?")
            args.append(source.strip())
        kw = (keyword or q or "").strip()
        if kw:
            pat = f"%{_escape_like(kw)}%"
            where.append(
                "(p.unit LIKE ? ESCAPE '\\' OR p.name LIKE ? ESCAPE '\\'"
                " OR COALESCE(a.title, '') LIKE ? ESCAPE '\\')"
            )
            args.extend([pat, pat, pat])
        for name, raw, col in (
            ("degree_ok", degree_ok, "p.degree_ok"),
            ("fresh_ok", fresh_ok, "p.fresh_ok"),
            ("major_unlimited", major_unlimited, "p.major_unlimited"),
            ("major_cs", major_cs, "p.major_cs"),
            ("match", match, "p.match"),
        ):
            val = _parse_bool_param(name, raw)
            if val is not None:
                where.append(f"{col} = ?")
                args.append(1 if val else 0)

        active_filter: bool | None = True
        raw_active = active if active is not None else is_active
        if raw_active is not None:
            s = raw_active.strip().lower()
            if s in _ALL_VALUES:
                active_filter = None
            else:
                active_filter = _parse_bool_param("active", raw_active)
        inc = _parse_bool_param("include_expired", include_expired)
        if inc:
            active_filter = None
        if active_filter is not None:
            where.append("COALESCE(a.is_active, 1) = ?")
            args.append(1 if active_filter else 0)

        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        base_from = " FROM positions p LEFT JOIN announcements a ON a.url = p.announcement_url"
        total = _scalar(store, "SELECT COUNT(*)" + base_from + where_sql, tuple(args), metrics)
        rows = _run_query(
            store,
            "SELECT p.dedupe_key AS row_id, p.announcement_url AS source_url, p.source AS source,"
            " COALESCE(p.region, a.region) AS region, p.unit AS unit, p.name AS name,"
            " p.headcount AS headcount, p.education_raw AS education_raw, p.major_raw AS major_raw,"
            " p.target_raw AS target_raw, p.degree_ok AS degree_ok, p.fresh_ok AS fresh_ok,"
            " p.major_unlimited AS major_unlimited, p.major_cs AS major_cs, p.match AS match,"
            " a.title AS title, a.publish_date AS publish_date, a.deadline AS deadline,"
            " a.is_active AS is_active, a.needs_manual_review AS needs_manual_review,"
            " p.first_seen AS first_seen, p.last_seen AS last_seen"
            + base_from
            + where_sql
            + " ORDER BY p.source, p.unit, p.name, p.dedupe_key LIMIT ? OFFSET ?",
            tuple(args) + (limit, offset),
            metrics,
        )
        data_as_of = _data_as_of(store, metrics)
        today = datetime.now(UTC).date()
        items = [_job_dict(r, data_as_of, today) for r in rows]
        filters = {
            "region": region,
            "source": source,
            "keyword": kw or None,
            "degree_ok": _parse_bool_param("degree_ok", degree_ok),
            "fresh_ok": _parse_bool_param("fresh_ok", fresh_ok),
            "major_unlimited": _parse_bool_param("major_unlimited", major_unlimited),
            "major_cs": _parse_bool_param("major_cs", major_cs),
            "match": _parse_bool_param("match", match),
            "active": active_filter,
            "limit": limit,
            "offset": offset,
        }
        return JSONResponse(
            {
                "items": items,
                "total": total,
                "count": len(items),
                "limit": limit,
                "offset": offset,
                "filters": filters,
                "data_as_of": data_as_of,
                "criteria": list(CRITERIA_NOTES),
                "criteria_notes": list(CRITERIA_NOTES),
                "definitions": dict(DEFINITIONS),
            },
            status_code=200,
        )

    @app.get("/stats", response_model=StatsResponse)
    async def stats_endpoint(request: Request):
        _guard(request, Permission.QUERY, min_role=Role.VIEWER)
        payload = _stats_payload(store, dlq, metrics)
        return JSONResponse(payload, status_code=200)

    @app.get("/reports/latest", response_model=ReportResponse)
    async def reports_latest(request: Request):
        _guard(request, Permission.QUERY, min_role=Role.VIEWER)
        stats = _stats_payload(store, dlq, metrics)
        manual = stats.get("needs_manual_review_announcements", 0)
        report = {
            "report_id": "latest",
            "report_type": "ingest_latest",
            "generated_at": stats["generated_at"],
            "data_as_of": stats["data_as_of"],
            "criteria": stats["criteria"],
            "criteria_notes": stats["criteria_notes"],
            "definitions": stats["definitions"],
            "summary": stats,
            "totals": {
                "announcements": stats["announcements"],
                "positions": stats["positions"],
                "active_positions": stats["active_positions"],
                "match_positions": stats["match_positions"],
                "dead_letters_open": stats["dead_letters_open"],
            },
            "announcements": stats["announcements"],
            "positions": stats["positions"],
            "active_positions": stats["active_positions"],
            "match_positions": stats["match_positions"],
            "dead_letters_open": stats["dead_letters_open"],
            "by_source": stats["by_source"],
            "by_region": stats["by_region"],
            "dead_letters": {
                "open": stats["dead_letters_open"],
                "total": stats["dead_letters_total"],
            },
            "quality": {
                "announcements": stats["announcements"],
                "positions": stats["positions"],
                "needs_manual_review_announcements": manual,
                "missing_deadline_rate": round(manual / stats["announcements"], 4)
                if stats["announcements"]
                else 0.0,
                "dead_letter_open": stats["dead_letters_open"],
            },
        }
        return JSONResponse(report, status_code=200)

    @app.post("/ops/replay", response_model=ReplayResponse)
    async def ops_replay(request: Request):
        role = _guard(request, Permission.OPS_REPLAY, min_role=Role.ADMIN)
        rid = getattr(request.state, "request_id", "")
        before_open = dlq.count_open()
        ok, failed = dlq.replay_all(handler)
        after_open = dlq.count_open()
        metrics["ops_replays_total"].inc()
        metrics["dead_letters_open"].set(after_open)
        audit.record(
            actor=f"role:{role.value}",
            role=role.value,
            action="ops.replay",
            resource="dead_letter",
            resource_id="open",
            request_id=rid,
            before={"open": before_open},
            after={"open": after_open},
            replayed_ok=ok,
            replayed_failed=failed,
            resolved=ok,
        )
        _log.info(
            "ops.replay",
            actor=role.value,
            replayed_ok=ok,
            replayed_failed=failed,
            before_open=before_open,
            after_open=after_open,
        )
        return JSONResponse(
            {
                "ok": ok,
                "failed": failed,
                "replayed": ok + failed,
                "resolved": ok,
                "remaining_open": after_open,
                "request_id": rid,
                "data_as_of": _data_as_of(store, metrics),
                "criteria": list(CRITERIA_NOTES),
                "criteria_notes": list(CRITERIA_NOTES),
                "definitions": dict(DEFINITIONS),
            },
            status_code=200,
        )

    @app.post("/ops/reindex", response_model=ReindexResponse)
    async def ops_reindex(request: Request):
        role = _guard(request, Permission.OPS_REPLAY, min_role=Role.ADMIN)
        rid = getattr(request.state, "request_id", "")
        announcements = _scalar(store, "SELECT COUNT(*) FROM announcements", (), metrics)
        positions = _scalar(store, "SELECT COUNT(*) FROM positions", (), metrics)
        built_at = _utc_now()
        app.state.search_index = {
            "announcements": announcements,
            "positions": positions,
            "built_at": built_at,
        }
        metrics["ops_reindex_total"].inc()
        audit.record(
            actor=f"role:{role.value}",
            role=role.value,
            action="ops.reindex",
            resource="ingest.index",
            resource_id="positions",
            request_id=rid,
            after={"announcements": announcements, "positions": positions, "built_at": built_at},
        )
        _log.info("ops.reindex", actor=role.value, announcements=announcements, positions=positions)
        return JSONResponse(
            {
                "reindexed": positions,
                "index": "positions",
                "announcements": announcements,
                "positions": positions,
                "request_id": rid,
                "data_as_of": _data_as_of(store, metrics),
                "criteria": list(CRITERIA_NOTES),
                "criteria_notes": list(CRITERIA_NOTES),
                "definitions": dict(DEFINITIONS),
            },
            status_code=200,
        )

    return app


create_app = create_ingest_app
app = create_ingest_app(audit_db_path=os.environ.get("HERMES_AUDIT_DB_PATH", ":memory:"))

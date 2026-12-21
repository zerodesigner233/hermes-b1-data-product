"""hermes_ingest API 响应模型（ING-02）。

所有业务响应都带 `data_as_of`（数据快照日）与口径说明字段（`criteria` / `definitions`）。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class JobItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    row_id: str
    source: str
    source_url: str
    region: str | None = None
    unit: str
    name: str
    headcount: int | None = None
    education_raw: str | None = None
    major_raw: str | None = None
    target_raw: str | None = None
    degree_ok: bool
    fresh_ok: bool
    major_unlimited: bool
    major_cs: bool
    match: bool
    title: str | None = None
    publish_date: str | None = None
    deadline: str | None = None
    days_to_deadline: int | None = None
    is_active: bool = True
    needs_manual_review: bool = False
    first_seen: str | None = None
    last_seen: str | None = None
    data_as_of: str


class JobsResponse(BaseModel):
    items: list[JobItem] = Field(default_factory=list)
    total: int = 0
    count: int = 0
    limit: int = 100
    offset: int = 0
    filters: dict[str, Any] = Field(default_factory=dict)
    data_as_of: str
    criteria: list[str] = Field(default_factory=list)
    criteria_notes: list[str] = Field(default_factory=list)
    definitions: dict[str, str] = Field(default_factory=dict)


class StatsResponse(BaseModel):
    announcements: int = 0
    positions: int = 0
    active_announcements: int = 0
    active_positions: int = 0
    match_positions: int = 0
    degree_ok_positions: int = 0
    fresh_ok_positions: int = 0
    major_unlimited_positions: int = 0
    major_cs_positions: int = 0
    dead_letters_open: int = 0
    dead_letters_total: int = 0
    by_source: dict[str, dict[str, int]] = Field(default_factory=dict)
    by_region: dict[str, dict[str, int]] = Field(default_factory=dict)
    generated_at: str
    data_as_of: str
    criteria: list[str] = Field(default_factory=list)
    criteria_notes: list[str] = Field(default_factory=list)
    definitions: dict[str, str] = Field(default_factory=dict)


class ReportResponse(BaseModel):
    report_id: str = "latest"
    report_type: str = "ingest_latest"
    generated_at: str
    data_as_of: str
    criteria: list[str] = Field(default_factory=list)
    criteria_notes: list[str] = Field(default_factory=list)
    definitions: dict[str, str] = Field(default_factory=dict)
    summary: dict[str, Any] = Field(default_factory=dict)
    totals: dict[str, int] = Field(default_factory=dict)
    by_source: dict[str, dict[str, int]] = Field(default_factory=dict)
    by_region: dict[str, dict[str, int]] = Field(default_factory=dict)
    dead_letters: dict[str, int] = Field(default_factory=dict)
    quality: dict[str, Any] = Field(default_factory=dict)


class ReplayResponse(BaseModel):
    ok: int = 0
    failed: int = 0
    replayed: int = 0
    resolved: int = 0
    remaining_open: int = 0
    request_id: str = ""
    data_as_of: str
    criteria: list[str] = Field(default_factory=list)
    criteria_notes: list[str] = Field(default_factory=list)
    definitions: dict[str, str] = Field(default_factory=dict)


class ReindexResponse(BaseModel):
    reindexed: int = 0
    index: str = "positions"
    announcements: int = 0
    positions: int = 0
    request_id: str = ""
    data_as_of: str
    criteria: list[str] = Field(default_factory=list)
    criteria_notes: list[str] = Field(default_factory=list)
    definitions: dict[str, str] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "ingest"
    version: str


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)

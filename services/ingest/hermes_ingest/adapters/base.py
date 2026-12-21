"""源适配器基类与记录类型（ING-01）。

新增一个源 ≤ 5 步（见 README）：
  1) 继承 SourceAdapter，填 source / base_url / encoding；
  2) 实现 parse_list(html) -> list[ListItem]；
  3) 实现 parse_detail(html, url) -> AnnouncementRecord（复用 xls_parser 解析岗位表）；
  4) 在 tests 里加 1 个离线 fixture + 解析测试；
  5) 在 SOURCES 注册表加一行（source -> Adapter 类）。
"""
from __future__ import annotations

import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from hermes_platform.errors import ParseError
from hermes_platform.retry import RateLimiter, retry
from hermes_warehouse.criteria import make_dedupe_key

DEFAULT_UA = "hermes-ingest/0.1 (+https://github.com/zerodesigner233/hermes; contact=local-dev)"


@dataclass(frozen=True)
class AdapterConfig:
    source: str
    base_url: str = ""
    encoding: str = "utf-8"
    rate_limit_per_min: int = 30
    user_agent: str = DEFAULT_UA
    timeout_s: float = 20.0


@dataclass
class PositionRecord:
    announcement_url: str
    source: str
    region: str
    unit: str
    name: str
    headcount: int | None = None
    education_raw: str = ""
    major_raw: str = ""
    target_raw: str = ""
    dedupe_key: str = ""
    first_seen: str = ""
    last_seen: str = ""

    def __post_init__(self):
        if not self.dedupe_key:
            self.dedupe_key = make_dedupe_key(self.unit, self.name, self.region)


@dataclass
class AnnouncementRecord:
    url: str
    source: str
    title: str
    region: str = ""
    source_id: str | None = None
    publish_date: date | None = None
    deadline: date | None = None
    headcount: int | None = None
    needs_manual_review: bool = False
    positions: list[PositionRecord] = field(default_factory=list)


@dataclass
class ListItem:
    url: str
    title: str
    source_id: str | None = None
    publish_date: date | None = None
    region: str = ""


@dataclass
class IngestResult:
    announcements: list[AnnouncementRecord]
    failures: list[dict] = field(default_factory=list)


class SourceAdapter(ABC):
    """配置驱动适配器：网络请求走 self.http_get（测试时注入假函数，不打真实网络）。"""

    source: str = ""
    http_get: Callable[[str], bytes] | None = None

    def __init__(self, config: AdapterConfig | None = None, http_get: Callable[[str], bytes] | None = None):
        self.config = config or AdapterConfig(source=self.source)
        self.source = self.config.source or self.source
        self._limiter = RateLimiter.per_minute(self.config.rate_limit_per_min)
        self.http_get = http_get or self._default_http_get

    # ---- 网络（默认实现：限速 + UA + 重试；不做反爬绕过）----
    def _default_http_get(self, url: str) -> bytes:
        if not self._limiter.allow(self.source):
            raise ParseError("本域名限速触发（rate limit），稍后重试", source=self.source, url=url)
        req = urllib.request.Request(url, headers={"User-Agent": self.config.user_agent})

        def _once() -> bytes:
            with urllib.request.urlopen(req, timeout=self.config.timeout_s) as resp:
                return resp.read()

        return retry(_once, attempts=3, base_delay=1.0, factor=3.0)

    def decode(self, raw: bytes) -> str:
        """按 config.encoding 解码（默认 utf-8），失败回退 gb18030/utf-8（源站编码不统一）。"""
        for enc in (self.config.encoding, "utf-8", "gb18030"):
            try:
                return raw.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        raise ParseError("无法解码页面（encoding 不匹配）", source=self.source)

    # ---- 子类实现 ----
    @abstractmethod
    def parse_list(self, html: str) -> list[ListItem]:
        ...

    @abstractmethod
    def parse_detail(self, html: str, url: str = "") -> AnnouncementRecord:
        ...

    # ---- 编排 ----
    def fetch_list(self, page: int = 1) -> list[ListItem]:
        url = self.config.base_url.rstrip("/") + (f"/list?page={page}" if page > 1 else "/list")
        return self.parse_list(self.decode(self.http_get(url)))

    def fetch_detail(self, item: ListItem) -> AnnouncementRecord:
        try:
            html = self.decode(self.http_get(item.url))
            return self.parse_detail(html, item.url)
        except Exception as exc:  # noqa: BLE001 —— 单条失败不炸批次，交给调用方进死信
            raise ParseError(f"详情解析失败: {exc}", source=self.source, url=item.url) from exc


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# 源注册表：新增源只加一行
SOURCE_ADAPTERS: dict[str, str] = {
    "qgsydw": "hermes_ingest.adapters.qgsydw.QgsydwAdapter",
    "beisen": "",   # 离线 JSON 导入适配器（后续任务）
    "guopin": "",   # 离线导入 / Playwright（不做硬怼风控）
    "xscb": "",
    "offline": "",
}

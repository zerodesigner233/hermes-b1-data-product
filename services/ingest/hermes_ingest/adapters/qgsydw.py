"""qgsydw（全国事业单位招聘网风格）适配器（ING-01）：GB18030 解码、限速、列表/详情解析。

页面结构（fixture 与真实站点同构，测试离线用）：
  列表：<li><a href="/notice/2027-hn-001.html">标题</a><span class="date">2026-11-20</span></li>
  详情：<h1>标题</h1> + <span class="region">湖南</span> + <span class="pubdate">2026-11-20</span>
        + <div class="content">…报名时间：2026年11月1日至2026年12月31日。…<table id="positions">…</table></div>
"""
from __future__ import annotations

import html as html_lib
import re
from datetime import date
from pathlib import PurePosixPath
from urllib.parse import urljoin

from hermes_platform.errors import ParseError
from hermes_warehouse.criteria import parse_deadline

from ..xls_parser import parse_position_table
from .base import AdapterConfig, AnnouncementRecord, ListItem, PositionRecord, SourceAdapter

_TAG_RE = re.compile(r"<[^>]+>")
_LIST_ITEM_RE = re.compile(
    r'<li[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>\s*(?:<span[^>]*class="[^"]*date[^"]*"[^>]*>([\d-]+)</span>)?',
    re.I | re.S,
)
_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_REGION_RE = re.compile(r'<span[^>]*class="[^"]*region[^"]*"[^>]*>(.*?)</span>', re.I | re.S)
_PUBDATE_RE = re.compile(r'<span[^>]*class="[^"]*pubdate[^"]*"[^>]*>(.*?)</span>', re.I | re.S)
_CONTENT_RE = re.compile(r'<div[^>]*class="[^"]*content[^"]*"[^>]*>(.*?)</div>', re.I | re.S)
_DEADLINE_TEXT_RE = re.compile(r"报名(?:时间|截止时间)\s*[：:]\s*([^。；<\n]+)")


def _strip_tags(text: str) -> str:
    return html_lib.unescape(_TAG_RE.sub("", text or "")).strip()


def _parse_date(text: str | None) -> date | None:
    if not text:
        return None
    m = re.search(r"(\d{4})\D(\d{1,2})\D(\d{1,2})", text)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _slug_id(href: str) -> str:
    stem = PurePosixPath(href.split("?")[0]).stem
    return stem or href


class QgsydwAdapter(SourceAdapter):
    source = "qgsydw"

    def __init__(self, config: AdapterConfig | None = None, http_get=None):
        cfg = config or AdapterConfig(
            source="qgsydw", base_url="https://www.qgsydw.com", encoding="gb18030", rate_limit_per_min=12
        )
        super().__init__(cfg, http_get)

    # ---- 列表页 ----
    def parse_list(self, html: str) -> list[ListItem]:
        items: list[ListItem] = []
        for m in _LIST_ITEM_RE.finditer(html or ""):
            href, title, date_s = m.group(1), _strip_tags(m.group(2)), m.group(3)
            if not title or not href:
                continue
            items.append(
                ListItem(
                    url=urljoin(self.config.base_url.rstrip("/") + "/", href),
                    title=title,
                    source_id=_slug_id(href),
                    publish_date=_parse_date(date_s),
                )
            )
        if not items:
            raise ParseError("列表页未解析到任何公告", source=self.source)
        return items

    # ---- 详情页 ----
    def parse_detail(self, html: str, url: str = "") -> AnnouncementRecord:
        m_title = _H1_RE.search(html or "")
        title = _strip_tags(m_title.group(1)) if m_title else ""
        if not title:
            raise ParseError("详情页缺少标题 <h1>", source=self.source, url=url)
        region = _strip_tags(_REGION_RE.search(html).group(1)) if _REGION_RE.search(html) else ""
        pub = _parse_date(_strip_tags(_PUBDATE_RE.search(html).group(1))) if _PUBDATE_RE.search(html) else None

        m_content = _CONTENT_RE.search(html or "")
        content = m_content.group(1) if m_content else html
        deadline_text = ""
        m_dl = _DEADLINE_TEXT_RE.search(_strip_tags(content))
        if m_dl:
            deadline_text = m_dl.group(0)
        dl = parse_deadline(deadline_text)

        try:
            rows = parse_position_table(html)
        except Exception as exc:  # noqa: BLE001
            raise ParseError(f"岗位表解析失败: {exc}", source=self.source, url=url) from exc

        positions = [
            PositionRecord(
                announcement_url=url,
                source=self.source,
                region=region,
                unit=r["unit"],
                name=r["name"],
                headcount=r["headcount"],
                education_raw=r["education_raw"],
                major_raw=r["major_raw"],
                target_raw=r["target_raw"],
            )
            for r in rows
        ]
        heads = [p.headcount for p in positions if p.headcount is not None]
        return AnnouncementRecord(
            url=url,
            source=self.source,
            title=title,
            region=region,
            source_id=_slug_id(url) if url else None,
            publish_date=pub,
            deadline=dl.deadline,
            headcount=sum(heads) if heads else None,
            needs_manual_review=dl.needs_manual_review,
            positions=positions,
        )

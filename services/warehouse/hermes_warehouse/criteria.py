"""B1 招聘口径规则：纯函数、可单测，是 mart_jobs_active 与服务层共用的唯一口径实现。

口径来自 B1 计划“口径回归用例清单”：
  - “专业不限”≠“计算机类不限”：只有明确“专业不限/不限专业”才 major_unlimited；
    “计算机类不限/类内不限”只算 major_cs。
  - “本科及以上 / 大学本科及以上” → degree_ok；纯硕博 / 高层次人才引进（无本科放宽）→ 否。
  - 选聘/选调/遴选/调动 → 不算应届可报。
  - 报名时间“X 至 Y”取 Y；“报名截止时间：X”取 X；无法识别 → 空 + 标记待人工确认。
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date


def norm(text: str | None) -> str:
    """NFKC 归一 + 去首尾空白；None 视为空串。"""
    if not text:
        return ""
    return unicodedata.normalize("NFKC", str(text)).strip()


# ---------------------------------------------------------------- 专业


@dataclass(frozen=True)
class MajorFlags:
    major_unlimited: bool
    major_cs: bool
    reason: str


_CLASS_UNLIMITED = re.compile(r"(计算机类|计算机相关专业类|工学类|电子信息类)\s*(内)?\s*不限|类内不限")
_UNLIMITED = re.compile(r"专业(要求)?\s*[:：]?\s*不限|不限专业|专业不限")
_CS_TOKENS = (
    "计算机", "软件工程", "软件技术", "网络工程", "信息安全", "网络空间安全",
    "电子信息", "数据科学", "人工智能", "物联网", "数字媒体技术",
)


def parse_major(text: str | None) -> MajorFlags:
    t = norm(text).replace(" ", "")
    if not t:
        return MajorFlags(False, False, "empty")
    # “计算机类不限”必须排在“不限”判断之前，否则会被误标成专业不限
    if _CLASS_UNLIMITED.search(t):
        return MajorFlags(False, True, "class_unlimited")
    if _UNLIMITED.search(t) or t in {"不限", "无"}:
        return MajorFlags(True, False, "unlimited")
    if any(tok in t for tok in _CS_TOKENS):
        return MajorFlags(False, True, "cs_related")
    return MajorFlags(False, False, "other")


# ---------------------------------------------------------------- 学历


@dataclass(frozen=True)
class DegreeResult:
    degree_ok: bool
    reason: str


_BACHELOR_UP = re.compile(r"(本科|大学本科)\s*(学历)?\s*[（(]?\s*(及以上|以上|或以上)")
_COLLEGE_UP = re.compile(r"(大专|专科)\s*(学历)?\s*[（(]?\s*(及以上|以上|或以上)")
_DEGREE_UNLIMITED = ("学历不限", "不限学历", "学历要求不限")
_GRAD_ONLY = ("仅限硕士", "仅限博士", "仅限研究生", "硕士及以上", "博士及以上", "硕士研究生及以上", "博士研究生")
_ELITE = ("高层次", "人才引进", "博士")


def parse_degree(text: str | None) -> DegreeResult:
    t = norm(text).replace(" ", "")
    if not t:
        return DegreeResult(False, "missing")
    if any(k in t for k in _DEGREE_UNLIMITED):
        return DegreeResult(True, "unlimited")
    if _BACHELOR_UP.search(t):
        return DegreeResult(True, "bachelor_and_above")
    if _COLLEGE_UP.search(t):
        return DegreeResult(True, "college_and_above")
    if any(k in t for k in _GRAD_ONLY):
        return DegreeResult(False, "graduate_only")
    if "本科" in t:
        return DegreeResult(True, "bachelor_mentioned")
    if any(k in t for k in _ELITE):
        return DegreeResult(False, "elite_only")
    if any(k in t for k in ("硕士研究生", "研究生", "硕士", "博士")):
        return DegreeResult(False, "graduate_degree")
    return DegreeResult(False, "unrecognized")


# ---------------------------------------------------------------- 应届


@dataclass(frozen=True)
class FreshResult:
    fresh_grad: bool
    reason: str


_NON_FRESH = ("选聘", "选调", "遴选", "调动", "在职在编", "在编人员", "在编在职")
_FRESH_RE = re.compile(r"应届|高校毕业生|毕业生|\d{4}\s*[届年]\s*毕业|\d{4}\s*[-—~～至]\s*\d{4}\s*届|\d{4}\s*届")


def parse_fresh(text: str | None) -> FreshResult:
    t = norm(text).replace(" ", "")
    if not t:
        return FreshResult(False, "missing")
    for kw in _NON_FRESH:
        if kw in t:
            return FreshResult(False, f"excluded:{kw}")
    if _FRESH_RE.search(t):
        return FreshResult(True, "matched")
    return FreshResult(False, "not_mentioned")


# ---------------------------------------------------------------- 截止日期

_DATE_RE = re.compile(r"(20\d{2})\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})\s*日?")
_RANGE_SEP = re.compile(r"至|到|—|–|~|～|--")


@dataclass(frozen=True)
class DeadlineResult:
    deadline: date | None
    status: str  # deadline | range_end | single | unparsed | empty
    needs_manual_review: bool = False


def _to_date(m: re.Match) -> date | None:
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_deadline(text: str | None) -> DeadlineResult:
    t = norm(text)
    if not t:
        return DeadlineResult(None, "empty", True)
    found = [(m.start(), m.end(), _to_date(m)) for m in _DATE_RE.finditer(t)]
    found = [f for f in found if f[2] is not None]
    if not found:
        return DeadlineResult(None, "unparsed", True)
    if len(found) >= 2:
        first, last = found[0], found[-1]
        between = t[first[1]:last[0]]
        # “报名时间：X 至 Y” → 取区间结束日 Y
        if _RANGE_SEP.search(between) or "报名时间" in t or "起止" in t:
            return DeadlineResult(last[2], "range_end")
    if "截止" in t:
        return DeadlineResult(found[0][2], "deadline")
    return DeadlineResult(found[0][2], "single")


def is_active(deadline: date | None, today: date | None = None) -> tuple[bool, str]:
    """在报判定。无截止日期时按在报处理，但标记 unknown_treated_active 待人工确认。"""
    if deadline is None:
        return True, "unknown_treated_active"
    today = today or date.today()
    return (deadline >= today), ("deadline_future" if deadline >= today else "expired")


# ---------------------------------------------------------------- 去重


_STRIP_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")


def normalize_text(s: str | None) -> str:
    t = unicodedata.normalize("NFKC", str(s or "")).lower()
    return _STRIP_RE.sub("", t)


def make_dedupe_key(unit: str | None, name: str | None, region: str | None = "") -> str:
    """跨来源去重键：单位 + 岗位名 + 地区，归一化后 sha1 前 16 位。"""
    base = "|".join(normalize_text(x) for x in (unit, name, region or ""))
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]

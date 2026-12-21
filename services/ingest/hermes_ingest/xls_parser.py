"""岗位表解析（ING-01）：.xls 实为 HTML 表格的伪装、两行表头、空值。

设计：
  - sniff_format(raw) 内容嗅探：`html_table` / `delimited` / 其它（抛 XlsParseError）；
  - parse_position_table(raw) 返回 [{unit, name, headcount, education_raw, major_raw, target_raw}]；
  - 表头合并：把第 1 行按 colspan 展开，与第 2 行逐列合并（第 2 行非空优先）——处理“资格条件(colspan=3)+学历/专业/其他条件”的两行表头；
  - 列名别名映射（单位/招聘单位/用人单位…）；未知列忽略；空单元格 → headcount=None 或 ''（不崩）。
"""
from __future__ import annotations

import csv
import io
from html.parser import HTMLParser

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "unit": ("单位", "招聘单位", "用人单位", "单位名称"),
    "name": ("岗位", "岗位名称", "招聘岗位", "职位", "职位名称"),
    "headcount": ("人数", "招聘人数", "计划数", "招聘计划"),
    "education_raw": ("学历", "学历要求", "最低学历"),
    "major_raw": ("专业", "专业要求", "专业条件"),
    "target_raw": ("其他条件", "招聘对象", "对象", "其他要求", "备注"),
}


class XlsParseError(ValueError):
    """岗位表无法解析（二进制 xlsx/xls、无表格、表头缺失等）。"""


class _TableCollector(HTMLParser):
    """收集 HTML 中的 <table> 行与单元格（含 colspan），保留空单元格。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[dict]]] = []  # table -> rows -> cells[{text, colspan}]
        self._stack: list[list[list[dict]]] = []
        self._row: list[dict] | None = None
        self._cell: dict | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            self._stack.append([])
        elif tag == "tr" and self._stack:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            try:
                colspan = max(1, int(attrs.get("colspan") or 1))
            except ValueError:
                colspan = 1
            self._cell = {"text": [], "colspan": colspan}
            self._buf = []
        elif tag == "br" and self._cell is not None:
            self._buf.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = "".join(self._buf).strip()
            self._cell["text"] = text
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None and self._stack:
            if self._row:
                self._stack[-1].append(self._row)
            self._row = None
        elif tag == "table" and self._stack:
            self.tables.append(self._stack.pop())

    def handle_data(self, data):
        if self._cell is not None:
            self._buf.append(data)


def sniff_format(raw: bytes | str) -> str:
    if isinstance(raw, bytes):
        if raw[:2] == b"PK":
            raise XlsParseError("看起来是 xlsx（zip）二进制，不在本轮支持范围（仅 HTML 伪装/分隔文本）")
        if raw[:4] == b"\xd0\xcf\x11\xe0":
            raise XlsParseError("真正的 xls 二进制（OLE2），需要 xlrd，本轮不支持")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030", errors="replace")
    else:
        text = raw
    head = text.lstrip()[:200].lower()
    if "<table" in text.lower():
        return "html_table"
    if "\t" in head or "," in head:
        return "delimited"
    raise XlsParseError("无法识别岗位表格式（既不是 HTML 表格也不是分隔文本）")


def _expand_row(row: list[dict]) -> list[str]:
    out: list[str] = []
    for cell in row:
        for _ in range(int(cell.get("colspan") or 1)):
            out.append(cell["text"])
    return out


def _merge_two_header_rows(row0: list[str], row1: list[str]) -> list[str]:
    width = max(len(row0), len(row1))
    merged: list[str] = []
    for i in range(width):
        a = row0[i] if i < len(row0) else ""
        b = row1[i] if i < len(row1) else ""
        merged.append(b.strip() or a.strip())
    return merged


def _looks_two_row_header(header: list[str], next_row: list[str]) -> bool:
    """第一行有重复标签（colspan 展开后的组标题）或第一行缺列但第二行是列名 → 视作两行表头。"""
    non_empty = [h for h in header if h]
    if len(non_empty) != len(set(non_empty)):
        return True
    # 第一行有空位且第二行在对应位置有非空文本（但第二行不能像数据：不能以数字为主）
    filled_empty = sum(1 for i, h in enumerate(header) if not h and i < len(next_row) and next_row[i])
    if filled_empty >= 2 and not any(t.replace(".", "", 1).isdigit() for t in next_row if t):
        return True
    return False


def _canonical_field(header_text: str) -> str | None:
    h = header_text.strip().replace(" ", "")
    for field, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            if h == alias or alias in h:
                return field
    return None


def _records_from_matrix(matrix: list[list[str]]) -> list[dict]:
    rows = [[c.strip() for c in r] for r in matrix if any(c.strip() for c in r)]
    if not rows:
        raise XlsParseError("表格为空")
    if len(rows) >= 2 and _looks_two_row_header(rows[0], rows[1]):
        header = _merge_two_header_rows(rows[0], rows[1])
        data_rows = rows[2:]
    else:
        header = rows[0]
        data_rows = rows[1:]
    fields = [_canonical_field(h) for h in header]
    if "unit" not in fields or "name" not in fields:
        raise XlsParseError(f"表头缺少 单位/岗位 列: {header}")
    out: list[dict] = []
    for r in data_rows:
        rec = {"unit": "", "name": "", "headcount": None, "education_raw": "", "major_raw": "", "target_raw": ""}
        for i, field in enumerate(fields):
            if field is None or i >= len(r):
                continue
            val = r[i].strip()
            if field == "headcount":
                digits = "".join(ch for ch in val if ch.isdigit())
                rec["headcount"] = int(digits) if digits else None
            else:
                rec[field] = val
        if not rec["unit"] and not rec["name"]:
            continue
        out.append(rec)
    for rec in out:
        if not rec["unit"] or not rec["name"]:
            raise XlsParseError(f"数据行缺少 单位/岗位: {rec}")
    return out


def _parse_html_tables(text: str) -> list[list[str]]:
    collector = _TableCollector()
    collector.feed(text)
    collector.close()
    for table in collector.tables:
        try:
            rows = [_expand_row(r) for r in table]
            _records_from_matrix(rows)  # 只挑能解析出岗位字段的表（详情页可能有多张表）
            return rows
        except XlsParseError:
            continue
    raise XlsParseError("HTML 里没有可解析的岗位表（需要含 单位/岗位 表头）")


def parse_position_table(raw: bytes | str) -> list[dict]:
    """解析岗位表（HTML 伪装 / 分隔文本），返回统一字段的 dict 列表。"""
    fmt = sniff_format(raw)
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030", errors="replace")
    else:
        text = raw
    if fmt == "html_table":
        return _records_from_matrix(_parse_html_tables(text))
    # delimited
    sample = text[:2000]
    delim = "\t" if sample.count("\t") >= sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    return _records_from_matrix([row for row in reader])

#!/usr/bin/env python3
"""WH-01 种子数据生成器：用 criteria.py 计算 dedupe_key 与期望口径列，写出 seeds/*.csv。

设计要点：
  - 原始列（education_raw/major_raw/target_raw/deadline_text）是“输入”；
  - expected_criteria.csv 是 criteria.py 对同一批输入算出的“期望输出”，dbt singular test 拿它和 SQL 结果逐列比对（交叉断言）；
  - 重复岗位 P13（单位带空格）与 P01 归一后同 dedupe_key，用于验证 dbt 去重（期望表只列保留的 P01）。

用法：D:/python/python.exe services/warehouse/seeds/build_seeds.py
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
WAREHOUSE_ROOT = HERE.parent
ROOT = WAREHOUSE_ROOT.parents[1]
sys.path.insert(0, str(WAREHOUSE_ROOT))

from hermes_warehouse.criteria import (  # noqa: E402
    is_active,
    make_dedupe_key,
    parse_deadline,
    parse_degree,
    parse_fresh,
    parse_major,
)

AS_OF = date(2026, 12, 20)

ANNOUNCEMENTS = [
    # url, source, source_id, region, title, publish_date, deadline_text, headcount, first_seen, last_seen
    ("https://www.qgsydw.com/notice/2027-hn-001.html", "qgsydw", "N001", "湖南", "2027年株洲市事业单位公开招聘公告", "2026-11-20",
     "报名时间：2026年11月1日至2026年12月31日", 6, "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("https://www.qgsydw.com/notice/2027-hn-002.html", "qgsydw", "N002", "湖南", "茶陵县2027年公开选调公告", "2026-11-01",
     "报名截止时间：2026-11-15", 2, "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("https://www.qgsydw.com/notice/2027-jx-003.html", "qgsydw", "N003", "江西", "2027年江西省高层次人才引进公告", "2026-12-05",
     "详见公告", 1, "2026-12-10T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("https://hermes.example.org/beisen/2027-hn-004", "beisen", "N004", "湖南", "湖南省属单位2027年招聘（第一批）", "2026-12-10",
     "报名时间：2026-12-15至2026-12-25", 4, "2026-12-10T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("https://offline.example.org/2027-gd-005", "offline", "N005", "广东", "广东省属单位选聘公告（在职）", "2026-11-05",
     "报名时间：2026年11月1日—2026年11月7日", 1, "2026-11-06T08:00:00+00:00", "2026-11-08T08:00:00+00:00"),
]

# uid, url(简称), source, region, unit, name, headcount, education_raw, major_raw, target_raw, first_seen, last_seen
POSITIONS = [
    ("P01", "A1", "qgsydw", "湖南", "株洲市财政局", "综合管理岗", 1, "本科及以上", "专业不限", "应届毕业生", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P02", "A1", "qgsydw", "湖南", "株洲市大数据中心", "信息技术岗", 2, "大学本科及以上", "计算机类不限", "2027届毕业生", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P03", "A1", "qgsydw", "湖南", "株洲市发改委", "项目管理岗", 1, "本科及以上", "类内不限", "不限", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P04", "A1", "qgsydw", "湖南", "株洲市卫健委", "财务岗", 1, "硕士研究生及以上", "会计学、财务管理", "社会人员", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P05", "A1", "qgsydw", "湖南", "株洲市农科所", "研究员岗", 1, "高层次人才引进（博士）", "计算机类（含计算机科学与技术、软件工程）", "不限", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P06", "A1", "qgsydw", "湖南", "株洲市人社局", "综合岗A", 1, "大专及以上", "计算机", "应届毕业生", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P07", "A2", "qgsydw", "湖南", "茶陵县发改局", "综合管理岗", 1, "学历不限", "专业不限", "公开选调", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P08", "A2", "qgsydw", "湖南", "茶陵县财政局", "文秘岗", 1, "本科及以上", "", "公开遴选", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P09", "A3", "qgsydw", "江西", "江西省科学院", "技术岗", 1, "本科或以上", "计算机类不限", "在职在编人员 调动", "2026-12-10T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P10", "A3", "qgsydw", "江西", "江西省信息中心", "研发岗", 1, "本科及以上", "软件工程", "2025—2027届毕业生", "2026-12-16T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P11", "A4", "beisen", "湖南", "湖南省高速公路集团", "管培生", 2, "本科及以上", "专业不限", "应届毕业生", "2026-12-15T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P12", "A4", "beisen", "湖南", "湖南省财政厅", "预算岗", 1, "本科及以上", "会计学", "应届毕业生", "2026-12-18T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P13", "A4", "beisen", "湖南", "株洲市 财政局", "综合管理岗", 1, "本科及以上", "专业不限", "应届毕业生", "2026-12-10T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P14", "A5", "offline", "广东", "广东省某局", "综合岗", 1, "本科及以上", "计算机类不限", "选聘 在职在编", "2026-11-06T08:00:00+00:00", "2026-11-08T08:00:00+00:00"),
    ("P15", "A1", "qgsydw", "湖南", "株洲市教育局", "教师岗", 1, "本科及以上", "汉语言文学", "应届毕业生", "2026-12-01T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
    ("P16", "A3", "qgsydw", "江西", "江西省测绘院", "测绘岗", 1, "专科", "测绘工程", "不限", "2026-12-10T08:00:00+00:00", "2026-12-20T08:00:00+00:00"),
]

DEAD_LETTERS = [("qgsydw", 0), ("beisen", 1), ("offline", 0)]


def write_csv(path: Path, header: list[str], rows: list[tuple]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def main() -> int:
    ann_by_key = {}
    ann_rows = []
    for i, a in enumerate(ANNOUNCEMENTS, 1):
        ann_by_key[f"A{i}"] = a
        ann_rows.append(a)
    write_csv(
        HERE / "raw_announcements.csv",
        ["url", "source", "source_id", "region", "title", "publish_date", "deadline_text", "headcount", "first_seen", "last_seen"],
        ann_rows,
    )

    pos_rows = []
    expected_rows = []
    seen: dict[str, tuple] = {}
    for (uid, akey, source, region, unit, name, headcount, edu, major, target, fs, ls) in POSITIONS:
        ann = ann_by_key[akey]
        url = ann[0]
        dkey = make_dedupe_key(unit, name, region)
        pos_rows.append((uid, url, source, region, unit, name, headcount, edu, major, target, dkey, fs, ls))
        # 去重：同 dedupe_key 只保留 first_seen 最早的一条（与 dbt row_number 规则一致）
        if dkey in seen:
            prev_uid, prev_fs = seen[dkey]
            if fs < prev_fs:
                seen[dkey] = (uid, fs)
            continue
        seen[dkey] = (uid, fs)

    # expected：按去重后的保留行，用 criteria 算期望
    kept_uid = {u for u, _ in seen.values()}
    for row in POSITIONS:
        uid, akey = row[0], row[1]
        edu, major, target = row[7], row[8], row[9]
        if uid not in kept_uid:
            continue
        ann = ann_by_key[akey]
        deadline_res = parse_deadline(ann[6])
        active, _reason = is_active(deadline_res.deadline, AS_OF)
        mj = parse_major(major)
        dg = parse_degree(edu)
        fr = parse_fresh(target or ann[4])
        expected_rows.append((
            uid, mj.major_unlimited, mj.major_cs, dg.degree_ok, fr.fresh_grad,
            deadline_res.deadline.isoformat() if deadline_res.deadline else "",
            active,
        ))

    write_csv(
        HERE / "raw_positions.csv",
        ["position_uid", "announcement_url", "source", "region", "unit", "name", "headcount", "education_raw",
         "major_raw", "target_raw", "dedupe_key", "first_seen", "last_seen"],
        pos_rows,
    )
    write_csv(
        HERE / "expected_criteria.csv",
        ["position_uid", "expect_major_unlimited", "expect_major_cs", "expect_degree_ok", "expect_fresh_ok",
         "expect_deadline", "expect_is_active"],
        expected_rows,
    )
    write_csv(HERE / "dead_letters_snapshot.csv", ["source", "dead_letter_open"], DEAD_LETTERS)

    print(f"seeds written: announcements={len(ann_rows)} positions={len(pos_rows)} "
          f"expected={len(expected_rows)} (deduped {len(pos_rows) - len(expected_rows)}) dead_letters={len(DEAD_LETTERS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

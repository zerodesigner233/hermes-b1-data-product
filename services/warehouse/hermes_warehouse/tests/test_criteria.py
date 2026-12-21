"""B1 口径回归用例（对应 B1 计划第 7 节清单，这里落成可执行断言）。"""
from __future__ import annotations

import unittest
from datetime import date

from hermes_warehouse.criteria import (
    is_active,
    make_dedupe_key,
    parse_deadline,
    parse_degree,
    parse_fresh,
    parse_major,
)


class MajorCriteriaTest(unittest.TestCase):
    def test_profession_unlimited_true(self):
        for text in ("专业不限", "不限专业", "专业要求：不限"):
            f = parse_major(text)
            self.assertTrue(f.major_unlimited, text)
            self.assertEqual(f.reason, "unlimited")

    def test_class_unlimited_is_not_profession_unlimited(self):
        # 核心坑位：“计算机类不限”不得标成专业不限
        f = parse_major("计算机类不限")
        self.assertFalse(f.major_unlimited)
        self.assertTrue(f.major_cs)
        self.assertEqual(f.reason, "class_unlimited")

    def test_lei_nei_buxian(self):
        f = parse_major("类内不限")
        self.assertFalse(f.major_unlimited)
        self.assertTrue(f.major_cs)

    def test_cs_enumerated(self):
        f = parse_major("计算机类（含计算机科学与技术、软件工程、网络工程）")
        self.assertFalse(f.major_unlimited)
        self.assertTrue(f.major_cs)
        self.assertEqual(f.reason, "cs_related")

    def test_other_major(self):
        f = parse_major("会计学、财务管理")
        self.assertFalse(f.major_unlimited)
        self.assertFalse(f.major_cs)
        self.assertEqual(f.reason, "other")

    def test_empty_major(self):
        self.assertEqual(parse_major(None).reason, "empty")
        self.assertEqual(parse_major("  ").reason, "empty")


class DegreeCriteriaTest(unittest.TestCase):
    def test_bachelor_and_above(self):
        for text in ("本科及以上", "大学本科及以上学历", "本科以上"):
            self.assertTrue(parse_degree(text).degree_ok, text)

    def test_college_and_above_includes_bachelor(self):
        self.assertTrue(parse_degree("大专及以上").degree_ok)

    def test_graduate_only_false(self):
        self.assertFalse(parse_degree("硕士研究生及以上").degree_ok)
        self.assertFalse(parse_degree("仅限博士").degree_ok)

    def test_elite_without_bachelor_false(self):
        r = parse_degree("高层次人才引进（博士）")
        self.assertFalse(r.degree_ok)
        self.assertEqual(r.reason, "elite_only")

    def test_degree_unlimited(self):
        self.assertTrue(parse_degree("学历不限").degree_ok)

    def test_missing_degree(self):
        self.assertEqual(parse_degree("").reason, "missing")


class FreshCriteriaTest(unittest.TestCase):
    def test_xuanpin_xuandiao_not_fresh(self):
        for kw in ("选聘", "选调", "遴选", "调动"):
            r = parse_fresh(f"面向在职在编人员{kw}公告")
            self.assertFalse(r.fresh_grad, kw)
            self.assertTrue(r.reason.startswith("excluded:"), kw)

    def test_fresh_grad_true(self):
        for text in ("应届毕业生", "高校毕业生", "2025-2027届毕业生", "2026届", "择业期内毕业生"):
            self.assertTrue(parse_fresh(text).fresh_grad, text)

    def test_not_mentioned(self):
        self.assertFalse(parse_fresh("社会人员").fresh_grad)


class DeadlineTest(unittest.TestCase):
    def test_range_takes_end(self):
        r = parse_deadline("报名时间：2026年11月1日至2026年11月7日")
        self.assertEqual(r.deadline, date(2026, 11, 7))
        self.assertEqual(r.status, "range_end")

    def test_explicit_deadline(self):
        r = parse_deadline("报名截止时间：2026-11-07")
        self.assertEqual(r.deadline, date(2026, 11, 7))
        self.assertEqual(r.status, "deadline")

    def test_unparsable_marks_manual_review(self):
        r = parse_deadline("详见公告")
        self.assertIsNone(r.deadline)
        self.assertEqual(r.status, "unparsed")
        self.assertTrue(r.needs_manual_review)

    def test_invalid_date_is_unparsed(self):
        r = parse_deadline("2026年13月40日")
        self.assertIsNone(r.deadline)
        self.assertEqual(r.status, "unparsed")

    def test_active_logic(self):
        today = date(2026, 11, 20)
        self.assertEqual(is_active(date(2026, 11, 29), today), (True, "deadline_future"))
        self.assertEqual(is_active(date(2026, 11, 29), date(2026, 11, 30)), (False, "expired"))
        # 无截止日期：默认在报，但带 unknown 标记待人工确认
        self.assertEqual(is_active(None, today), (True, "unknown_treated_active"))


class DedupeTest(unittest.TestCase):
    def test_same_job_normalized_same_key(self):
        a = make_dedupe_key("茶陵县财政局", "综合管理岗", "湖南")
        b = make_dedupe_key(" 茶陵县财政局 ", "综合管理岗（1人）".replace("（1人）", ""), "湖南")
        c = make_dedupe_key("茶陵县财政局", "综合管理岗", "湖南")
        self.assertEqual(a, b)
        self.assertEqual(len(c), 16)

    def test_fullwidth_and_space_insensitive(self):
        self.assertEqual(
            make_dedupe_key("株洲市 教育局", "信息技术岗", "湖南"),
            make_dedupe_key("株洲市教育局", "信息技术岗", "湖南"),
        )

    def test_different_job_different_key(self):
        self.assertNotEqual(
            make_dedupe_key("茶陵县财政局", "综合管理岗", "湖南"),
            make_dedupe_key("茶陵县财政局", "财务管理岗", "湖南"),
        )
        self.assertNotEqual(
            make_dedupe_key("茶陵县财政局", "综合管理岗", "湖南"),
            make_dedupe_key("茶陵县财政局", "综合管理岗", "江西"),
        )


# ===================== WH-02 增补：边界与回归用例（≥30 条新断言） =====================


class MajorEdgeCaseTest(unittest.TestCase):
    def test_fullwidth_colon_and_whitespace(self):
        for text in ("专业要求：不限", " 专业不限 ", "专业要求:不限"):
            self.assertTrue(parse_major(text).major_unlimited, text)

    def test_plain_bu_xian_and_wu(self):
        self.assertTrue(parse_major("不限").major_unlimited)
        self.assertTrue(parse_major("无").major_unlimited)

    def test_class_names_with_buxian(self):
        f = parse_major("电子信息类不限")
        self.assertFalse(f.major_unlimited)
        self.assertTrue(f.major_cs)
        self.assertEqual(f.reason, "class_unlimited")

    def test_plain_class_and_enumerated_cs(self):
        self.assertTrue(parse_major("计算机类").major_cs)
        self.assertTrue(parse_major("计算机科学与技术、软件工程").major_cs)
        self.assertEqual(parse_major("软件工程").reason, "cs_related")

    def test_none_and_whitespace_empty(self):
        self.assertEqual(parse_major(None).reason, "empty")
        self.assertEqual(parse_major("   ").reason, "empty")

    def test_other_majors_not_cs(self):
        for text in ("汉语言文学", "法学类", "经济管理"):
            f = parse_major(text)
            self.assertFalse(f.major_cs, text)
            self.assertFalse(f.major_unlimited, text)


class DegreeEdgeCaseTest(unittest.TestCase):
    def test_or_above_variants(self):
        for text in ("本科或以上", "大学本科以上", "本科及以上学历（含应届）"):
            self.assertTrue(parse_degree(text).degree_ok, text)

    def test_bachelor_mentioned_without_above(self):
        self.assertTrue(parse_degree("本科学历").degree_ok)

    def test_master_and_doctor_only_false(self):
        for text in ("硕士及以上", "博士研究生", "研究生及以上"):
            self.assertFalse(parse_degree(text).degree_ok, text)

    def test_zhuanke_bare_unrecognized(self):
        self.assertFalse(parse_degree("专科").degree_ok)

    def test_empty_and_whitespace_missing(self):
        self.assertEqual(parse_degree("   ").reason, "missing")


class FreshEdgeCaseTest(unittest.TestCase):
    def test_graduation_year_ranges(self):
        for text in ("面向2026届高校毕业生", "2025—2027届", "2025年至2027届毕业生"):
            self.assertTrue(parse_fresh(text).fresh_grad, text)

    def test_selection_keywords_win_over_fresh_words(self):
        r = parse_fresh("选聘优秀高校毕业生")
        self.assertFalse(r.fresh_grad)
        self.assertEqual(r.reason, "excluded:选聘")
        self.assertFalse(parse_fresh("公开遴选公告").fresh_grad)
        self.assertFalse(parse_fresh("面向在职在编人员").fresh_grad)

    def test_not_mentioned(self):
        self.assertEqual(parse_fresh("不限").reason, "not_mentioned")


class DeadlineEdgeCaseTest(unittest.TestCase):
    def test_em_dash_and_dot_formats(self):
        r = parse_deadline("2026年11月1日—2026年11月7日")
        self.assertEqual(r.deadline, date(2026, 11, 7))
        self.assertEqual(r.status, "range_end")
        r2 = parse_deadline("报名时间：2026.11.1至2026.11.7")
        self.assertEqual(r2.deadline, date(2026, 11, 7))

    def test_slash_deadline_format(self):
        r = parse_deadline("报名截止时间：2026/11/07")
        self.assertEqual(r.deadline, date(2026, 11, 7))
        self.assertEqual(r.status, "deadline")

    def test_single_date_without_keyword(self):
        r = parse_deadline("2026-11-07")
        self.assertEqual(r.deadline, date(2026, 11, 7))
        self.assertEqual(r.status, "single")

    def test_empty_text_needs_manual_review(self):
        r = parse_deadline("  ")
        self.assertEqual(r.status, "empty")
        self.assertIsNone(r.deadline)
        self.assertTrue(r.needs_manual_review)

    def test_active_boundary_today_is_active(self):
        self.assertEqual(is_active(date(2026, 12, 20), date(2026, 12, 20)), (True, "deadline_future"))


class DedupeEdgeCaseTest(unittest.TestCase):
    def test_ideographic_space_and_case_insensitive(self):
        self.assertEqual(
            make_dedupe_key("茶陵县　财政局", "综合管理岗", "湖南"),
            make_dedupe_key("茶陵县财政局", "综合管理岗", "湖南"),
        )
        self.assertEqual(
            make_dedupe_key("Acme Audio", "Reverb X", "湖南"),
            make_dedupe_key("acme audio", "reverbx", "湖南"),
        )

    def test_key_shape(self):
        key = make_dedupe_key("单位", "岗位", "湖南")
        self.assertEqual(len(key), 16)
        self.assertRegex(key, r"^[0-9a-f]{16}$")

    def test_unit_and_region_change_key(self):
        base = make_dedupe_key("茶陵县财政局", "综合管理岗", "湖南")
        self.assertNotEqual(base, make_dedupe_key("炎陵县财政局", "综合管理岗", "湖南"))
        self.assertNotEqual(base, make_dedupe_key("茶陵县财政局", "综合管理岗", ""))


if __name__ == "__main__":
    unittest.main()

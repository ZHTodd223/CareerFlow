"""岗位匹配 L1 的测试：确定性硬条件筛选与用户偏好判定。

所有岗位、简历、公司、邮箱域名均为合成数据（``example.invalid``），不含任何真实信息。
测试只验证纯函数与编排，不调用模型、不联网、不读数据库。
"""
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from career.jobs.models import Job, JobFreshness, JobStatus, RecruitType
from career.matching.criteria import (
    build_gaps,
    city_matches,
    evaluate_criteria,
    evaluate_preferences,
    is_hard_pass,
    job_title_matches,
)
from career.matching.models import (
    CriterionKind,
    MatchVerdict,
    PreferenceKind,
)
from career.matching.service import MatchingService, deduplicate_jobs
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ResumeProfile,
)

# 参照日固定，保证判定可复现。
AS_OF = date(2026, 12, 16)
CONFIRMED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def make_resume(
    *,
    target_cities: list[str] | None = None,
    target_roles: list[str] | None = None,
    grade: str = "",
) -> ConfirmedResume:
    """构造合成简历；默认不含学历、届次、招聘类型偏好。"""
    return ConfirmedResume(
        profile=ResumeProfile(
            grade=EvidenceFact(value=grade, evidence=f"年级：{grade}" if grade else "")
        ),
        preferences=JobPreferences(
            target_cities=target_cities or [],
            target_roles=target_roles or [],
        ),
        confirmed_at=CONFIRMED_AT,
    )


def make_job(**overrides: object) -> Job:
    """构造合成岗位；未指定的字段保持模型默认值。"""
    data: dict[str, object] = {
        "source": "manual",
        "source_job_id": "synthetic-1",
        "title": "Java 后端开发实习生",
        "company": "合成示例科技",
    }
    data.update(overrides)
    return Job(**data)


def verdict_of(criteria: list, kind: CriterionKind) -> MatchVerdict | None:
    """取出某一维度的判定；该维度未产生结果时返回 None。"""
    for item in criteria:
        if item.kind is kind:
            return item.verdict
    return None


class StatusCriterionTests(unittest.TestCase):
    """岗位状态：只有来源明确标注关闭/过期才判 fail。"""

    def test_closed_status_fails(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(status=JobStatus.CLOSED), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.STATUS), MatchVerdict.FAIL)

    def test_expired_status_fails(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(status=JobStatus.EXPIRED), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.STATUS), MatchVerdict.FAIL)

    def test_listed_status_produces_no_criterion(self):
        """listed 只表示来源未标关闭，不代表仍在招，不能判 pass。"""
        criteria = evaluate_criteria(
            make_resume(), make_job(status=JobStatus.LISTED), as_of=AS_OF
        )
        self.assertIsNone(verdict_of(criteria, CriterionKind.STATUS))

    def test_unknown_status_produces_no_criterion(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(status=JobStatus.UNKNOWN), as_of=AS_OF
        )
        self.assertIsNone(verdict_of(criteria, CriterionKind.STATUS))

    def test_stale_freshness_does_not_fail(self):
        """数据时效旧不等于岗位已关，不得判 fail。"""
        criteria = evaluate_criteria(
            make_resume(),
            make_job(status=JobStatus.LISTED, freshness=JobFreshness.STALE),
            as_of=AS_OF,
        )
        self.assertIsNone(verdict_of(criteria, CriterionKind.STATUS))


class RecruitTypeCriterionTests(unittest.TestCase):
    """招聘类型：岗位已标注，但简历侧无对应偏好，只能给 unknown。"""

    def test_declared_type_is_unknown(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(recruit_types=[RecruitType.INTERN]), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.RECRUIT_TYPE), MatchVerdict.UNKNOWN)

    def test_undeclared_type_produces_no_criterion(self):
        criteria = evaluate_criteria(make_resume(), make_job(), as_of=AS_OF)
        self.assertIsNone(verdict_of(criteria, CriterionKind.RECRUIT_TYPE))

    def test_multiple_types_are_listed_in_requirement(self):
        criteria = evaluate_criteria(
            make_resume(),
            make_job(recruit_types=[RecruitType.INTERN, RecruitType.CAMPUS]),
            as_of=AS_OF,
        )
        item = next(c for c in criteria if c.kind is CriterionKind.RECRUIT_TYPE)
        self.assertIn("intern", item.requirement)
        self.assertIn("campus", item.requirement)


class DegreeCriterionTests(unittest.TestCase):
    """学历：简历模型无学历字段，岗位已标注时只能给 unknown。"""

    def test_declared_degree_is_unknown(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(degree_min="本科"), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.DEGREE), MatchVerdict.UNKNOWN)

    def test_missing_degree_produces_no_criterion(self):
        criteria = evaluate_criteria(make_resume(), make_job(), as_of=AS_OF)
        self.assertIsNone(verdict_of(criteria, CriterionKind.DEGREE))

    def test_reason_mentions_missing_resume_field(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(degree_min="硕士"), as_of=AS_OF
        )
        item = next(c for c in criteria if c.kind is CriterionKind.DEGREE)
        self.assertIn("硕士", item.reason)
        self.assertIn("简历未提供学历", item.reason)


class GradYearCriterionTests(unittest.TestCase):
    """毕业届次：岗位给年份，简历只有年级，二者不能互相推断。"""

    def test_declared_grad_year_is_unknown(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(grad_year=2027), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.GRAD_YEAR), MatchVerdict.UNKNOWN)

    def test_missing_grad_year_produces_no_criterion(self):
        criteria = evaluate_criteria(make_resume(), make_job(), as_of=AS_OF)
        self.assertIsNone(verdict_of(criteria, CriterionKind.GRAD_YEAR))

    def test_grade_does_not_infer_grad_year(self):
        """简历写了"大三"也不能推断届次，必须仍是 unknown。"""
        criteria = evaluate_criteria(
            make_resume(grade="大三"), make_job(grad_year=2027), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.GRAD_YEAR), MatchVerdict.UNKNOWN)


class DeadlineCriterionTests(unittest.TestCase):
    """截止日期：唯一能由现有数据确定判 pass/fail 的硬性资格维度。"""

    def test_past_deadline_fails(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=date(2026, 12, 10)), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.DEADLINE), MatchVerdict.FAIL)

    def test_deadline_today_passes(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=AS_OF), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.DEADLINE), MatchVerdict.PASS)

    def test_future_deadline_passes(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=date(2026, 12, 31)), as_of=AS_OF
        )
        self.assertIs(verdict_of(criteria, CriterionKind.DEADLINE), MatchVerdict.PASS)

    def test_missing_deadline_produces_no_criterion(self):
        """没有截止日期不等于长期有效，不产生判定而不是伪造 pass。"""
        criteria = evaluate_criteria(make_resume(), make_job(), as_of=AS_OF)
        self.assertIsNone(verdict_of(criteria, CriterionKind.DEADLINE))

    def test_fail_reason_carries_both_dates(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=date(2026, 12, 10)), as_of=AS_OF
        )
        item = next(c for c in criteria if c.kind is CriterionKind.DEADLINE)
        self.assertIn("2026-12-10", item.reason)
        self.assertIn("2026-12-16", item.reason)


class CityMatchTests(unittest.TestCase):
    """城市匹配：只做空白与明确后缀规范化后精确相等，不做简称或地理推断。"""

    def test_identical_city_matches(self):
        self.assertTrue(city_matches("杭州", "杭州"))

    def test_municipality_suffix_is_normalized(self):
        """「杭州」与「杭州市」是同一城市的两种写法。"""
        self.assertTrue(city_matches("杭州", "杭州市"))
        self.assertTrue(city_matches("杭州市", "杭州"))

    def test_whitespace_is_ignored(self):
        self.assertTrue(city_matches(" 杭州 ", "杭州市"))

    def test_single_character_abbreviation_does_not_match(self):
        """「杭」是简称，不是写法差异；不做简称猜测。"""
        self.assertFalse(city_matches("杭", "杭州"))

    def test_district_is_not_the_city(self):
        """「杭州西湖区」不等于「杭州」，不做行政区划推断。"""
        self.assertFalse(city_matches("杭州", "杭州西湖区"))
        self.assertFalse(city_matches("杭州西湖区", "杭州"))

    def test_different_cities_do_not_match(self):
        self.assertFalse(city_matches("杭州", "成都"))

    def test_empty_values_do_not_match(self):
        self.assertFalse(city_matches("", "杭州"))
        self.assertFalse(city_matches("杭州", ""))
        self.assertFalse(city_matches("", ""))

    def test_suffix_only_is_not_stripped_to_empty(self):
        """只有后缀的输入不能被归一成空串后与空串相等。"""
        self.assertFalse(city_matches("市", "杭州市"))

    def test_prefix_containment_does_not_match(self):
        """子串包含不是城市匹配依据：「京」不应匹配「北京」。"""
        self.assertFalse(city_matches("京", "北京"))


class JobTitleMatchTests(unittest.TestCase):
    """岗位名称匹配：当前只做去空白后的字面精确匹配。"""

    def test_identical_title_matches(self):
        self.assertTrue(job_title_matches("Java 后端开发实习生", "Java 后端开发实习生"))

    def test_inner_whitespace_is_ignored(self):
        self.assertTrue(job_title_matches("Java后端开发实习生", "Java 后端开发实习生"))

    def test_partial_role_does_not_match(self):
        """局限：「后端开发」不会匹配「Java 后端开发实习生」，偏保守。"""
        self.assertFalse(job_title_matches("后端开发", "Java 后端开发实习生"))

    def test_superset_title_does_not_match(self):
        """局限：更长的目标岗位也不会匹配更短的岗位名称。"""
        self.assertFalse(
            job_title_matches("Java 后端开发工程师", "Java 后端开发实习生")
        )

    def test_empty_values_do_not_match(self):
        self.assertFalse(job_title_matches("", "Java 后端开发实习生"))
        self.assertFalse(job_title_matches("Java 后端开发实习生", ""))


class PreferenceTests(unittest.TestCase):
    """用户偏好：不产生 fail，只记录不一致。"""

    def test_matching_city_produces_no_mismatch(self):
        resume = make_resume(target_cities=["杭州"])
        mismatches = evaluate_preferences(resume, make_job(cities=["杭州"]))
        self.assertEqual(mismatches, [])

    def test_mismatched_city_produces_one_entry(self):
        resume = make_resume(target_cities=["杭州"])
        mismatches = evaluate_preferences(resume, make_job(cities=["成都"]))
        self.assertEqual(len(mismatches), 1)
        self.assertIs(mismatches[0].kind, PreferenceKind.CITY)
        self.assertEqual(mismatches[0].preference, "杭州")
        self.assertEqual(mismatches[0].actual, "成都")

    def test_city_suffix_variation_is_not_a_mismatch(self):
        """"杭州"与"杭州市"是写法差异，不应当成不符。"""
        resume = make_resume(target_cities=["杭州"])
        mismatches = evaluate_preferences(resume, make_job(cities=["杭州市"]))
        self.assertEqual(mismatches, [])

    def test_city_abbreviation_is_a_mismatch(self):
        """「杭」不是「杭州」的合法写法，应如实报出不符。"""
        resume = make_resume(target_cities=["杭"])
        mismatches = evaluate_preferences(resume, make_job(cities=["杭州"]))
        self.assertEqual(len(mismatches), 1)
        self.assertIs(mismatches[0].kind, PreferenceKind.CITY)

    def test_any_city_overlap_is_enough(self):
        resume = make_resume(target_cities=["杭州", "上海"])
        mismatches = evaluate_preferences(resume, make_job(cities=["上海", "北京"]))
        self.assertEqual(mismatches, [])

    def test_empty_preference_produces_no_mismatch(self):
        """用户没表达意向不等于不符。"""
        mismatches = evaluate_preferences(make_resume(), make_job(cities=["成都"]))
        self.assertEqual(mismatches, [])

    def test_empty_job_city_produces_no_mismatch(self):
        resume = make_resume(target_cities=["杭州"])
        mismatches = evaluate_preferences(resume, make_job(cities=[]))
        self.assertEqual(mismatches, [])

    def test_matching_role_produces_no_mismatch(self):
        resume = make_resume(target_roles=["Java 后端开发实习生"])
        mismatches = evaluate_preferences(resume, make_job())
        self.assertEqual(mismatches, [])

    def test_mismatched_role_produces_one_entry(self):
        resume = make_resume(target_roles=["算法工程师"])
        mismatches = evaluate_preferences(resume, make_job())
        self.assertEqual(len(mismatches), 1)
        self.assertIs(mismatches[0].kind, PreferenceKind.TARGET_ROLE)
        self.assertEqual(mismatches[0].actual, "Java 后端开发实习生")

    def test_preference_mismatch_never_becomes_fail(self):
        """偏好不符不能产生任何 fail 判定。"""
        resume = make_resume(target_cities=["杭州"], target_roles=["算法工程师"])
        job = make_job(cities=["成都"], deadline=date(2026, 12, 31))
        criteria = evaluate_criteria(resume, job, as_of=AS_OF)
        mismatches = evaluate_preferences(resume, job)
        self.assertEqual(len(mismatches), 2)
        self.assertTrue(all(c.verdict is not MatchVerdict.FAIL for c in criteria))


class HardPassTests(unittest.TestCase):
    """hard_pass 只由 criteria 决定。"""

    def test_fail_makes_hard_pass_false(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=date(2026, 12, 10)), as_of=AS_OF
        )
        self.assertFalse(is_hard_pass(criteria))

    def test_all_unknown_is_hard_pass_true(self):
        """只有 unknown 时 hard_pass 为 True，但语义是"未发现明确不符合"。"""
        criteria = evaluate_criteria(
            make_resume(),
            make_job(degree_min="本科", grad_year=2027),
            as_of=AS_OF,
        )
        self.assertTrue(all(c.verdict is MatchVerdict.UNKNOWN for c in criteria))
        self.assertTrue(is_hard_pass(criteria))

    def test_no_criteria_is_hard_pass_true(self):
        self.assertTrue(is_hard_pass([]))

    def test_preference_mismatch_does_not_affect_hard_pass(self):
        resume = make_resume(target_cities=["杭州"])
        job = make_job(cities=["成都"], deadline=date(2026, 12, 31))
        criteria = evaluate_criteria(resume, job, as_of=AS_OF)
        self.assertTrue(is_hard_pass(criteria))
        self.assertEqual(len(evaluate_preferences(resume, job)), 1)


class GapsTests(unittest.TestCase):
    """gaps 必须区分"明确不符合"与"待确认"。"""

    def test_fail_and_unknown_have_different_labels(self):
        criteria = evaluate_criteria(
            make_resume(),
            make_job(degree_min="本科", deadline=date(2026, 12, 10)),
            as_of=AS_OF,
        )
        gaps = build_gaps(criteria)
        self.assertTrue(any(g.startswith("[明确不符合]") for g in gaps))
        self.assertTrue(any(g.startswith("[待确认]") for g in gaps))

    def test_pass_items_are_not_gaps(self):
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=date(2026, 12, 31)), as_of=AS_OF
        )
        self.assertEqual(build_gaps(criteria), [])


class FreshnessHintTests(unittest.TestCase):
    """数据时效提示：只提示核实，不改变硬条件判定。"""

    def test_stale_freshness_adds_hint(self):
        job = make_job(freshness=JobFreshness.STALE, deadline=date(2026, 12, 31))
        gaps = build_gaps(evaluate_criteria(make_resume(), job, as_of=AS_OF), job)
        hints = [g for g in gaps if g.startswith("[数据时效]")]
        self.assertEqual(len(hints), 1)
        self.assertIn("招聘信息可能已过期", hints[0])
        self.assertIn("核实", hints[0])

    def test_not_seen_freshness_adds_hint(self):
        job = make_job(freshness=JobFreshness.NOT_SEEN, deadline=date(2026, 12, 31))
        gaps = build_gaps(evaluate_criteria(make_resume(), job, as_of=AS_OF), job)
        hints = [g for g in gaps if g.startswith("[数据时效]")]
        self.assertEqual(len(hints), 1)
        self.assertIn("未重现", hints[0])

    def test_recent_freshness_adds_no_hint(self):
        job = make_job(freshness=JobFreshness.RECENT, deadline=date(2026, 12, 31))
        gaps = build_gaps(evaluate_criteria(make_resume(), job, as_of=AS_OF), job)
        self.assertEqual([g for g in gaps if g.startswith("[数据时效]")], [])

    def test_unknown_freshness_adds_no_hint(self):
        job = make_job(freshness=JobFreshness.UNKNOWN, deadline=date(2026, 12, 31))
        gaps = build_gaps(evaluate_criteria(make_resume(), job, as_of=AS_OF), job)
        self.assertEqual([g for g in gaps if g.startswith("[数据时效]")], [])

    def test_stale_does_not_change_hard_pass(self):
        """数据旧不等于岗位已关闭，hard_pass 必须仍为 True。"""
        job = make_job(
            freshness=JobFreshness.STALE, status=JobStatus.LISTED, deadline=date(2026, 12, 31)
        )
        criteria = evaluate_criteria(make_resume(), job, as_of=AS_OF)
        self.assertTrue(is_hard_pass(criteria))

    def test_stale_does_not_create_fail_criterion(self):
        job = make_job(freshness=JobFreshness.STALE, status=JobStatus.LISTED)
        criteria = evaluate_criteria(make_resume(), job, as_of=AS_OF)
        self.assertTrue(all(c.verdict is not MatchVerdict.FAIL for c in criteria))

    def test_stale_hint_does_not_claim_job_is_closed(self):
        """提示只要求核实，不得断言岗位已关闭或已过期。"""
        job = make_job(freshness=JobFreshness.STALE, deadline=date(2026, 12, 31))
        gaps = build_gaps(evaluate_criteria(make_resume(), job, as_of=AS_OF), job)
        hint = next(g for g in gaps if g.startswith("[数据时效]"))
        self.assertNotIn("已关闭", hint)
        self.assertIn("可能已过期", hint)
        self.assertNotIn("岗位已过期", hint)
        self.assertIn("核实", hint)

    def test_hint_appears_after_criterion_gaps(self):
        """时效提示排在硬条件差距之后，不与"明确不符合"混淆。"""
        job = make_job(
            freshness=JobFreshness.STALE,
            deadline=date(2026, 12, 10),
        )
        gaps = build_gaps(evaluate_criteria(make_resume(), job, as_of=AS_OF), job)
        self.assertTrue(gaps[0].startswith("[明确不符合]"))
        self.assertTrue(gaps[-1].startswith("[数据时效]"))

    def test_no_job_means_no_hint(self):
        """不传 job 时保持原有行为，不产生时效提示。"""
        criteria = evaluate_criteria(
            make_resume(), make_job(deadline=date(2026, 12, 31)), as_of=AS_OF
        )
        self.assertEqual(build_gaps(criteria), [])

    def test_service_surfaces_freshness_hint(self):
        """编排层要把时效提示带进 JobMatch.gaps。"""
        service = MatchingService()
        job = make_job(freshness=JobFreshness.STALE, deadline=date(2026, 12, 31))
        match = service.match_one(make_resume(), job, as_of=AS_OF)
        self.assertTrue(any(g.startswith("[数据时效]") for g in match.gaps))
        self.assertTrue(match.hard_pass)


class OrderTests(unittest.TestCase):
    """判定顺序固定，保证相同输入相同输出。"""

    def test_criteria_order_is_fixed(self):
        criteria = evaluate_criteria(
            make_resume(),
            make_job(
                status=JobStatus.CLOSED,
                recruit_types=[RecruitType.INTERN],
                degree_min="本科",
                grad_year=2027,
                deadline=date(2026, 12, 31),
            ),
            as_of=AS_OF,
        )
        self.assertEqual(
            [c.kind for c in criteria],
            [
                CriterionKind.STATUS,
                CriterionKind.RECRUIT_TYPE,
                CriterionKind.DEGREE,
                CriterionKind.GRAD_YEAR,
                CriterionKind.DEADLINE,
            ],
        )

    def test_same_input_gives_same_output(self):
        job = make_job(degree_min="本科", deadline=date(2026, 12, 31))
        first = evaluate_criteria(make_resume(), job, as_of=AS_OF)
        second = evaluate_criteria(make_resume(), job, as_of=AS_OF)
        self.assertEqual([c.model_dump() for c in first], [c.model_dump() for c in second])


class DeduplicateTests(unittest.TestCase):
    """岗位去重只按来源身份，不按公司或标题。"""

    def test_same_identity_is_deduplicated(self):
        first = make_job(source_job_id="a")
        second = make_job(source_job_id="a", title="另一个标题")
        self.assertEqual(len(deduplicate_jobs([first, second])), 1)

    def test_different_source_same_id_is_kept(self):
        first = make_job(source="manual", source_job_id="a")
        second = make_job(source="job_radar", source_job_id="a")
        self.assertEqual(len(deduplicate_jobs([first, second])), 2)

    def test_order_is_preserved(self):
        jobs = [make_job(source_job_id=str(i)) for i in range(3)]
        self.assertEqual([j.source_job_id for j in deduplicate_jobs(jobs)], ["0", "1", "2"])


class MatchingServiceTests(unittest.TestCase):
    """编排层：批量、空列表、截断、explanation 恒空。"""

    def setUp(self):
        self.service = MatchingService()
        self.resume = make_resume(target_cities=["杭州"])

    def test_empty_jobs_returns_empty_batch(self):
        batch = self.service.match(self.resume, [], as_of=AS_OF)
        self.assertEqual(batch.matches, [])
        self.assertEqual(batch.total_candidates, 0)
        self.assertEqual(batch.resume_confirmed_at, CONFIRMED_AT)

    def test_batch_carries_resume_confirmed_at(self):
        batch = self.service.match(self.resume, [make_job()], as_of=AS_OF)
        self.assertEqual(batch.resume_confirmed_at, self.resume.confirmed_at)

    def test_explanation_is_always_empty_in_l1(self):
        batch = self.service.match(self.resume, [make_job()], as_of=AS_OF)
        self.assertEqual(batch.matches[0].explanation, "")

    def test_duplicates_are_removed_before_counting(self):
        jobs = [make_job(source_job_id="a"), make_job(source_job_id="a")]
        batch = self.service.match(self.resume, jobs, as_of=AS_OF)
        self.assertEqual(batch.total_candidates, 1)

    def test_max_candidates_truncates(self):
        jobs = [make_job(source_job_id=str(i)) for i in range(5)]
        batch = self.service.match(self.resume, jobs, as_of=AS_OF, max_candidates=2)
        self.assertEqual(batch.total_candidates, 2)
        self.assertEqual(len(batch.matches), 2)

    def test_negative_max_candidates_rejected(self):
        with self.assertRaises(ValueError):
            self.service.match(self.resume, [], as_of=AS_OF, max_candidates=-1)

    def test_output_order_matches_input_order(self):
        jobs = [make_job(source_job_id=str(i)) for i in range(3)]
        batch = self.service.match(self.resume, jobs, as_of=AS_OF)
        self.assertEqual([m.job.source_job_id for m in batch.matches], ["0", "1", "2"])

    def test_match_one_equals_batch_entry(self):
        job = make_job(deadline=date(2026, 12, 10))
        single = self.service.match_one(self.resume, job, as_of=AS_OF)
        batch = self.service.match(self.resume, [job], as_of=AS_OF)
        self.assertEqual(single.criteria, batch.matches[0].criteria)
        self.assertEqual(single.hard_pass, batch.matches[0].hard_pass)

    def test_matched_at_is_timezone_aware(self):
        batch = self.service.match(self.resume, [make_job()], as_of=AS_OF)
        self.assertIsNotNone(batch.matches[0].matched_at.tzinfo)


class PurityTests(unittest.TestCase):
    """L1 确定性层不得引入模型、网络、Streamlit 或数据库依赖。

    L2 的模型解释是独立入口，只有 ``explanation_service.py`` 允许访问模型工厂。
    原守卫保护的确定性行为一条不少：纯规则模块仍然禁止一切外部依赖，模型调用点
    被显式写进白名单，而不是靠放宽断言。
    """

    MODEL_ENTRY = "model.factory"
    MODEL_ALLOWED = {"explanation_service.py"}
    EXTERNAL_FORBIDDEN = ("streamlit", "requests", "httpx", "sqlalchemy", "pymysql")

    @staticmethod
    def _imports(text: str, name: str) -> bool:
        return f"import {name}" in text or f"from {name}" in text

    def test_rule_modules_do_not_import_forbidden_modules(self):
        """纯规则模块与解释模块都不得引入 UI、网络、数据库依赖。"""
        root = Path("career/matching")
        for path in sorted(root.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for name in self.EXTERNAL_FORBIDDEN:
                self.assertFalse(
                    self._imports(text, name), f"{path.name} 不应依赖 {name}"
                )

    def test_only_explanation_service_imports_model_factory(self):
        """模型调用点唯一：除显式解释服务外，任何匹配模块都不得碰模型工厂。"""
        root = Path("career/matching")
        for path in sorted(root.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            if path.name in self.MODEL_ALLOWED:
                continue
            self.assertFalse(
                self._imports(text, self.MODEL_ENTRY),
                f"{path.name} 不应依赖 {self.MODEL_ENTRY}；模型调用只允许在 {self.MODEL_ALLOWED}",
            )

    def test_no_cross_page_private_import(self):
        """L0 之后不应再出现从 job_search_page 的跨模块 import。"""
        root = Path("career")
        for path in sorted(root.glob("*.py")):
            if path.name == "job_search_page.py":
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                "from career.pages.job_search import",
                text,
                f"{path.name} 不应从 job_search_page 跨模块 import",
            )


if __name__ == "__main__":
    unittest.main()

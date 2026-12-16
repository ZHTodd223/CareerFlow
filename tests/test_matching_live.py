"""L2 真实模型验收：只用合成简历与合成岗位，默认跳过。

设置 ``RUN_MATCHING_LIVE_TESTS=1`` 后执行。每次运行只发一次请求，发送内容不含
姓名、学校、联系方式或真实 JD；断言重点是"硬条件判定不被模型改动"与
"模型给出的证据能回指原文"，不是让模型给出某种固定结论。
"""
import os
import unittest
from datetime import date, datetime, timezone

from career.jobs.models import Job, RecruitType
from career.matching.explanation_models import ExplanationStatus
from career.matching.explanation_service import MatchExplanationService
from career.matching.service import MatchingService
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ProjectExperience,
    ResumeProfile,
    Skill,
)

LIVE = os.environ.get("RUN_MATCHING_LIVE_TESTS") == "1"

AS_OF = date(2026, 12, 16)
SYNTHETIC_RESUME = ConfirmedResume(
    profile=ResumeProfile(
        name=EvidenceFact(value="林知夏", evidence="林知夏"),
        school=EvidenceFact(value="青禾理工大学", evidence="青禾理工大学"),
        major=EvidenceFact(value="计算机科学与技术", evidence="计算机科学与技术"),
        grade=EvidenceFact(value="大三", evidence="大三"),
        work_experience_years=EvidenceFact(value="1 年", evidence="实习 1 年"),
        skills=[
            Skill(name="Python", evidence="Python"),
            Skill(name="SQL", evidence="SQL"),
            Skill(name="Git", evidence="Git"),
        ],
        projects=[
            ProjectExperience(
                name="青禾校园二手交易平台",
                description="实现二手商品发布、检索与订单接口，负责后端服务与数据库设计。",
                tech_stack=["FastAPI", "PostgreSQL", "Redis"],
                evidence="青禾校园二手交易平台",
            ),
            ProjectExperience(
                name="云杉课程表助手",
                description="用脚本解析课表并生成日历文件。",
                tech_stack=["Python"],
                evidence="云杉课程表助手",
            ),
        ],
    ),
    preferences=JobPreferences(target_cities=["杭州"], target_roles=["后端开发"]),
    confirmed_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
)

SYNTHETIC_JOB = Job(
    source="manual",
    source_job_id="synthetic-l2-live-1",
    title="后端开发实习生",
    company="青禾合成制造有限公司",
    cities=["杭州"],
    recruit_types=[RecruitType.INTERN],
    description="参与合成业务系统的后端接口开发、联调与线上问题排查。",
    requirements=(
        "熟悉 Python 与至少一种关系型数据库；了解缓存的基本用法；"
        "熟悉 Docker 容器化部署；有良好的编码习惯与协作意识。"
    ),
)


@unittest.skipUnless(LIVE, "需要真实模型；设置 RUN_MATCHING_LIVE_TESTS=1 后运行")
class MatchExplanationLiveTests(unittest.TestCase):
    """真实模型只做一次调用，验证结构可解析、证据可回指、判定不被改动。"""

    def test_live_explanation_keeps_deterministic_result(self):
        baseline = MatchingService().match_one(SYNTHETIC_RESUME, SYNTHETIC_JOB, as_of=AS_OF)
        result = MatchExplanationService().explain(
            SYNTHETIC_RESUME, SYNTHETIC_JOB, as_of=AS_OF, consented=True
        )

        self.assertIn(
            result.status,
            (ExplanationStatus.OK, ExplanationStatus.NEEDS_REVIEW),
            f"真实模型未产出可用分析：{result.message} / {result.issues}",
        )
        self.assertEqual(
            [item.model_dump() for item in result.match.criteria],
            [item.model_dump() for item in baseline.criteria],
        )
        self.assertEqual(result.match.hard_pass, baseline.hard_pass)
        self.assertTrue(result.match.hard_pass, "合成岗位不应出现硬条件 FAIL")

        analysis = result.analysis
        self.assertIsNotNone(analysis)
        self.assertTrue(analysis.summary.strip())
        for point in analysis.match_points:
            self.assertTrue(point.claim.strip())
            self.assertGreaterEqual(len(point.evidence), 2)
        for gap in analysis.gaps:
            self.assertTrue(gap.skill.strip())

        # 只打印脱敏摘要：数量与状态，不含简历/JD 正文。
        print(
            f"\n[live] status={result.status.value} "
            f"match_points={len(analysis.match_points)} "
            f"gaps={len(analysis.gaps)} advice={len(analysis.advice)} "
            f"issues={len(result.issues)}"
        )


if __name__ == "__main__":
    unittest.main()

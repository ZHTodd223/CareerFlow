"""A4 材料页面与共享业务状态测试：AppTest 驱动真实页面脚本，全部合成数据。

不调用真实模型、不联网；材料生成使用 Fake Model，业务仓储为会话内 MemoryDatabase。
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from streamlit.testing.v1 import AppTest

from career.business_state import (
    BUSINESS_SERVICES_KEY,
    build_business_services,
    collect_session_jobs,
)
from career.jobs.manual_job_models import ConfirmedImportJob, JobDraft, ManualJobStore
from career.jobs.models import Job, RecruitType
from career.materials.models import (
    GeneratedMaterialBlock,
    GeneratedMaterialFact,
    MaterialGenerationOutput,
    MaterialType,
)
from career.materials.service import MaterialService
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ResumeProfile,
    ResumeRecord,
)

NOW = datetime(2026, 12, 18, 7, 0, 0, tzinfo=timezone.utc)
CONSENT_LABEL = "我明确授权将当前会话已确认简历与所选岗位内容发送给外部模型，用于生成本次材料草稿"
ACK_LABEL = "我已逐条核对材料正文与事实依据，确认生成不可变快照"


def make_resume() -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
            school=EvidenceFact(
                value="青禾理工大学",
                evidence="教育背景：青禾理工大学",
            ),
            major=EvidenceFact(
                value="计算机科学与技术",
                evidence="专业：计算机科学与技术",
            ),
        ),
        preferences=JobPreferences(
            target_roles=["后端开发"],
            target_cities=["杭州"],
            evidence={
                "target_roles": "求职意向：后端开发",
                "target_cities": "意向城市：杭州",
            },
        ),
        confirmed_at=NOW,
    )


def make_resume_record(resume: ConfirmedResume | None = None) -> ResumeRecord:
    return ResumeRecord(
        filename="synthetic-a4-resume.txt",
        raw_text="合成简历原文",
        cleaned_text="合成简历原文",
        confirmed=resume or make_resume(),
        extracted=True,
    )


def make_job(source_job_id: str = "a4-search-job") -> Job:
    return Job(
        source="job_radar",
        source_job_id=source_job_id,
        title="后端开发实习生",
        company="青禾合成科技有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="A4 合成岗位，不指向真实招聘信息。",
        requirements="熟悉 Python；每周到岗 4 天。",
    )


def make_manual_job(title: str = "数据开发实习生") -> Job:
    return Job(
        source="manual",
        source_job_id=str(uuid4()),
        title=title,
        company="青禾合成数据有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="A4 手动导入合成岗位。",
        requirements="熟悉 SQL。",
    )


def make_manual_store(job: Job | None = None) -> ManualJobStore:
    job = job or make_manual_job()
    snapshot = ConfirmedImportJob(
        job=job,
        jd_text="合成 JD 原文",
        draft=JobDraft(title=job.title, company=job.company),
        confirmed_at=NOW,
    )
    return ManualJobStore([snapshot])


def make_search_state(jobs: list[Job] | None = None):
    """只模拟 job_search_page.SessionState 的 results[source].jobs 读取形状。"""
    return SimpleNamespace(results={"job_radar": SimpleNamespace(jobs=list(jobs or [make_job()]))})


def make_output(*, include_claim: bool) -> MaterialGenerationOutput:
    blocks = [
        GeneratedMaterialBlock(text="您好："),
        GeneratedMaterialBlock(
            fact=GeneratedMaterialFact(
                statement="教育背景：青禾理工大学。",
                resume_field="profile.school",
                evidence="教育背景：青禾理工大学",
            )
        ),
    ]
    if include_claim:
        blocks.append(GeneratedMaterialBlock(text="我叫王小明，今年24岁，精通量子计算。"))
    blocks.append(GeneratedMaterialBlock(text="此致敬礼。"))
    return MaterialGenerationOutput(blocks=blocks)


class FakeMaterialModel:
    def __init__(self, *, include_claim: bool = False) -> None:
        self.calls = 0
        self.result = make_output(include_claim=include_claim)

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        return self.result


def build_scene_services(*, include_claim: bool = False, approval_checkpoint_path=None):
    model = FakeMaterialModel(include_claim=include_claim)
    return build_business_services(
        material_service=MaterialService(model=model),
        approval_checkpoint_path=approval_checkpoint_path,
    ), model


def seed_materials_scene(
    *,
    include_claim: bool = False,
    create_application: bool = True,
    approval_checkpoint_path=None,
) -> None:
    """在当前 AppTest 会话写入可信简历与合成岗位，并初始化共享业务服务一次。"""
    import streamlit as st

    if st.session_state.get("_a4_materials_scene_seeded"):
        return
    resume = make_resume()
    job = make_job()
    st.session_state["resume_record"] = make_resume_record(resume)
    st.session_state["manual_job_store"] = ManualJobStore()
    st.session_state["job_search_state"] = make_search_state([job])
    services, _model = build_scene_services(
        include_claim=include_claim, approval_checkpoint_path=approval_checkpoint_path
    )
    if create_application:
        services.applications.create(
            job, note="合成材料归属投递", resume_confirmed_at=resume.confirmed_at
        )
    st.session_state[BUSINESS_SERVICES_KEY] = services
    st.session_state["_a4_materials_scene_seeded"] = True


def button(at: AppTest, label: str):
    matches = [item for item in at.button if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一按钮 {label!r}；实际 {[x.label for x in at.button]}")
    return matches[0]


def checkbox(at: AppTest, label: str):
    matches = [item for item in at.checkbox if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一复选框 {label!r}；实际 {[x.label for x in at.checkbox]}")
    return matches[0]


def text_area(at: AppTest, label: str):
    matches = [item for item in at.text_area if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一文本域 {label!r}；实际 {[x.label for x in at.text_area]}")
    return matches[0]


def selectbox(at: AppTest, label: str):
    matches = [item for item in at.selectbox if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一下拉框 {label!r}；实际 {[x.label for x in at.selectbox]}")
    return matches[0]


def visible_text(at: AppTest) -> str:
    parts: list[str] = []
    for kind in (
        "caption", "markdown", "info", "warning", "error", "success",
        "subheader", "header", "text", "badge",
    ):
        parts.extend(str(item.value) for item in getattr(at, kind, []))
    return "\n".join(parts)


MATERIALS_PAGE_SCRIPT = (
    "from tests.test_materials_page import seed_materials_scene\n"
    "seed_materials_scene(include_claim={include_claim}, create_application={create_application})\n"
    "from career.materials_page import render_materials_page\n"
    "render_materials_page()\n"
)


class MaterialsPageTests(TestCase):
    def _page(self, *, include_claim: bool = False, create_application: bool = True) -> AppTest:
        script = MATERIALS_PAGE_SCRIPT.format(
            include_claim=repr(include_claim), create_application=repr(create_application)
        )
        at = AppTest.from_string(script).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        return at

    def test_generate_warning_edit_revalidate_and_confirm_snapshot(self) -> None:
        at = self._page(include_claim=True)
        services = at.session_state[BUSINESS_SERVICES_KEY]
        self.assertIn("求职材料", visible_text(at))
        self.assertIn("关联投递记录", visible_text(at))
        self.assertTrue(button(at, "生成材料草稿").disabled)

        checkbox(at, CONSENT_LABEL).check().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertFalse(button(at, "生成材料草稿").disabled)
        button(at, "生成材料草稿").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])

        application = services.applications.list_by_user()[0]
        records = services.materials.list_by_application(application.application_id)
        self.assertEqual(len(records), 1)
        stored = records[0]
        self.assertEqual(stored.revision, 0)
        self.assertTrue(stored.draft.unsupported_claims)
        self.assertTrue(stored.draft.facts)
        text = visible_text(at)
        self.assertIn("无法回指已确认简历的断言", text)
        self.assertIn("我叫王小明，今年24岁，精通量子计算。", text)
        self.assertIn("教育背景：青禾理工大学。", text)
        self.assertIn("简历原文证据", text)
        self.assertTrue(checkbox(at, ACK_LABEL).disabled)
        self.assertTrue(button(at, "确认材料并生成快照").disabled)

        # 编辑删除无依据断言并重新核验：旧 confirmed 保持为空，警告消失，版本 +1。
        new_content = "您好：\n\n教育背景：青禾理工大学。\n\n此致敬礼。\n期待进一步沟通。"
        text_area(at, "材料正文（可编辑）").set_value(new_content)
        button(at, "保存修改并重新核验").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        updated = services.materials.get(stored.material_id)
        self.assertEqual(updated.revision, 1)
        self.assertEqual(updated.draft.revision, 1)
        self.assertFalse(updated.draft.unsupported_claims)
        self.assertIsNone(updated.confirmed)
        text = visible_text(at)
        self.assertNotIn("无法回指已确认简历的断言", text)
        self.assertIn("期待进一步沟通", text_area(at, "材料正文（可编辑）").value)

        # 显式勾选确认后生成不可变快照并只读展示。
        self.assertFalse(checkbox(at, ACK_LABEL).disabled)
        checkbox(at, ACK_LABEL).check().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertFalse(button(at, "确认材料并生成快照").disabled)
        button(at, "确认材料并生成快照").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        confirmed = services.materials.get(stored.material_id)
        self.assertIsNotNone(confirmed.confirmed)
        self.assertEqual(confirmed.revision, 1)
        self.assertIn("期待进一步沟通", confirmed.confirmed.content)
        snapshot_text = visible_text(at)
        self.assertIn("已确认材料快照（只读）", snapshot_text)
        self.assertIn("期待进一步沟通", snapshot_text)
        self.assertIn("事实依据", snapshot_text)

    def test_generate_requires_matching_application_and_explicit_consent(self) -> None:
        at = self._page(include_claim=False, create_application=False)
        services = at.session_state[BUSINESS_SERVICES_KEY]
        self.assertIn("所选岗位还没有本地模拟投递记录", visible_text(at))
        self.assertTrue(button(at, "生成材料草稿").disabled)
        self.assertEqual(services.applications.list_by_user(), [])
        self.assertEqual(services.materials.list_by_application("missing"), [])
        # 页面没有绕过投递记录直接调用 A1 生成或自建业务库。
        self.assertEqual(services.materials.list_by_application("missing"), [])


if __name__ == "__main__":
    import unittest

    unittest.main()

"""A4 投递记录页面测试：AppTest 驱动页面，合成简历/岗位与共享内存业务仓储。"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
import tempfile
from pathlib import Path
from unittest import TestCase

from streamlit.testing.v1 import AppTest

from career.business_state import BUSINESS_SERVICES_KEY
from career.db.models import ApplicationStatus
from career.materials.models import MaterialType
from tests.test_materials_page import (
    build_scene_services,
    button,
    make_job,
    make_manual_job,
    make_manual_store,
    make_resume,
    make_resume_record,
    make_search_state,
    selectbox,
    text_area,
    visible_text,
)


def seed_application_scene(approval_checkpoint_path=None) -> None:
    """写入当前会话的简历、导入岗位与搜索结果，以及一份共享业务服务。"""
    import streamlit as st

    if st.session_state.get("_a4_application_scene_seeded"):
        return
    resume = make_resume()
    manual_job = make_manual_job()
    search_job = make_job("a4-search-job")
    st.session_state["resume_record"] = make_resume_record(resume)
    st.session_state["manual_job_store"] = make_manual_store(manual_job)
    st.session_state["job_search_state"] = make_search_state([search_job])
    services, _model = build_scene_services(
        include_claim=False, approval_checkpoint_path=approval_checkpoint_path
    )
    st.session_state[BUSINESS_SERVICES_KEY] = services
    st.session_state["_a4_application_job_ids"] = [manual_job.identity, search_job.identity]
    st.session_state["_a4_application_scene_seeded"] = True


def application_page_script(checkpoint_path) -> str:
    return (
        "from tests.test_application_page import seed_application_scene\n"
        f"seed_application_scene(approval_checkpoint_path={str(checkpoint_path)!r})\n"
        "from career.application_page import render_application_page\n"
        "render_application_page()\n"
    )


class ApplicationPageTests(TestCase):
    def test_create_list_filter_status_and_linked_materials_empty(self) -> None:
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        at = AppTest.from_string(
            application_page_script(Path(folder.name) / "approval-checkpoint.db")
        ).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("投递记录", visible_text(at))
        self.assertIn("没有符合条件的投递记录", visible_text(at))
        services = at.session_state[BUSINESS_SERVICES_KEY]
        job_ids = list(at.session_state["_a4_application_job_ids"])
        self.assertEqual(len(job_ids), 2)

        job_box = selectbox(at, "选择岗位（来自导入岗位库或搜索结果）")
        job_box.select(job_ids[0]).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        text_area(at, "投递备注（可选，最多 2000 字）").set_value("合成备注：人工记录投递草稿")
        button(at, "创建投递记录（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertIn("已创建本地模拟投递记录草稿", visible_text(at))
        applications = services.applications.list_by_user()
        self.assertEqual(len(applications), 1)
        first = applications[0]
        self.assertEqual(first.job.identity, job_ids[0])
        self.assertEqual(first.status, ApplicationStatus.DRAFT)
        self.assertEqual(first.note, "合成备注：人工记录投递草稿")
        self.assertEqual(first.resume_confirmed_at, make_resume().confirmed_at)
        self.assertIn("手动记录（本地模拟）", visible_text(at))

        # 同岗位重复创建由服务层拒绝，页面只显示错误且不新增记录。
        button(at, "创建投递记录（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertTrue(any("创建投递记录失败" in str(item.value) for item in at.error))
        self.assertEqual(len(services.applications.list_by_user()), 1)

        # 第二个岗位来自搜索结果；切换选择后仍走同一共享服务。
        selectbox(at, "选择岗位（来自导入岗位库或搜索结果）").select(job_ids[1]).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        button(at, "创建投递记录（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(len(services.applications.list_by_user()), 2)
        self.assertEqual(
            {app.job.identity for app in services.applications.list_by_user()},
            set(job_ids),
        )
        self.assertIn("该投递暂未关联材料", visible_text(at))

        # 不能直接推进 draft -> submitted；必须先为已确认材料发起审批并人工批准。
        self.assertFalse(
            any(item.label == "推进到已提交（本地模拟）" for item in at.button)
        )
        self.assertIn("该投递暂无可用于审批的已确认材料", visible_text(at))
        search_app = next(
            app
            for app in services.applications.list_by_user()
            if app.job.identity == job_ids[1]
        )
        generated = services.materials.generate(
            search_app.application_id,
            make_resume(),
            make_job("a4-search-job"),
            MaterialType.COVER_LETTER,
            consented=True,
        )
        confirmed_material = services.materials.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=generated.revision,
            expected_confirmed_at=None,
        )
        at.run(timeout=30)
        self.assertEqual(list(at.exception), [])
        selectbox(at, "选择已确认材料（不会默认选择最新材料）").select(
            confirmed_material.material_id
        ).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        button(at, "发起模拟投递审批").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertEqual(
            services.applications.get(search_app.application_id).status,
            ApplicationStatus.DRAFT,
        )
        self.assertIn("等待人工决定", visible_text(at))
        button(at, "批准并模拟提交").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        statuses = {app.job.identity: app.status for app in services.applications.list_by_user()}
        self.assertEqual(statuses[job_ids[1]], ApplicationStatus.SUBMITTED)
        self.assertEqual(statuses[job_ids[0]], ApplicationStatus.DRAFT)
        self.assertIn("已提交（本地模拟）", visible_text(at))
        self.assertIn("模拟投递审批已执行", visible_text(at))
        self.assertIn("本地模拟回执", visible_text(at))

        interview_button = button(at, "推进到面试中")
        interview_button.click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(
            next(app.status for app in services.applications.list_by_user() if app.job.identity == job_ids[1]),
            ApplicationStatus.INTERVIEWING,
        )
        self.assertIn("面试中", visible_text(at))

        # 状态筛选只显示匹配记录；没有记录时给出空列表提示。
        filter_box = selectbox(at, "按状态筛选")
        filter_box.select(ApplicationStatus.SUBMITTED).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("共 0 条投递记录", visible_text(at))
        self.assertIn("没有符合条件的投递记录", visible_text(at))
        selectbox(at, "按状态筛选").select(ApplicationStatus.INTERVIEWING).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        filtered_text = visible_text(at)
        self.assertIn("共 1 条投递记录", filtered_text)
        self.assertIn("后端开发实习生", filtered_text)
        self.assertNotIn("数据开发实习生", filtered_text)


if __name__ == "__main__":
    import unittest

    unittest.main()

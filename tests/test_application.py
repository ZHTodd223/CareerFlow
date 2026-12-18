"""A4 代表性业务闭环：投递页创建 → 材料页生成/警告/编辑/确认 → 投递状态推进。

两个页面在同一 AppTest 会话内运行，共享 ``a4_business_services`` 指向的同一份内存
业务仓储；全部合成数据、Fake Model，不调用真实模型、不联网、不触达真实平台。
"""
from __future__ import annotations

from unittest import TestCase

from streamlit.testing.v1 import AppTest

from career.business_state import BUSINESS_SERVICES_KEY
from career.db.models import ApplicationStatus
from tests.test_materials_page import (
    ACK_LABEL,
    CONSENT_LABEL,
    button,
    checkbox,
    text_area,
    visible_text,
)

COMBINED_PAGE = (
    "from tests.test_materials_page import seed_materials_scene\n"
    "seed_materials_scene(include_claim=True, create_application=False)\n"
    "from career.application_page import render_application_page\n"
    "from career.materials_page import render_materials_page\n"
    "render_application_page()\n"
    "render_materials_page()\n"
)


class ApplicationMaterialClosedLoopTests(TestCase):
    def test_shared_business_services_application_material_closed_loop(self) -> None:
        at = AppTest.from_string(COMBINED_PAGE).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("没有符合条件的投递记录", visible_text(at))
        self.assertIn("所选岗位还没有本地模拟投递记录", visible_text(at))
        self.assertTrue(button(at, "生成材料草稿").disabled)
        services = at.session_state[BUSINESS_SERVICES_KEY]

        # 投递页创建唯一本地模拟草稿后，材料页同一份仓储能查到该投递并解锁授权/生成。
        button(at, "创建投递记录（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        applications = services.applications.list_by_user()
        self.assertEqual(len(applications), 1)
        application = applications[0]
        self.assertEqual(application.status, ApplicationStatus.DRAFT)
        self.assertIn("关联投递记录", visible_text(at))
        self.assertFalse(checkbox(at, CONSENT_LABEL).disabled)

        # 显式授权生成草稿：展示有效事实与显著无依据断言警告。
        checkbox(at, CONSENT_LABEL).check().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertFalse(button(at, "生成材料草稿").disabled)
        button(at, "生成材料草稿").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        records = services.materials.list_by_application(application.application_id)
        self.assertEqual(len(records), 1)
        record_id = records[0].material_id
        self.assertTrue(records[0].draft.unsupported_claims)
        self.assertTrue(records[0].draft.facts)
        self.assertIn("无法回指已确认简历的断言", visible_text(at))

        # 编辑删除无依据断言，服务层重新核验后警告清空，仍保持草稿待确认。
        new_content = "您好：\n\n教育背景：青禾理工大学。\n\n此致敬礼。\n期待进一步沟通。"
        text_area(at, "材料正文（可编辑）").set_value(new_content)
        button(at, "保存修改并重新核验").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        edited = services.materials.get(record_id)
        self.assertEqual(edited.revision, 1)
        self.assertFalse(edited.draft.unsupported_claims)
        self.assertIsNone(edited.confirmed)

        # 显式人工确认生成快照；投递页立即能看到同一份关联材料。
        checkbox(at, ACK_LABEL).check().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertFalse(button(at, "确认材料并生成快照").disabled)
        button(at, "确认材料并生成快照").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        confirmed = services.materials.get(record_id)
        self.assertIsNotNone(confirmed.confirmed)
        self.assertIn("期待进一步沟通", confirmed.confirmed.content)
        text = visible_text(at)
        self.assertIn("已确认材料快照（只读）", text)
        self.assertIn("已确认快照（只读）", text)  # 投递页关联材料区显示同一快照
        self.assertIn("查看关联材料（1）", [item.label for item in at.expander])

        # 投递页推进本地模拟状态；材料仍关联同一投递记录且仓储实例未更换。
        button(at, "推进到已提交（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(services.applications.get(application.application_id).status, ApplicationStatus.SUBMITTED)
        button(at, "推进到面试中").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        final_application = services.applications.get(application.application_id)
        self.assertEqual(final_application.status, ApplicationStatus.INTERVIEWING)
        self.assertEqual(services.materials.get(record_id).application_id, application.application_id)
        self.assertIsNotNone(services.materials.get(record_id).confirmed)
        self.assertIs(at.session_state[BUSINESS_SERVICES_KEY], services)
        self.assertIn("面试中", visible_text(at))


if __name__ == "__main__":
    import unittest

    unittest.main()

"""通过 Streamlit AppTest 驱动真实页面脚本；模型替身保证测试离线。"""
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from career.pages.resume import render_resume_page
from career.resume.service import ResumeService
from career.schemas import EvidenceFact, JobPreferences, Skill
from tests.test_resume import EXTRACTION_TEXT, FIXTURES, FakeStructuredModel, extraction_with

PAGE_SCRIPT = (
    "import streamlit as st\n"
    "from career.pages.resume import render_resume_page\n"
    "render_resume_page()\n"
)


def button(at, label):
    matches = [item for item in at.button if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一按钮 {label!r}，实际为 {[b.label for b in at.button]}")
    return matches[0]


def input_with_label(at, label):
    matches = [item for item in at.text_input if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一输入框 {label!r}")
    return matches[0]


class ResumePageTests(unittest.TestCase):
    def setUp(self):
        self.model = FakeStructuredModel()
        patcher = patch(
            "career.pages.resume.ResumeService",
            side_effect=lambda: ResumeService(model=self.model),
        )
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.at = AppTest.from_string(PAGE_SCRIPT).run(timeout=15)
        self.assertEqual(list(self.at.exception), [])

    def import_text(self):
        self.at.radio[0].set_value("粘贴纯文本").run()
        self.at.text_area[0].set_value(EXTRACTION_TEXT)
        button(self.at, "读取纯文本").click().run()
        self.assertEqual(list(self.at.exception), [])

    def extract(self):
        self.at.checkbox[0].check().run()
        button(self.at, "发送至模型并生成待确认画像").click().run()
        self.assertEqual(list(self.at.exception), [])
        self.assertEqual(list(self.at.error), [])

    def test_upload_real_synthetic_pdf_requires_consent_then_shows_draft(self):
        data = (FIXTURES / "synthetic_resume_a.pdf").read_bytes()
        self.at.file_uploader[0].upload("synthetic_resume_a.pdf", data, "application/pdf").run()
        self.assertIn("已选择新文件", " ".join(item.value for item in self.at.info))
        button(self.at, "读取并检查").click().run()

        record = self.at.session_state["resume_record"]
        self.assertIn("林知夏", record.cleaned_text)
        self.assertFalse(record.extracted)
        self.assertIsNone(record.confirmed)
        self.assertIsNone(self.model.messages)
        self.assertIn("尚未发送给模型", " ".join(item.value for item in self.at.info))
        self.assertIn("外部聊天模型", " ".join(item.value for item in self.at.warning))
        self.assertFalse(self.at.checkbox[0].value)

        # 未勾选同意时按钮禁用；即使绕过禁用直接调用服务，也不会读取模型。
        self.assertTrue(button(self.at, "发送至模型并生成待确认画像").disabled)
        self.at.checkbox[0].check().run()
        self.assertFalse(button(self.at, "发送至模型并生成待确认画像").disabled)
        # 替身模型返回与真实合成 PDF 匹配的证据，以验证界面只展示通过校验的草稿。
        self.model.result = extraction_with(
            name=EvidenceFact(value="林知夏", evidence="林知夏"),
            school=EvidenceFact(value="青禾理工大学", evidence="青禾理工大学"),
            major=EvidenceFact(value="计算机科学与技术", evidence="计算机科学与技术"),
            grade=EvidenceFact(value="大三", evidence="大三"),
            skills=[Skill(name="Python", evidence="Python SQL Git Linux")],
            projects=[],
            preferences=JobPreferences(),
        )
        button(self.at, "发送至模型并生成待确认画像").click().run()

        self.assertIsNotNone(self.model.messages)
        record = self.at.session_state["resume_record"]
        self.assertEqual(record.draft_profile.name.value, "林知夏")
        self.assertEqual(record.draft_profile.school.evidence, "青禾理工大学")
        self.assertEqual(record.draft_preferences.target_roles, [])
        self.assertEqual([tab.label for tab in self.at.tabs], ["待确认画像", "已确认画像"])
        self.assertIn("尚未确认", " ".join(item.value for item in self.at.tabs[1].info))
        self.assertEqual(input_with_label(self.at, "学校").value, "青禾理工大学")
        self.assertEqual(len(self.at.dataframe), 2)
        self.assertEqual(self.at.dataframe[0].value.iloc[0]["技能名称"], "Python")
        self.assertEqual(len(self.at.dataframe[1].value), 0)
        self.assertIn("原始提取文本", " ".join(item.label for item in self.at.expander))

    def test_invalid_pdf_error_clears_previous_resume(self):
        self.import_text()
        self.assertIsNotNone(self.at.session_state["resume_record"])
        self.at.radio[0].set_value("上传 PDF").run()
        self.at.file_uploader[0].upload("broken.pdf", b"not a pdf", "application/pdf").run()
        button(self.at, "读取并检查").click().run()
        self.assertIsNone(self.at.session_state["resume_record"])
        self.assertIn("不是有效的 PDF", " ".join(item.value for item in self.at.error))
        self.assertEqual(list(self.at.exception), [])
        self.assertNotIn("待确认", " ".join(item.value for item in self.at.info))

    def test_uploader_only_offers_pdf(self):
        # 浏览器端先限制类型；绕过该限制的文件仍由工厂和 PdfParser 再校验。
        self.assertEqual(self.at.file_uploader[0].allowed_type, [".pdf"])
        self.assertEqual(self.at.file_uploader[0].proto.max_upload_size_mb, 5)
        self.assertIsNone(self.at.session_state["resume_record"])

    def test_model_failure_shows_error_and_keeps_unconfirmed_text(self):
        self.import_text()
        self.model.error = RuntimeError("synthetic failure")
        self.at.checkbox[0].check().run()
        button(self.at, "发送至模型并生成待确认画像").click().run()
        self.assertIn("结构化提取失败", " ".join(item.value for item in self.at.error))
        record = self.at.session_state["resume_record"]
        self.assertFalse(record.extracted)
        self.assertEqual(record.cleaned_text, EXTRACTION_TEXT)
        self.assertEqual(list(self.at.exception), [])

    def test_edit_preferences_confirm_and_reopen_through_ui(self):
        self.import_text()
        self.extract()
        input_with_label(self.at, "学校").set_value("云杉大学")
        input_with_label(self.at, "意向岗位（用顿号分隔）").set_value("后端开发实习生、AI 应用开发实习生")
        input_with_label(self.at, "意向城市（用顿号分隔）").set_value("杭州、上海")
        input_with_label(self.at, "到岗时间").set_value("一周内")
        button(self.at, "保存修正").click().run()
        self.assertEqual(list(self.at.exception), [])

        record = self.at.session_state["resume_record"]
        self.assertEqual(record.draft_profile.school.value, "云杉大学")
        self.assertEqual(record.draft_profile.school.evidence, "")
        self.assertEqual(record.draft_profile.school, record.draft_profile.school.model_copy(update={"evidence": ""}))
        self.assertEqual(record.draft_preferences.target_roles, ["后端开发实习生", "AI 应用开发实习生"])
        self.assertEqual(record.draft_preferences.target_cities, ["杭州", "上海"])
        self.assertIn("profile.school", record.user_fields)
        self.assertIn("preferences.target_roles", record.user_fields)
        self.assertIn("preferences.target_cities", record.user_fields)
        self.assertEqual(record.draft_profile.major.evidence, "专业：计算机科学")
        self.assertIsNone(record.confirmed)

        # 未确认时，已确认画像页仍为空状态。
        self.assertIn("尚未确认", " ".join(item.value for item in self.at.tabs[1].info))
        self.at.checkbox[0].uncheck().run()
        button(self.at, "保存并确认画像").click().run()
        self.assertIn("请先核对画像", " ".join(item.value for item in self.at.error))
        self.assertIsNone(self.at.session_state["resume_record"].confirmed)

        self.at.checkbox[0].check().run()
        button(self.at, "保存并确认画像").click().run()
        self.assertEqual(list(self.at.exception), [])
        record = self.at.session_state["resume_record"]
        self.assertIsNotNone(record.confirmed)
        self.assertEqual(record.confirmed.profile.school.value, "云杉大学")
        self.assertEqual(record.confirmed.preferences.target_roles, ["后端开发实习生", "AI 应用开发实习生"])
        self.assertIn("profile.school", record.confirmed.user_fields)
        self.assertIn("preferences.target_cities", record.confirmed.user_fields)
        self.assertEqual(record.confirmed.profile.school.evidence, "")
        confirmed_markdown = " ".join(item.value for item in self.at.tabs[1].markdown)
        confirmed_text = " ".join(item.value for item in self.at.tabs[1].text)
        confirmed_captions = " ".join(item.value for item in self.at.tabs[1].caption)
        self.assertIn("云杉大学", confirmed_text)
        self.assertIn("来源：用户提供", confirmed_captions)
        self.assertIn("已由用户确认", confirmed_captions)
        self.assertNotIn("待核对", confirmed_captions)
        self.assertIn("求职意向", confirmed_markdown)
        self.assertIn("后端开发实习生、AI 应用开发实习生", confirmed_text)

        # 修改已确认草稿会保留原快照但取消当前确认，必须再次确认。
        button(self.at, "取消确认，保留草稿").click().run()
        self.assertIsNone(self.at.session_state["resume_record"].confirmed)
        self.assertEqual(self.at.session_state["resume_record"].draft_profile.school.value, "云杉大学")
        self.at.checkbox[0].check().run()
        button(self.at, "保存并确认画像").click().run()
        self.assertIsNotNone(self.at.session_state["resume_record"].confirmed)
        input_with_label(self.at, "学校").set_value("又修改的学校")
        button(self.at, "保存修正").click().run()
        record = self.at.session_state["resume_record"]
        self.assertIsNone(record.confirmed)
        self.assertEqual(record.draft_profile.school.value, "又修改的学校")
        self.assertEqual(record.draft_profile.school.evidence, "")
        self.assertIn("尚未确认", " ".join(item.value for item in self.at.tabs[1].info))

    def test_clear_resume_and_source_switch_keep_no_old_draft(self):
        self.import_text()
        button(self.at, "清空当前会话中的简历").click().run()
        self.assertIsNone(self.at.session_state["resume_record"])
        self.assertNotIn("当前简历", " ".join(item.value for item in self.at.subheader))
        # 清空后输入版本已刷新，旧输入不会随当前简历继续显示。
        self.assertIn(self.at.text_area[0].value, (None, ""))
        self.at.radio[0].set_value("上传 PDF").run()
        self.assertEqual(len(self.at.file_uploader), 1)
        self.assertEqual(self.at.session_state["resume_record"], None)


if __name__ == "__main__":
    unittest.main()

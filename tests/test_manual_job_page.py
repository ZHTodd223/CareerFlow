"""P2-02-F 页面回归：AppTest 驱动真实手动导入页面脚本，模型替身保证离线。"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from career.pages.job_import import LIBRARY_KEY, RECORD_KEY
from career.jobs.manual_job_models import ImportRecord, JobDraft, ManualJobNotice, ManualJobStore
from career.jobs.manual_job_service import ManualJobService
from tests.test_manual_job import JD, FakeJobModel, extraction_values

PAGE = (
    "import streamlit as st\n"
    "from career.pages.job_import import render_job_import_page\n"
    "render_job_import_page()\n"
)


def button(at, label):
    matches = [x for x in at.button if x.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一按钮 {label!r}；实际 {[x.label for x in at.button]}")
    return matches[0]


def field(at, label):
    matches = [x for x in at.text_input if x.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一文本框 {label!r}；实际 {[x.label for x in at.text_input]}")
    return matches[0]


def area(at, label):
    matches = [x for x in at.text_area if x.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一文本域 {label!r}；实际 {[x.label for x in at.text_area]}")
    return matches[0]


def texts(at):
    out = []
    for kind in ("caption", "markdown", "info", "warning", "error", "success", "subheader", "header", "text"):
        out.extend(str(x.value) for x in getattr(at, kind))
    return "\n".join(out)


class ManualImportPageTests(unittest.TestCase):
    def setUp(self):
        self.model = FakeJobModel()
        self.service_factory = patch(
            "career.pages.job_import.ManualJobService",
            side_effect=lambda: ManualJobService(model=self.model),
        )
        self.service_factory.start()
        self.addCleanup(self.service_factory.stop)
        self.at = AppTest.from_string(PAGE).run(timeout=20)
        self.assertEqual(list(self.at.exception), [])
        self.assertEqual(list(self.at.error), [])

    def preview(self, jd=JD, title="", origin="", company="", url=""):
        area(self.at, "粘贴完整 JD 文本").set_value(jd)
        if title:
            field(self.at, "岗位名称（可选）").set_value(title)
        if origin:
            field(self.at, "招聘来源（可选）").set_value(origin)
        if company:
            field(self.at, "公司（可选）").set_value(company)
        if url:
            field(self.at, "原始链接（可选）").set_value(url)
        button(self.at, "预览原文").click().run()
        self.assertEqual(list(self.at.exception), [])

    def authorize(self):
        self.at.checkbox[0].check().run()
        button(self.at, "同意并发送至模型，生成待确认草稿").click().run()
        self.assertEqual(list(self.at.exception), [])

    def extract(self):
        self.preview()
        self.authorize()

    def confirm(self, *, acknowledge=True):
        if acknowledge:
            self.at.checkbox[0].check().run()
        button(self.at, "确认生成手动岗位").click().run()
        self.assertEqual(list(self.at.exception), [])

    def test_initial_page_is_simple_paste_preview_and_saved_view_without_model_or_search(self):
        text = texts(self.at)
        self.assertIn("导入岗位", text)
        self.assertIn("粘贴完整 JD 文本", [x.label for x in self.at.text_area])
        self.assertIn("仅支持手动粘贴文本", text)
        self.assertEqual(self.at.file_uploader, [])
        self.assertEqual(self.model.calls, 0)
        self.assertIsNone(self.at.session_state[RECORD_KEY])
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
        self.assertEqual([x.label for x in self.at.button], ["预览原文"])
        self.assertIn("尚未确认导入岗位", text)
        self.assertIn("不写入数据库或远程搜索来源", text)

    def test_preview_is_local_cleaned_and_consent_disabled_until_checked(self):
        self.preview(jd=" \r\n" + JD + "\t  \n", title="初始标题", origin="官网", company="初始公司",
                     url="https://jobs.example.invalid/src/1")
        record = self.at.session_state[RECORD_KEY]
        self.assertIsInstance(record, ImportRecord)
        self.assertFalse(record.extracted)
        self.assertIsNone(record.confirmed)
        self.assertNotIn("\r", record.cleaned_text)
        self.assertIn("整理招聘数据，每周到岗3天。", record.cleaned_text)
        self.assertEqual(record.user_title, "初始标题")
        self.assertEqual(record.user_url, "https://jobs.example.invalid/src/1")
        self.assertEqual(self.model.calls, 0)
        self.assertIn("尚未发送给模型", texts(self.at))
        self.assertEqual(area(self.at, "清洗后 JD 原文（只读）").value, record.cleaned_text)
        self.assertTrue(button(self.at, "同意并发送至模型，生成待确认草稿").disabled)
        self.assertFalse(self.at.checkbox[0].value)
        self.assertIn("外部聊天模型", texts(self.at))
        # reruns and opening the preview do not invoke model or grant consent
        self.at.run()
        self.assertEqual(self.model.calls, 0)
        self.assertFalse(self.at.checkbox[0].value)
        self.assertTrue(button(self.at, "同意并发送至模型，生成待确认草稿").disabled)
        self.at.expander[1].run() if len(self.at.expander) > 1 else None
        self.assertEqual(self.model.calls, 0)

    def test_extraction_after_consent_display_draft_then_edit_confirm_and_library(self):
        self.extract()
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(self.model.schema.__name__, "JobExtraction")
        record = self.at.session_state[RECORD_KEY]
        self.assertTrue(record.extracted)
        self.assertIsNone(record.confirmed)
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
        self.assertIn("数据开发实习生", texts(self.at))
        self.assertEqual(field(self.at, "岗位名称").value, "数据开发实习生")
        self.assertEqual(field(self.at, "公司").value, "示例青禾科技有限公司")
        self.assertEqual(field(self.at, "工作城市（用顿号或逗号分隔）").value, "成都")
        self.assertEqual(field(self.at, "招聘类型原始标签（用顿号分隔）").value, "实习生")
        self.assertEqual(area(self.at, "岗位职责（可编辑）").value, "整理招聘数据，每周到岗3天。")
        self.assertEqual(area(self.at, "任职要求（可编辑）").value, "本科，2027年毕业。")
        self.assertEqual(field(self.at, "截止日期（YYYY-MM-DD）").value, "2026-12-31")
        self.assertEqual(field(self.at, "有效期说明（原文，不是日期）").value, "招满即止。")
        # multiple tabs and no saved Job before explicit final confirmation.
        self.assertEqual([x.label for x in self.at.tabs], ["编辑与确认", "已确认快照"])
        self.assertIn("尚未确认", texts(self.at))
        self.assertIn("模型输出只是草稿", texts(self.at))
        # rerun, multi-select change, expander do not re-call LLM.
        self.at.run()
        self.model.result = extraction_values(title={"value": "不应再调用", "evidence": ""})
        self.at.run()
        self.at.multiselect[0].select("full_time").run()
        self.at.run()
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])

        # Edits with no acknowledgement are refused; draft not replaced / no fake Job.
        field(self.at, "岗位名称").set_value("数据实习生（用户修订）")
        field(self.at, "最低学历（原文措辞）").set_value("硕士")
        field(self.at, "工作城市（用顿号或逗号分隔）").set_value("成都、重庆")
        field(self.at, "原始链接（可选，http/https）").set_value("https://jobs.example.invalid/edited/2")
        field(self.at, "招聘来源").set_value("官网招聘页")
        self.at.multiselect[0].select("intern").run()
        self.confirm(acknowledge=False)
        self.assertIn("请勾选确认", texts(self.at))
        self.assertIsNone(self.at.session_state[RECORD_KEY].confirmed)
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
        self.assertEqual(self.model.calls, 1)

        self.confirm()
        record = self.at.session_state[RECORD_KEY]
        library = self.at.session_state[LIBRARY_KEY]
        self.assertEqual(len(library.jobs), 1)
        job = library.jobs[0]
        self.assertIsNotNone(record.confirmed)
        self.assertEqual(job.title, "数据实习生（用户修订）")
        self.assertEqual(job.company, "示例青禾科技有限公司")
        self.assertEqual(job.cities, ["成都", "重庆"])
        self.assertEqual(job.degree_min, "硕士")
        self.assertEqual(job.source, "manual")
        self.assertEqual(job.source_job_id, record.record_id)
        self.assertEqual(job.source_url, "https://jobs.example.invalid/edited/2")
        self.assertIsNone(job.apply_url)
        self.assertIsNone(job.detail_url)
        self.assertIsNone(job.observed_at)
        self.assertEqual(job.freshness.value, "unknown")
        self.assertEqual(job.status.value, "unknown")
        self.assertEqual(job.recruit_types, record.draft.recruit_types)
        self.assertNotIn("degree_min", record.draft.evidence)
        self.assertNotIn("title", record.draft.evidence)
        self.assertTrue(record.draft.evidence.get("requirements"))
        self.assertEqual(self.model.calls, 1)
        confirmed_text = "\n".join(str(x.value) for x in self.at.tabs[1].markdown) + "\n" + texts(self.at)
        self.assertIn("时效：时效未知", confirmed_text)
        self.assertIn("状态：状态未知", confirmed_text)
        self.assertIn("观测时间：未提供", confirmed_text)
        self.assertIn("投递入口", confirmed_text)
        # AppTest does not expose link_button as a high-level element; check the stream event protos if available or
        # rely on service field assertions above plus blocked/non-HTTP links never becoming buttons.
        links = [getattr(x, "proto", None) for x in self.at.get("link_button")]
        if links:
            self.assertEqual(len([x for x in links if x.label == "原始链接"]), 2)
        # Editing a confirmed field invalidates only the active confirmation; stored snapshot persists until re-confirmed.
        field(self.at, "最低学历（原文措辞）").set_value("博士")
        button(self.at, "保存修正").click().run()
        record = self.at.session_state[RECORD_KEY]
        self.assertEqual(record.draft.degree_min, "博士")
        self.assertIsNone(record.confirmed)
        self.assertEqual(len(self.at.session_state[LIBRARY_KEY].jobs), 1)
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs[0].degree_min, "硕士")
        self.assertEqual(self.model.calls, 1)
        # Reconfirm updates the same library UUID in place.
        self.confirm()
        self.assertEqual(len(self.at.session_state[LIBRARY_KEY].jobs), 1)
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs[0].degree_min, "博士")
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs[0].source_job_id, record.record_id)
        self.assertEqual(self.model.calls, 1)
        # viewing does not call model or create extra jobs; deletion only affects the library.
        self.at.run()
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(len(self.at.session_state[LIBRARY_KEY].jobs), 1)
        button(self.at, "删除已导入岗位").click().run()
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
        self.assertIsNotNone(self.at.session_state[RECORD_KEY])
        self.assertEqual(self.model.calls, 1)
        self.assertIn("已从当前会话删除", texts(self.at))

    def test_failed_model_or_bad_output_keeps_jd_and_unconfirmed_blank_state(self):
        for fail in (FakeJobModel(error=RuntimeError("synthetic-private-error")), FakeJobModel("wrong output")):
            with self.subTest():
                self.at = AppTest.from_string(PAGE).run(timeout=20)
                self.model = fail
                self.preview(jd=JD, title="补全标题", company="示例公司")
                self.authorize()
                self.assertTrue(self.model.calls == 1)
                record = self.at.session_state[RECORD_KEY]
                self.assertFalse(record.extracted)
                self.assertIsNone(record.confirmed)
                self.assertEqual(record.cleaned_text, JD.strip())
                self.assertEqual(record.draft, JobDraft())
                self.assertEqual(record.issues, [])
                self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
                error_text = " ".join(x.value for x in self.at.error) + " " + " ".join(x.value for x in self.at.warning)
                self.assertTrue("JD 结构化提取失败" in error_text or "模型未返回有效的结构化 JD 结果" in error_text)
                # The preview is a read-only text_input text_area (not in `texts()`), preserve it exactly.
                self.assertEqual(area(self.at, "清洗后 JD 原文（只读）").value, JD.strip())
                self.assertNotIn("synthetic-private-error", error_text)
                self.assertEqual(list(self.at.exception), [])
                self.assertFalse(button(self.at, "同意并发送至模型，生成待确认草稿").disabled)

    def test_empty_or_too_long_input_and_invalid_url_show_safe_errors_without_model(self):
        for jd in ("", " \n\t "):
            self.preview(jd=jd)
            self.assertIn("请粘贴非空的 JD 文本", " ".join(x.value for x in self.at.error))
            self.assertIsNone(self.at.session_state[RECORD_KEY])
            self.assertEqual(self.model.calls, 0)
        self.preview(jd="甲" * 30_001)
        self.assertIn("超过 30000 字符上限", " ".join(x.value for x in self.at.error))
        self.assertIsNone(self.at.session_state[RECORD_KEY])
        self.assertEqual(self.model.calls, 0)
        self.preview(jd=JD, url="javascript:alert(1)")
        self.assertIn("仅支持带主机名的 http(s)", " ".join(x.value for x in self.at.error))
        self.assertIsNone(self.at.session_state[RECORD_KEY])
        self.assertEqual(self.model.calls, 0)
        # no HTTP fetching happens for valid URL in preview
        with patch("httpx.Client.get", side_effect=AssertionError("不得抓取 JD URL")):
            self.preview(jd=JD, url="https://jobs.example.invalid/valid")
        self.assertIsNotNone(self.at.session_state[RECORD_KEY])
        self.assertEqual(self.model.calls, 0)

    def test_evidence_warnings_shown_and_invalid_facts_removed_before_confirm(self):
        values = extraction_values(
            title={"value": "AI总裁", "evidence": "岗位：数据开发实习生（成都）"},
            company={"value": "虚构公司", "evidence": "原文找不到这句话"},
        )
        self.model.result = values
        self.extract()
        record = self.at.session_state[RECORD_KEY]
        self.assertEqual(record.draft.title, "")
        self.assertEqual(record.draft.company, "")
        self.assertEqual(len(record.issues), 2)
        text = texts(self.at)
        self.assertIn("原文证据校验发现 2 项问题", text)
        issue_text = "\n".join(str(x.value) for x in self.at.text)
        self.assertIn("AI总裁", issue_text)
        self.assertIn("，已留空", issue_text)
        self.assertIn("虚构公司", issue_text)
        self.assertIn("原文找不到这句话", issue_text)
        self.assertEqual(field(self.at, "岗位名称").value, "")
        self.assertEqual(field(self.at, "公司").value, "")
        self.assertNotIn("虚构公司", [x.value for x in self.at.text_input])
        self.assertIsNone(record.confirmed)
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
        self.confirm()
        self.assertIsNone(self.at.session_state[RECORD_KEY].confirmed)
        self.assertIn("补全岗位名称和公司", " ".join(x.value for x in self.at.error))
        self.assertEqual(self.model.calls, 1)

    def test_editing_invalid_date_shows_error_keeps_confirmed_gate_and_does_not_clear_draft(self):
        self.extract()
        self.at.checkbox[0].check().run()
        field(self.at, "截止日期（YYYY-MM-DD）").set_value("not-a-date")
        button(self.at, "确认生成手动岗位").click().run()
        self.assertIn("截止日期请填写 YYYY-MM-DD 格式", " ".join(x.value for x in self.at.error))
        self.assertIsNone(self.at.session_state[RECORD_KEY].confirmed)
        self.assertEqual(self.at.session_state[RECORD_KEY].draft.deadline.isoformat(), "2026-12-31")
        self.assertEqual(self.at.session_state[LIBRARY_KEY].jobs, [])
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(list(self.at.exception), [])

    def test_clear_working_area_keeps_confirmed_library_and_new_inputs(self):
        self.extract()
        self.confirm()
        self.assertEqual(len(self.at.session_state[LIBRARY_KEY].jobs), 1)
        button(self.at, "清空当前工作区").click().run()
        self.assertIsNone(self.at.session_state[RECORD_KEY])
        self.assertEqual(len(self.at.session_state[LIBRARY_KEY].jobs), 1)
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(area(self.at, "粘贴完整 JD 文本").value, "")
        self.assertIsNotNone(self.at.session_state[LIBRARY_KEY].get(self.at.session_state[LIBRARY_KEY].jobs[0].source_job_id))

    def test_navigation_registers_manual_import_while_preserving_existing_pages(self):
        from pathlib import Path
        script = Path("app.py").read_text(encoding="utf-8")
        self.assertIn('st.Page(chat_page, title="对话", icon=":material/chat:", default=True)', script)
        self.assertIn('st.Page(render_job_search_page, title="岗位搜索", icon=":material/search:")', script)
        self.assertIn('st.Page(render_job_import_page, title="导入岗位", icon=":material/edit_note:")', script)
        self.assertIn('st.Page(render_resume_page, title="简历管理", icon=":material/description:")', script)
        self.assertEqual(script.count("st.Page(render_job_import_page"), 1)


if __name__ == "__main__":
    unittest.main()

"""B4 日程页面测试：AppTest 驱动真实页面脚本，使用 B3 内存仓储与合成日程。"""
import unittest

from streamlit.testing.v1 import AppTest

from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.pages.schedule import SCHEDULE_REPO_KEY
from tests.test_mail_page import button, field, visible_text

PAGE = (
    "import streamlit as st\n"
    "from career.pages.schedule import render_schedule_page\n"
    "render_schedule_page()\n"
)


def number_field(at: AppTest, label: str):
    matches = [element for element in at.number_input if element.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一数字输入 {label!r}；实际 {[x.label for x in at.number_input]}")
    return matches[0]


class SchedulePageTests(unittest.TestCase):
    def _add_schedule(self, at: AppTest, *, title: str, start: str, end: str) -> None:
        field(at, "日程标题").set_value(title)
        field(at, "开始日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "开始时间（HH:MM）").set_value(start)
        field(at, "结束日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "结束时间（HH:MM）").set_value(end)
        button(at, "添加日程").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])

    def test_schedule_crud_conflict_detection_and_free_slot_query(self):
        at = AppTest.from_string(PAGE).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertIn("暂无日程", visible_text(at))

        self._add_schedule(at, title="数据结构课程", start="09:00", end="10:00")
        self._add_schedule(at, title="后端面试", start="10:10", end="11:00")
        repository = at.session_state[SCHEDULE_REPO_KEY]
        self.assertEqual([item.title for item in repository.list_all()], ["数据结构课程", "后端面试"])
        self.assertIn("已添加日程。", visible_text(at))
        self.assertIn("后端面试", visible_text(at))

        field(at, "冲突检测开始日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "冲突检测开始时间（HH:MM）").set_value("09:00")
        field(at, "冲突检测结束日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "冲突检测结束时间（HH:MM）").set_value("18:00")
        number_field(at, "冲突检测缓冲（分钟）").set_value(15)
        button(at, "检测时间冲突").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        text = visible_text(at)
        self.assertIn("发现 1 项时间冲突", text)
        self.assertIn("缓冲不足（BUFFER_VIOLATION）", text)
        self.assertIn("数据结构课程", text)
        self.assertIn("后端面试", text)
        self.assertIn("间隔 600 秒", text)
        self.assertIn("要求缓冲 900 秒", text)
        self.assertIn("不足 300 秒", text)
        self.assertNotIn("实际重叠（OVERLAP）", text)

        field(at, "空闲查询开始日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "空闲查询开始时间（HH:MM）").set_value("09:00")
        field(at, "空闲查询结束日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "空闲查询结束时间（HH:MM）").set_value("12:00")
        number_field(at, "最短空闲时长（分钟）").set_value(30)
        number_field(at, "空闲查询缓冲（分钟）").set_value(15)
        button(at, "查询空闲时段").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        text = visible_text(at)
        self.assertIn("找到 1 段空闲时段", text)
        self.assertIn("11:15 +0800", text)
        self.assertIn("12:00 +0800", text)
        self.assertIn("2700 秒", text)

        edit_title = [
            item for item in at.text_input
            if item.label == "修改标题" and item.value == "数据结构课程"
        ]
        self.assertEqual(len(edit_title), 1)
        edit_title[0].set_value("数据结构课程（修改）")
        edit_notes = [item for item in at.text_area if item.label == "修改备注"]
        self.assertEqual(len(edit_notes), 2)
        edit_notes[0].set_value("需要带教材")
        save_buttons = [item for item in at.button if item.label == "保存修改"]
        self.assertEqual(len(save_buttons), 2)
        save_buttons[0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertIn("已保存日程修改。", visible_text(at))
        updated = at.session_state[SCHEDULE_REPO_KEY].get(repository.list_all()[0].item_id)
        self.assertEqual(updated.title, "数据结构课程（修改）")
        self.assertEqual(updated.note, "需要带教材")
        self.assertEqual(updated.kind, ScheduleKind.OTHER)
        self.assertEqual(updated.flexibility, ScheduleFlexibility.NEGOTIABLE)

        delete_buttons = [item for item in at.button if item.label == "删除日程"]
        self.assertEqual(len(delete_buttons), 2)
        delete_buttons[0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("已删除日程。", visible_text(at))
        remaining = at.session_state[SCHEDULE_REPO_KEY].list_all()
        self.assertEqual([item.title for item in remaining], ["后端面试"])


class ScheduleDependencyBoundaryTests(unittest.TestCase):
    """静态检查：日程核心不反向依赖页面/装配，旧页面之间不互相导入。"""

    def _imports(self, relative_path: str) -> set[str]:
        import ast
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / relative_path
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
            elif isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
        return names

    def test_schedule_core_has_no_reverse_dependencies(self):
        forbidden = {
            "career.business_services",
            "career.pages.state",
            "career.pages.schedule",
            "career.pages.planning",
            "career.api.app",
        }
        core_modules = (
            "career/schedule/service.py",
            "career/schedule/repository.py",
            "career/schedule/mysql_repository.py",
            "career/schedule/course_repository.py",
            "career/schedule/course_service.py",
            "career/schedule/mail_service.py",
        )
        for module in core_modules:
            with self.subTest(module=module):
                self.assertFalse(self._imports(module) & forbidden)

    def test_legacy_pages_do_not_import_each_other(self):
        self.assertNotIn("career.pages.planning", self._imports("career/pages/schedule.py"))
        self.assertNotIn("career.pages.schedule", self._imports("career/pages/planning.py"))


if __name__ == "__main__":
    unittest.main()

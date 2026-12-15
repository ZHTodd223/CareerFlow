"""真实模型集成测试，默认跳过；需要可用的 CHAT 配置和网络。

运行（PowerShell）：
    $env:RUN_RESUME_LIVE_TESTS = "1"
    uv run python -m unittest tests.test_resume_live -v

这些测试使用仓库内的虚构简历，不打印模型请求、完整简历或 API 密钥。
"""
import os
import unittest

from career.resume_service import ResumeService

from tests.test_resume import FIXTURES


@unittest.skipUnless(
    os.environ.get("RUN_RESUME_LIVE_TESTS") == "1",
    "真实模型测试默认跳过；设置 RUN_RESUME_LIVE_TESTS=1 后运行",
)
class LiveResumeTests(unittest.TestCase):
    def extract_fixture(self, name):
        service = ResumeService()
        path = FIXTURES / name
        record = service.load_file(name, path.read_bytes())
        result = service.extract(record)
        self.assertTrue(result.extracted)
        self.assertIsNone(result.confirmed)
        self.assertEqual(result.issues, [])
        return result

    def test_pdf_a_with_real_configured_model(self):
        result = self.extract_fixture("synthetic_resume_a.pdf")
        profile = result.draft_profile
        self.assertEqual(profile.name.value, "林知夏")
        self.assertEqual(profile.school.value, "青禾理工大学")
        self.assertEqual(profile.major.value, "计算机科学与技术")
        self.assertEqual(profile.grade.value, "大三")
        self.assertEqual(profile.work_experience_years.value, "")
        self.assertEqual({skill.name for skill in profile.skills}, {"Python", "SQL", "Git", "Linux"})
        self.assertEqual({project.name for project in profile.projects}, {"课程问答助手", "实验数据整理脚本"})
        self.assertEqual(result.draft_preferences.target_cities, ["杭州", "上海"])
        self.assertEqual(result.draft_preferences.availability, "2027年7月")
        # 真实模型测试同样检查每项证据逐字存在，且没有把证据存在等同于正确。
        for skill in profile.skills:
            self.assertIn(skill.evidence, result.cleaned_text)
            self.assertIn(skill.name, skill.evidence)
        for project in profile.projects:
            self.assertIn(project.evidence, result.cleaned_text)
            self.assertIn(project.description, project.evidence)

    def test_pdf_b_special_names_with_real_configured_model(self):
        result = self.extract_fixture("synthetic_resume_b.pdf")
        profile = result.draft_profile
        self.assertEqual(profile.name.value, "周予安")
        self.assertEqual(profile.school.value, "云杉大学")
        self.assertEqual(profile.major.value, "软件工程")
        self.assertEqual(profile.grade.value, "大四")
        self.assertEqual(profile.work_experience_years.value, "")
        skills = {skill.name for skill in profile.skills}
        for name in ("TypeScript", "React", "Vue.js", "Node.js", "C++", "C#", ".NET", "Git", "Docker"):
            self.assertIn(name, skills)
        self.assertEqual(result.draft_preferences.target_roles, ["前端开发实习生"])
        self.assertEqual(result.draft_preferences.target_cities, ["成都"])
        self.assertIn("每周可到岗4天", result.draft_preferences.availability)


if __name__ == "__main__":
    unittest.main()

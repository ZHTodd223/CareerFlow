"""P6-A 审查补充：演示岗位样例/匹配场景与启动前 MySQL 元数据校验（离线）。"""
from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch

from career.db.session import MySQLConfig
from career.demo_jobs import (
    DEMO_JOBS_PATH,
    DEMO_JOB_BANNER,
    build_demo_jobs,
    job_record_id,
    load_demo_job_specs,
)
from career.demo_seed import (
    DEMO_META_OWNER,
    DEMO_SEED_VERSION,
    validate_demo_seed_meta,
    verify_demo_database_meta,
)
from career.matching.models import PreferenceKind, MatchVerdict
from career.matching.service import MatchingService
from career.schemas import ConfirmedResume, JobPreferences, ResumeProfile

AS_OF = date(2026, 12, 21)
EXPECTED_IDS = [
    "manual:b52c24fb-5e13-55fd-afe0-50486fe6771b",
    "manual:c61f32be-8f40-5fa7-818e-4dec557bbbe2",
    "manual:6778f063-d2c2-5f25-b6be-7c3f3d693d9c",
    "manual:429a3ae1-68f8-5bb7-b9c2-4b21c82054ac",
    "manual:230712d1-d510-598c-8093-683f51c85819",
]


def _demo_resume() -> ConfirmedResume:
    # 与 demo/assets/synthetic_resume_a.pdf 页面确认后的主观意向一致的合成画像；
    # 匹配判定只读取 preferences，其余简历事实不参与硬条件判定。
    return ConfirmedResume(
        profile=ResumeProfile(),
        preferences=JobPreferences(
            target_roles=["AI 应用开发实习生"],
            target_cities=["杭州", "上海"],
            availability="2027年7月",
        ),
        confirmed_at=datetime(2026, 12, 20, 22, 42, 53, tzinfo=timezone.utc),
    )


class FakeCursor:
    def __init__(self, rows, error=None):
        self.rows = rows
        self.error = error
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        if self.error is not None:
            raise self.error

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows, error=None):
        self.cursor_instance = FakeCursor(rows, error)
        self.closed = False
        self.connect_calls = []

    def cursor(self):
        return self.cursor_instance

    def close(self):
        self.closed = True


def _meta(**overrides):
    meta = {"owner": DEMO_META_OWNER, "status": "complete", "seed_version": DEMO_SEED_VERSION, "synthetic": "1"}
    meta.update(overrides)
    return meta


class DemoJobSampleTests(unittest.TestCase):
    def test_asset_has_four_to_six_clearly_synthetic_manual_format_specs(self):
        specs = load_demo_job_specs()
        self.assertEqual(len(specs), 5)
        self.assertTrue(all("合成" in item["company"] for item in specs))
        self.assertTrue(all(item["slug"] for item in specs))
        self.assertTrue(DEMO_JOBS_PATH.is_file())

    def test_builds_confirmed_manual_snapshots_with_relative_dates(self):
        snapshots = build_demo_jobs(AS_OF)
        self.assertEqual(len(snapshots), 5)
        self.assertEqual([item.job.identity for item in snapshots], EXPECTED_IDS)
        self.assertEqual(
            [item.job.source_job_id for item in snapshots],
            [job_record_id(item["slug"]) for item in load_demo_job_specs()],
        )
        for item in snapshots:
            self.assertEqual(item.job.source, "manual")
            self.assertIn("合成", item.job.company)
            self.assertIn(DEMO_JOB_BANNER, item.jd_text)
            self.assertIn("非真实招聘", item.jd_text)
            self.assertEqual(item.draft.origin, "P6-A 合成演示岗位（虚构，非真实招聘）")
            self.assertEqual(item.draft.title, item.job.title)
            self.assertTrue(item.jd_text.startswith(DEMO_JOB_BANNER))
        self.assertEqual(
            [item.job.deadline for item in snapshots],
            [date(2027, 1, 4), date(2026, 12, 31), date(2026, 12, 20), None, date(2026, 12, 28)],
        )
        # Relative dates shift by a day when the demo day shifts; deadline-less stays None.
        next_day = build_demo_jobs(date(2026, 12, 22))
        for current, following in zip(snapshots, next_day):
            if current.job.deadline is not None:
                self.assertEqual(
                    (following.job.deadline - current.job.deadline).days, 1
                )

    def test_jobs_cover_match_hard_fail_preference_and_unknown_scenarios(self):
        jobs = [item.job for item in build_demo_jobs(AS_OF)]
        batch = MatchingService().match(_demo_resume(), jobs, as_of=AS_OF)
        self.assertEqual(batch.total_candidates, 5)
        matches = {match.job.identity: match for match in batch.matches}
        match_core = matches[EXPECTED_IDS[0]]
        self.assertTrue(match_core.hard_pass)
        self.assertEqual(match_core.preference_mismatches, [])
        self.assertIn(("deadline", MatchVerdict.PASS), [(c.kind.value, c.verdict) for c in match_core.criteria])
        self.assertIn(("degree", MatchVerdict.UNKNOWN), [(c.kind.value, c.verdict) for c in match_core.criteria])

        city_pref = matches[EXPECTED_IDS[1]]
        self.assertTrue(city_pref.hard_pass)
        self.assertEqual([item.kind for item in city_pref.preference_mismatches], [PreferenceKind.CITY])

        expired = matches[EXPECTED_IDS[2]]
        self.assertFalse(expired.hard_pass)
        self.assertIn(("deadline", MatchVerdict.FAIL), [(c.kind.value, c.verdict) for c in expired.criteria])
        self.assertEqual(expired.preference_mismatches, [])

        incomplete = matches[EXPECTED_IDS[3]]
        self.assertTrue(incomplete.hard_pass)
        self.assertEqual(incomplete.preference_mismatches, [])
        verdicts = {c.kind.value: c.verdict for c in incomplete.criteria}
        self.assertEqual(verdicts, {"degree": MatchVerdict.UNKNOWN, "grad_year": MatchVerdict.UNKNOWN})
        self.assertTrue(any("待确认" in gap for gap in incomplete.gaps))

        near_title = matches[EXPECTED_IDS[4]]
        self.assertTrue(near_title.hard_pass)
        self.assertEqual([item.kind for item in near_title.preference_mismatches], [PreferenceKind.TARGET_ROLE])

        self.assertEqual(sum(1 for item in matches.values() if not item.hard_pass), 1)


class DemoMetaGateTests(unittest.TestCase):
    def test_valid_meta_accepted(self):
        validate_demo_seed_meta(_meta())

    def test_missing_or_invalid_owner_status_version_or_synthetic_rejected(self):
        bad_cases = [
            {},
            _meta(owner="someone-else"),
            _meta(status="in_progress"),
            _meta(status=""),
            _meta(seed_version="p6a-demo-v0"),
            _meta(seed_version=""),
            _meta(synthetic="0"),
        ]
        for meta in bad_cases:
            with self.subTest(meta=meta):
                with self.assertRaises(ValueError):
                    validate_demo_seed_meta(meta)

    def test_verify_reads_only_actual_meta_table_and_validates(self):
        fake = FakeConnection([
            {"seed_key": "owner", "seed_value": DEMO_META_OWNER},
            {"seed_key": "status", "seed_value": "complete"},
            {"seed_key": "seed_version", "seed_value": DEMO_SEED_VERSION},
            {"seed_key": "synthetic", "seed_value": "1"},
        ])
        config = MySQLConfig(host="127.0.0.1", port=1, user="u", password="p", database="careerflow_demo")
        with patch("career.demo_seed._mysql_connection", return_value=fake) as connect:
            result = verify_demo_database_meta(config)
        self.assertEqual(result["owner"], DEMO_META_OWNER)
        self.assertEqual(result["status"], "complete")
        self.assertTrue(fake.closed)
        connect.assert_called_once()
        self.assertEqual(fake.cursor_instance.executed[0][0], "SELECT seed_key, seed_value FROM p6a_demo_seed_meta")
        self.assertTrue(fake.cursor_instance.executed[0][0].lstrip().upper().startswith("SELECT"))

    def test_verify_rejects_bad_meta_and_closes_read(self):
        for bad in (_meta(owner="other"), _meta(status="in_progress"), _meta(seed_version="old")):
            rows = [{"seed_key": key, "seed_value": value} for key, value in bad.items()]
            fake = FakeConnection(rows)
            config = MySQLConfig(host="127.0.0.1", port=1, user="u", password="p", database="careerflow_demo")
            with self.subTest(bad=bad):
                with patch("career.demo_seed._mysql_connection", return_value=fake):
                    with self.assertRaises(ValueError):
                        verify_demo_database_meta(config)
                self.assertTrue(fake.closed)

    def test_verify_rejects_missing_table_or_connection_read_error(self):
        fake = FakeConnection([], error=RuntimeError("table missing"))
        config = MySQLConfig(host="127.0.0.1", port=1, user="u", password="p", database="careerflow_demo")
        with patch("career.demo_seed._mysql_connection", return_value=fake):
            with self.assertRaises(ValueError):
                verify_demo_database_meta(config)
        self.assertTrue(fake.closed)

        config_bad_name = MySQLConfig(host="127.0.0.1", port=1, user="u", password="p", database="careerflow")
        with self.assertRaises(ValueError):
            verify_demo_database_meta(config_bad_name)


class ManualJobAgentWiringTests(unittest.TestCase):
    def test_app_sync_makes_confirmed_manual_jobs_visible_to_agent_matching_state(self):
        from streamlit.testing.v1 import AppTest

        script = (
            "import streamlit as st\n"
            "from datetime import date\n"
            "from app import _sync_tool_context\n"
            "from agent.react_agent import ReactAgent\n"
            "from career.agent_tools.session_state import ToolSessionStore\n"
            "from career.demo_jobs import build_demo_jobs\n"
            "from career.jobs.manual_job_models import ManualJobStore\n"
            "st.session_state['manual_job_store'] = ManualJobStore(build_demo_jobs(date(2026, 12, 21)))\n"
            "store = ToolSessionStore()\n"
            "agent = object.__new__(ReactAgent)\n"
            "agent.session_store = store\n"
            "_sync_tool_context(agent, 'chat-demo')\n"
            "state = store.for_session('chat-demo')\n"
            "st.session_state['job_ids'] = [j.identity for j in state.jobs()]\n"
        )
        at = AppTest.from_string(script, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.session_state["job_ids"]), EXPECTED_IDS)

if __name__ == "__main__":
    unittest.main()

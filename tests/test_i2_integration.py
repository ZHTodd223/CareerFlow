"""I2 集成关键测试：页面导航、会话服务复用、统一装配与真实 MySQL 双向读写。

默认只用 memory、合成简历/岗位与 Fake Model；真实 MySQL 测试仅在 RUN_MYSQL_TESTS=1
且 CAREERFLOW_MYSQL_DATABASE 以 _test 结尾的隔离测试库运行时执行。测试开始会重建
该专用测试库中的 A2 四张表，不触碰非测试库，不使用真实简历/岗位或真实模型额度。
"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT, require_mysql_test_database
import builtins
import os
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from career.agent_tools.session_state import ToolSessionStore
from career.api.app import create_app
from career.api.deps import build_services
from career.api.trusted_inputs import ToolSessionMaterialContextProvider
from career.business_services import (
    BusinessServices,
    build_business_services,
)
from career.business_state import BUSINESS_SERVICES_KEY
from career.db.models import ApplicationStatus
from career.db.session import MySQLConfig, MySQLDatabase
from career.jobs.exploration_models import job_snapshot_hash
from career.jobs.manual_job_models import ManualJobStore
from career.materials.service import MaterialService
from career.ui import md
from career.workflows.state import ApprovalDecision
from config import Settings
from tests.test_db_mysql import (
    FakeMaterialModel,
    _feedback_schema_statements,
    _schema_statements,
    make_job,
    make_resume,
)
from tests.test_materials_page import (
    ACK_LABEL,
    CONSENT_LABEL,
    button,
    checkbox,
    make_resume_record,
    make_search_state,
    selectbox,
    visible_text,
)

MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
APPROVAL_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "career" / "db" / "approval_schema.sql"
)


def _approval_schema_statements() -> list[str]:
    lines = [
        line
        for line in APPROVAL_SCHEMA_PATH.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]

NAV_SCRIPT = (
    "import streamlit as st\n"
    "import app\n"
    "from career.business_state import BUSINESS_SERVICES_KEY, get_business_services\n"
    "pages = app.build_app_pages()\n"
    "st.session_state.i2_titles = [page.title for page in pages]\n"
    "st.session_state.i2_hashes = {page.title: page._script_hash for page in pages}\n"
    "first = get_business_services()\n"
    "second = get_business_services()\n"
    "st.session_state.i2_services_same = (\n"
    "    first is second and first is st.session_state[BUSINESS_SERVICES_KEY]\n"
    ")\n"
)

# AppTest 脚本可能以 tests.test_i2_integration 或 test_i2_integration 导入本模块；
# 用内置模块上的属性共享场景，避免 unittest discover 下出现两份模块/两个空字典。
_MYSQL_SCENE_ATTR = "_careerflow_i2_mysql_scene"
COMBINED_MYSQL_PAGE = (
    "from tests.test_i2_integration import seed_i2_mysql_scene\n"
    "seed_i2_mysql_scene()\n"
    "from career.application_page import render_application_page\n"
    "from career.materials_page import render_materials_page\n"
    "render_application_page()\n"
    "render_materials_page()\n"
)


def _set_scene(scene: dict) -> None:
    setattr(builtins, _MYSQL_SCENE_ATTR, scene)


def _clear_scene() -> None:
    if hasattr(builtins, _MYSQL_SCENE_ATTR):
        delattr(builtins, _MYSQL_SCENE_ATTR)


def _get_scene() -> dict:
    return getattr(builtins, _MYSQL_SCENE_ATTR, {})


def seed_i2_mysql_scene() -> None:
    """把当前测试装配的 MySQL 服务与合成会话数据放进 AppTest 会话（仅一次）。"""
    import streamlit as st

    if st.session_state.get("_i2_mysql_scene_seeded"):
        return
    scene = _get_scene()
    if not scene:
        raise RuntimeError("I2 MySQL 页面场景尚未装配")
    st.session_state["resume_record"] = make_resume_record(scene["resume"])
    st.session_state["manual_job_store"] = ManualJobStore()
    st.session_state["job_search_state"] = make_search_state(scene["jobs"])
    st.session_state[BUSINESS_SERVICES_KEY] = scene["services"]
    st.session_state["_i2_mysql_scene_seeded"] = True


class I2MemoryIntegrationTests(TestCase):
    def test_app_navigation_registers_materials_application_pages_and_reuses_session_services(self):
        at = AppTest.from_string(NAV_SCRIPT, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        self.assertEqual(
            at.session_state["i2_titles"],
            [
                "对话",
                "岗位搜索",
                "导入岗位",
                "简历管理",
                "求职材料",
                "投递记录",
                "求职复盘",
                "邮件",
                "日程",
                "日程规划",
            ],
        )
        self.assertTrue(at.session_state["i2_services_same"])
        services = at.session_state[BUSINESS_SERVICES_KEY]
        self.assertIsInstance(services, BusinessServices)
        self.assertEqual(services.favorites.list_by_user(), [])
        hashes = at.session_state["i2_hashes"]
        app_path = str(Path(__file__).resolve().parents[1] / "app.py")

        # 从应用入口通过真实导航页哈希打开「求职材料」页，再在同一会话切到「投递记录」。
        page_at = AppTest.from_file(app_path, default_timeout=30)
        page_at._page_hash = hashes["求职材料"]
        page_at.run()
        self.assertEqual(list(page_at.exception), [])
        self.assertIn("求职材料", visible_text(page_at))
        first_services = page_at.session_state[BUSINESS_SERVICES_KEY]
        self.assertIsInstance(first_services, BusinessServices)
        page_at._page_hash = hashes["投递记录"]
        page_at.run()
        self.assertEqual(list(page_at.exception), [])
        self.assertIn("投递记录", visible_text(page_at))
        self.assertIs(page_at.session_state[BUSINESS_SERVICES_KEY], first_services)

        # 另一个 Streamlit 会话应得到另一套独立 memory 服务，不能宣称跨会话/跨进程共享。
        other_at = AppTest.from_file(app_path, default_timeout=30)
        other_at._page_hash = hashes["投递记录"]
        other_at.run()
        self.assertEqual(list(other_at.exception), [])
        other_services = other_at.session_state[BUSINESS_SERVICES_KEY]
        self.assertIsInstance(other_services, BusinessServices)
        self.assertIsNot(other_services, first_services)

    def test_storage_settings_and_shared_assembly_are_equivalent_for_both_entrypoints(self):
        test_settings = Settings(
            _env_file=None,
            careerflow_storage_backend="mysql",
            careerflow_mysql_host="synthetic-db.invalid",
            careerflow_mysql_port=3307,
            careerflow_mysql_user="i2_test_user",
            careerflow_mysql_password="synthetic-not-a-real-password",
            careerflow_mysql_database="careerflow_i2_test",
        )
        with patch("config.settings", test_settings):
            services = build_business_services()
        # 只检查 Repository 类型，不连接数据库；快速失败可发现错误回退到 memory 的装配。
        from career.db.mysql_repository import (
            MySQLApplicationRepository,
            MySQLFavoriteRepository,
            MySQLMaterialRepository,
        )

        application_repository = services.applications._repository
        material_repository = services.materials._materials
        favorite_repository = services.favorites._repository
        self.assertIsInstance(application_repository, MySQLApplicationRepository)
        self.assertIsInstance(material_repository, MySQLMaterialRepository)
        self.assertIsInstance(favorite_repository, MySQLFavoriteRepository)
        self.assertEqual(application_repository._db.config.database, "careerflow_i2_test")
        self.assertEqual(material_repository._db.config.user, "i2_test_user")
        self.assertEqual(favorite_repository._db.config.port, 3307)
        self.assertNotIn("synthetic-not-a-real-password", repr(application_repository._db.config))

        # A3 既有 build_services 入口仍保留，并委托到同一个公共装配。
        sentinel = object()
        with patch("career.api.deps.build_business_services", return_value=sentinel) as shared:
            self.assertIs(build_services(storage_backend="mysql"), sentinel)
            shared.assert_called_once_with(storage_backend="mysql")

    def test_mysql_failure_is_explicit_and_never_falls_back_to_memory(self):
        from career.db.errors import RepositoryUnavailableError

        failing_config = MySQLConfig(
            host="127.0.0.1",
            port=1,
            user="i2_unavailable",
            password="",
            database="careerflow_i2_unavailable_test",
            connect_timeout=1,
            read_timeout=1,
            write_timeout=1,
        )
        services = build_business_services(
            storage_backend="mysql",
            mysql_config=failing_config,
            material_service=MaterialService(model=FakeMaterialModel()),
        )
        with self.assertRaises(RepositoryUnavailableError) as raised:
            services.applications.list_by_user()
        self.assertIn("无法连接 MySQL", str(raised.exception))

        client = TestClient(create_app(services=services))
        response = client.get("/api/applications")
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(
            response.json()["detail"]["code"], "repository_unavailable"
        )
        self.assertIn("无法连接 MySQL", response.json()["detail"]["message"])

        # 页面读库失败时显示受控错误，仍保持 MySQL 仓储类型，不悄悄创建内存副本。
        _set_scene(
            {
                "services": services,
                "resume": make_resume(),
                "jobs": [make_job("i2-failure-job")],
            }
        )
        try:
            at = AppTest.from_string(COMBINED_MYSQL_PAGE, default_timeout=30).run()
        finally:
            _clear_scene()
        self.assertEqual(list(at.exception), [])
        errors = "\n".join(str(item.value) for item in at.error)
        self.assertIn("读取投递列表失败：无法连接 MySQL", errors)
        self.assertIn("读取投递记录失败：无法连接 MySQL", errors)


@skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class I2MySQLIntegrationTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        require_mysql_test_database(config)
        cls.mysql_config = config
        cls.database = MySQLDatabase(config)
        cls.schema = _schema_statements()

    def setUp(self) -> None:
        _clear_scene()
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        self.approval_checkpoint_path = Path(folder.name) / "approval-checkpoint.db"
        with self.database.transaction() as cursor:
            for table in (
                # application_feedback 有外键指向 applications，必须先删子表；
                # 否则单独运行本测试类（此前跑过 test_db_mysql）会因 DROP applications 失败。
                "application_feedback",
                "application_approval_receipts",
                "application_approval_tasks",
                "application_status_events",
                "materials",
                "job_favorites",
                "applications",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in self.schema:
                cursor.execute(statement)
            for statement in _approval_schema_statements():
                cursor.execute(statement)
            # 页面会读取 application_feedback（有外键指向 applications）；
            # 必须按 feedback_schema.sql 在同一夹具中重建，不能依赖其他测试遗留表。
            for statement in _feedback_schema_statements():
                cursor.execute(statement)

    def tearDown(self) -> None:
        _clear_scene()
        with self.database.transaction() as cursor:
            for table in ("application_approval_receipts", "application_approval_tasks"):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")

    def test_mysql_bidirectional_between_streamlit_pages_and_independent_fastapi_instances(self):
        resume = make_resume()
        page_job = make_job("i2-page-job")
        api_job = make_job("i2-api-job")

        page_model = FakeMaterialModel()
        page_services = build_business_services(
            storage_backend="mysql",
            mysql_config=self.mysql_config,
            material_service=MaterialService(model=page_model),
            approval_checkpoint_path=self.approval_checkpoint_path,
        )
        _set_scene(
            {"services": page_services, "resume": resume, "jobs": [page_job, api_job]}
        )
        at = AppTest.from_string(COMBINED_MYSQL_PAGE, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        self.assertIn("没有符合条件的投递记录", visible_text(at))
        self.assertIs(at.session_state[BUSINESS_SERVICES_KEY], page_services)
        self.assertEqual(len(page_model.calls), 0)

        # Streamlit 投递页创建本地模拟投递 → 同一会话材料页显式授权生成并人工确认。
        button(at, "创建投递记录（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        applications = page_services.applications.list_by_user()
        self.assertEqual(len(applications), 1)
        page_application = applications[0]
        self.assertEqual(page_application.job.identity, page_job.identity)
        self.assertEqual(page_application.status, ApplicationStatus.DRAFT)
        self.assertIn("关联投递记录", visible_text(at))

        checkbox(at, CONSENT_LABEL).check().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(len(page_model.calls), 0)
        button(at, "生成材料草稿").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(len(page_model.calls), 1)
        page_records = page_services.materials.list_by_application(
            page_application.application_id
        )
        self.assertEqual(len(page_records), 1)
        page_material = page_records[0]
        self.assertIsNone(page_material.confirmed)

        checkbox(at, ACK_LABEL).check().run(timeout=30)
        button(at, "确认材料并生成快照").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        confirmed_page_material = page_services.materials.get(page_material.material_id)
        self.assertIsNotNone(confirmed_page_material.confirmed)
        self.assertEqual(
            confirmed_page_material.confirmed.content, page_material.draft.content
        )
        page_text = visible_text(at)
        self.assertIn("已确认材料快照（只读）", page_text)
        self.assertIn("已确认快照（只读）", page_text)
        self.assertEqual(len(page_model.calls), 1)

        # 独立装配的 FastAPI 实例（新的 Service/Repository/MySQLDatabase 实例）读取页面写入。
        api_model = FakeMaterialModel()
        api_services = build_business_services(
            storage_backend="mysql",
            mysql_config=MySQLConfig.from_env(),
            material_service=MaterialService(model=api_model),
            approval_checkpoint_path=self.approval_checkpoint_path,
        )
        self.assertIsNot(api_services.applications, page_services.applications)
        self.assertIsNot(api_services.materials, page_services.materials)
        client = TestClient(create_app(services=api_services))
        listed = client.get("/api/applications")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(
            [item["application_id"] for item in listed.json()],
            [page_application.application_id],
        )
        material_response = client.get(f"/api/materials/{page_material.material_id}")
        self.assertEqual(material_response.status_code, 200, material_response.text)
        self.assertEqual(
            material_response.json()["confirmed"]["content"],
            confirmed_page_material.confirmed.content,
        )

        # 反向：FastAPI 创建投递与材料，Streamlit 同一 MySQL 查询能看到。
        created = client.post(
            "/api/applications",
            json={
                "job": api_job.model_dump(mode="json"),
                "note": "I2 MySQL 反向创建（合成数据）",
                "resume_confirmed_at": resume.confirmed_at.isoformat(),
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        api_application_id = created.json()["application_id"]
        self.assertEqual(created.json()["job"]["source_job_id"], "i2-api-job")
        at.run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("共 2 条投递记录", visible_text(at))
        self.assertIn(md(api_job.identity), visible_text(at))

        # 材料页选择 API 创建的岗位后能看到同一投递记录。
        selectbox(at, "选择目标岗位（来自导入岗位库或搜索结果）").select(
            api_job.identity
        ).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn(md(api_application_id), visible_text(at))

        # 没有可信简历/岗位上下文的独立 FastAPI 应用仍明确拒绝生成，不回退信任客户端输入。
        empty_store_client = TestClient(
            create_app(
                services=api_services,
                trusted_material_provider=ToolSessionMaterialContextProvider(
                    ToolSessionStore()
                ),
            )
        )
        rejected = empty_store_client.post(
            "/api/materials/generate",
            json={
                "session_id": "i2-without-trust",
                "application_id": api_application_id,
                "material_type": "cover_letter",
                "consented": True,
                "expected_resume_confirmed_at": resume.confirmed_at.isoformat(),
                "expected_job_snapshot_hash": job_snapshot_hash(api_job),
            },
        )
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(
            rejected.json()["detail"]["code"], "trusted_material_context_missing"
        )
        self.assertEqual(len(api_model.calls), 0)
        self.assertEqual(
            api_services.materials.list_by_application(api_application_id), []
        )

        # 注入独立测试用可信会话后仍保留显式授权、人工确认与状态机边界。
        trusted_store = ToolSessionStore()
        trusted_client = TestClient(
            create_app(
                services=api_services,
                trusted_material_provider=ToolSessionMaterialContextProvider(trusted_store),
            )
        )
        trusted_session_id = trusted_client.post("/api/assistant/sessions", json={}).json()["id"]
        trusted_state = trusted_store.for_session(trusted_session_id)
        trusted_state.confirmed_resume = resume
        trusted_state.remember_jobs([page_job, api_job])
        trusted_client.app.state.assistant_service.bind_application_session(
            application_id=api_application_id,
            purpose="materials",
            session_id=trusted_session_id,
            job_identity=api_job.identity,
            snapshot_hash=job_snapshot_hash(api_job),
        )
        payload = {
            "session_id": trusted_session_id,
            "application_id": api_application_id,
            "material_type": "cover_letter",
            "consented": True,
            "expected_resume_confirmed_at": resume.confirmed_at.isoformat(),
            "expected_job_snapshot_hash": job_snapshot_hash(api_job),
        }
        without_consent = trusted_client.post(
            "/api/materials/generate", json={**payload, "consented": False}
        )
        self.assertEqual(without_consent.status_code, 403, without_consent.text)
        self.assertEqual(
            without_consent.json()["detail"]["code"], "material_consent_required"
        )
        self.assertEqual(len(api_model.calls), 0)
        self.assertEqual(
            api_services.materials.list_by_application(api_application_id), []
        )

        generated = trusted_client.post("/api/materials/generate", json=payload)
        self.assertEqual(generated.status_code, 201, generated.text)
        self.assertEqual(len(api_model.calls), 1)
        api_material_id = generated.json()["material_id"]
        self.assertIsNone(api_services.materials.get(api_material_id).confirmed)

        without_ack = trusted_client.post(
            f"/api/materials/{api_material_id}/confirm",
            json={
                "acknowledged": False,
                "expected_revision": 0,
                "expected_confirmed_at": None,
            },
        )
        self.assertEqual(without_ack.status_code, 400, without_ack.text)
        self.assertEqual(
            without_ack.json()["detail"]["code"], "material_confirmation_required"
        )
        self.assertIsNone(api_services.materials.get(api_material_id).confirmed)
        confirmed = trusted_client.post(
            f"/api/materials/{api_material_id}/confirm",
            json={
                "acknowledged": True,
                "expected_revision": 0,
                "expected_confirmed_at": None,
            },
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        api_confirmed_material = api_services.materials.get(api_material_id)
        self.assertIsNotNone(api_confirmed_material.confirmed)

        # 页面重跑（不重建服务）能看到 FastAPI 刚写入并确认的材料。
        at.run(timeout=30)
        self.assertEqual(list(at.exception), [])
        page_text = visible_text(at)
        self.assertIn(md(api_material_id), page_text)
        self.assertIn(api_confirmed_material.confirmed.content, page_text)
        self.assertIn("已确认材料快照（只读）", page_text)
        self.assertEqual(len(page_model.calls), 1)

        # 非法状态转换仍被拒绝；合法转换后页面能读取到最新状态。
        invalid = client.patch(
            f"/api/applications/{page_application.application_id}/status",
            json={"status": "offered"},
        )
        self.assertEqual(invalid.status_code, 400, invalid.text)
        self.assertEqual(
            invalid.json()["detail"]["code"], "invalid_application_transition"
        )
        self.assertEqual(
            client.get(f"/api/applications/{page_application.application_id}").json()["status"],
            "draft",
        )
        bypass = client.patch(
            f"/api/applications/{page_application.application_id}/status",
            json={"status": "submitted", "reason": "I2 MySQL 合成验收"},
        )
        self.assertEqual(bypass.status_code, 409, bypass.text)
        self.assertEqual(
            bypass.json()["detail"]["code"], "application_approval_required"
        )
        self.assertEqual(
            client.get(f"/api/applications/{page_application.application_id}").json()["status"],
            "draft",
        )
        pending = page_services.approvals.create_and_start_task(
            application_id=page_application.application_id,
            material_id=page_material.material_id,
        )
        self.assertTrue(pending.run.awaiting_approval)
        approved = page_services.approvals.decide_task(
            pending.task.task_id, ApprovalDecision.APPROVED
        )
        self.assertTrue(approved.executed)
        at.run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("已提交（本地模拟）", visible_text(at))

        # 重新创建 Service（新的 MySQLDatabase 连接配置）与新的 FastAPI 应用实例仍能读回。
        fresh_services = build_business_services(
            storage_backend="mysql",
            mysql_config=MySQLConfig.from_env(),
            material_service=MaterialService(model=FakeMaterialModel()),
            approval_checkpoint_path=self.approval_checkpoint_path,
        )
        persisted_page_app = fresh_services.applications.get(
            page_application.application_id
        )
        persisted_api_app = fresh_services.applications.get(api_application_id)
        self.assertIsNotNone(persisted_page_app)
        self.assertIsNotNone(persisted_api_app)
        self.assertEqual(persisted_page_app.status, ApplicationStatus.SUBMITTED)
        self.assertEqual(persisted_page_app.note, page_application.note)
        self.assertEqual(persisted_api_app.job.identity, api_job.identity)
        persisted_page_material = fresh_services.materials.get(
            page_material.material_id
        )
        persisted_api_material = fresh_services.materials.get(api_material_id)
        self.assertEqual(
            persisted_page_material.confirmed.content,
            confirmed_page_material.confirmed.content,
        )
        self.assertEqual(
            persisted_api_material.confirmed.content,
            api_confirmed_material.confirmed.content,
        )
        self.assertEqual(
            persisted_api_material.application_id, api_application_id
        )
        fresh_client = TestClient(create_app(services=fresh_services))
        self.assertEqual(
            {item["application_id"] for item in fresh_client.get("/api/applications").json()},
            {page_application.application_id, api_application_id},
        )
        with self.database.transaction() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM applications")
            self.assertEqual(int(cursor.fetchone()["n"]), 2)
            cursor.execute("SELECT COUNT(*) AS n FROM materials")
            self.assertEqual(int(cursor.fetchone()["n"]), 2)

        # 两个入口在同一个 Settings 下使用同一 MySQL 配置（不是各自读取不同环境）。
        settings_for_test = Settings(
            _env_file=None,
            careerflow_storage_backend="mysql",
            careerflow_mysql_host=self.mysql_config.host,
            careerflow_mysql_port=self.mysql_config.port,
            careerflow_mysql_user=self.mysql_config.user,
            careerflow_mysql_password=self.mysql_config.password,
            careerflow_mysql_database=self.mysql_config.database,
        )
        with patch("config.settings", settings_for_test):
            api_from_settings = build_services()
            page_from_settings = build_business_services(
                material_service=MaterialService(model=FakeMaterialModel()),
                approval_checkpoint_path=self.approval_checkpoint_path,
            )
        self.assertEqual(
            api_from_settings.applications.get(page_application.application_id).status,
            ApplicationStatus.SUBMITTED,
        )
        self.assertEqual(
            page_from_settings.applications.get(api_application_id).job.identity,
            api_job.identity,
        )
        self.assertEqual(
            page_from_settings.materials.get(api_material_id).confirmed.content,
            api_confirmed_material.confirmed.content,
        )


if __name__ == "__main__":
    import unittest

    unittest.main()

"""A2 Web 主线验收用的隔离后端启动器。

只用于验收/回归：业务库（memory 或 *_test MySQL）、简历/助手/审批检查点/可信岗位登记
全部指向 ``--runtime-dir``，外部模型边界注入本地受控替身，不调用付费模型或真实招聘/邮箱服务。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动隔离的 A2 Web 验收后端")
    parser.add_argument("--runtime-dir", required=True)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--backend", choices=("memory", "mysql"), default="memory")
    parser.add_argument(
        "--reset-mysql",
        action="store_true",
        help="仅重置名称以 _test 结尾的 MySQL 验收库并建表；拒绝操作其他数据库",
    )
    return parser.parse_args()


def _configure_environment(runtime_dir: Path, backend: str) -> None:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    os.environ["CAREERFLOW_SETTINGS_FILE"] = str(runtime_dir / "settings.json")
    os.environ["CAREERFLOW_ASSISTANT_DB"] = str(runtime_dir / "assistant.db")
    os.environ["CAREERFLOW_RESUME_DB"] = str(runtime_dir / "resume.db")
    os.environ["CAREERFLOW_TRUSTED_JOBS_FILE"] = str(runtime_dir / "trusted_jobs.json")
    os.environ["CAREERFLOW_WORKFLOW_CHECKPOINT_FILE"] = str(
        runtime_dir / "workflows" / "checkpoint.db"
    )
    os.environ["MAIL_DB_PATH"] = str(runtime_dir / "mail.db")
    os.environ["CAREERFLOW_STORAGE_BACKEND"] = backend
    # 显式关闭外部能力，防止任何意外付费调用；替身只在本进程内。
    os.environ["CAREERFLOW_HOST_TOKEN"] = ""
    os.environ["CHAT_API_KEY"] = ""
    os.environ["CHAT_BASE_URL"] = ""
    os.environ["CHAT_MODEL_NAME"] = ""
    os.environ["EMBEDDING_API_KEY"] = ""
    os.environ["EMBEDDING_BASE_URL"] = ""
    os.environ["EMBEDDING_MODEL_NAME"] = ""
    os.environ["OFFERDAO_API_KEY"] = ""
    os.environ["JOBRADAR_HOME"] = ""
    os.environ["MAIL_IMAP_HOST"] = ""
    os.environ["MAIL_USERNAME"] = ""
    os.environ["MAIL_PASSWORD"] = ""


def _reset_mysql_schema() -> None:
    import pymysql

    from career.db.session import MySQLConfig, MySQLDatabase

    config = MySQLConfig.from_env()
    if not config.database.endswith("_test"):
        raise SystemExit("拒绝重置非 _test 数据库；请设置隔离的 CAREERFLOW_MYSQL_DATABASE=*_test")
    connection = pymysql.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password,
        charset="utf8mb4",
        autocommit=True,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute(f"DROP DATABASE IF EXISTS `{config.database}`")
            cursor.execute(
                f"CREATE DATABASE `{config.database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
            )
    finally:
        connection.close()
    database = MySQLDatabase(config)
    for filename in ("schema.sql", "approval_schema.sql", "feedback_schema.sql"):
        path = ROOT / "career" / "db" / filename
        lines = [
            line for line in path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("--")
        ]
        for statement in (part.strip() for part in "\n".join(lines).split(";")):
            if not statement:
                continue
            with database.transaction() as cursor:
                cursor.execute(statement)


class LocalFakeResumeModel:
    """只解析合成 PDF 文本的受控结构化替身，不访问外部模型。"""

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        from career.schemas import (
            EvidenceFact,
            JobPreferences,
            ProjectExperience,
            ResumeExtraction,
            ResumeProfile,
            Skill,
        )

        text = str(messages[-1].content)
        lines = text.splitlines()
        line = next(item for item in lines if item.startswith("意向岗位："))
        return ResumeExtraction(
            profile=ResumeProfile(
                name=EvidenceFact(value="林知夏", evidence=next(item for item in lines if item == "林知夏")),
                school=EvidenceFact(
                    value="青禾理工大学",
                    evidence=next(item for item in lines if item.startswith("青禾理工大学")),
                ),
                major=EvidenceFact(
                    value="计算机科学与技术",
                    evidence=next(item for item in lines if item.startswith("计算机科学与技术")),
                ),
                grade=EvidenceFact(
                    value="大三",
                    evidence=next(item for item in lines if item.startswith("计算机科学与技术")),
                ),
                work_experience_years=EvidenceFact(),
                skills=[
                    Skill(name="Python", evidence=next(item for item in lines if item.startswith("Python "))),
                    Skill(name="SQL", evidence=next(item for item in lines if item.startswith("Python "))),
                    Skill(name="Git", evidence=next(item for item in lines if item.startswith("Python "))),
                    Skill(name="Linux", evidence=next(item for item in lines if item.startswith("Python "))),
                ],
                projects=[
                    ProjectExperience(
                        name="课程问答助手",
                        description="为课程资料实现检索问答原型，负责文本清洗与检索测试，使用 Git 管理代码。",
                        tech_stack=["Python", "LangChain", "Chroma", "Streamlit"],
                        evidence="\n".join(lines[11:14]),
                    ),
                    ProjectExperience(
                        name="实验数据整理脚本",
                        description="编写课程实验数据整理脚本，将 CSV 文件中的重复记录合并后写入 SQLite。",
                        tech_stack=["Python", "SQL", "Linux"],
                        evidence="\n".join(lines[14:17]),
                    ),
                ],
            ),
            preferences=JobPreferences(
                target_roles=["AI 应用开发实习生"],
                target_cities=["杭州", "上海"],
                availability="2027年7月",
                evidence={
                    "target_roles": line,
                    "target_cities": line,
                    "availability": line,
                },
            ),
        )


class LocalFakeMaterialModel:
    """受控材料模型替身：主材料返回带原文依据的合法内容；面试准备类型模拟外部失败。"""

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        from career.materials.models import (
            GeneratedMaterialBlock,
            GeneratedMaterialFact,
            MaterialGenerationOutput,
        )

        payload = json.loads(str(messages[-1].content))
        if payload.get("material_type") == "interview_prep":
            raise RuntimeError("受控替身模拟外部模型不可用（面试准备材料）")
        resume = payload["resume"]
        job = payload["job"]
        name = resume["profile"]["name"]["value"]
        evidence = resume["profile"]["name"].get("evidence", "")
        return MaterialGenerationOutput(
            blocks=[
                GeneratedMaterialBlock(text="您好！"),
                GeneratedMaterialBlock(
                    fact=GeneratedMaterialFact(
                        statement=f"我是{name}。",
                        resume_field="profile.name",
                        evidence=evidence,
                    )
                ),
                GeneratedMaterialBlock(text="感谢您抽出时间阅读我的材料，期待有机会进一步沟通岗位匹配情况。"),
            ]
        )


def build_application(runtime_dir: Path, backend: str):
    from career.api.app import create_app
    from career.applications.workspace import ApplicationManagementService
    from career.business_services import build_business_services
    from career.db.planning_repository import MemoryPlanningStore
    from career.jobs.exploration_service import JobExplorationService, TrustedJobRegistry
    import career.jobs.exploration_service as exploration_module
    from career.mail.event_repository import MemoryMailEventRepository
    from career.mail.schedule_service import MailScheduleService
    from career.materials.service import MaterialService
    from career.resume.service import ResumeService
    from career.resume.store import ResumeStore
    from career.resume.workspace import ResumeWorkspaceService
    from career.schedule.course_service import CourseScheduleService, MemoryCourseStore
    from career.schedule.planning_workspace_service import SchedulePlanningWorkspaceService
    from career.schedule.repository import MemoryScheduleRepository
    from career.schedule.service import ScheduleService
    from career.schedule.workspace_service import ScheduleWorkspaceService

    mysql_config = None
    if backend == "mysql":
        from career.db.session import MySQLConfig

        mysql_config = MySQLConfig.from_env()

    services = build_business_services(
        storage_backend=backend,
        mysql_config=mysql_config,
        material_service=MaterialService(model=LocalFakeMaterialModel()),
        approval_checkpoint_path=runtime_dir / "approval-checkpoint.db",
    )
    resume_store = ResumeStore(runtime_dir / "resume.db")
    resume_workspace = ResumeWorkspaceService(
        resume_store,
        resume_service=ResumeService(model=LocalFakeResumeModel()),
    )

    schedule_repository = MemoryScheduleRepository()
    schedule_service = ScheduleService(schedule_repository)
    course_service = CourseScheduleService(MemoryCourseStore(schedule_repository), schedule_repository)
    mail_events = MemoryMailEventRepository()
    mail_service = MailScheduleService(event_repository=mail_events)
    planning_service = SchedulePlanningWorkspaceService(
        MemoryPlanningStore(),
        schedule_repository,
        mail_service=mail_service,
        checkpoint_path=runtime_dir / "planning-checkpoint.db",
    )
    schedule_workspace = ScheduleWorkspaceService(
        schedule_service, course_service, mail_service, planning_service
    )
    # 默认可信岗位登记落到隔离目录，不读取或写入项目既有 .runtime 数据。
    exploration_module.ROOT = runtime_dir
    app = create_app(
        services=services,
        storage_backend=backend,
        resume_workspace=resume_workspace,
        assistant_store_path=str(runtime_dir / "assistant.db"),
        mail_event_repository=mail_events,
        schedule_workspace=schedule_workspace,
    )
    registry = TrustedJobRegistry(runtime_dir / "trusted_jobs.json")
    job_exploration = JobExplorationService(
        favorite_service=services.favorites,
        assistant_service=app.state.assistant_service,
        confirmed_resume_provider=resume_store.get_active_confirmed,
        registry=registry,
    )
    app.state.job_exploration_service = job_exploration
    app.state.application_management_service = ApplicationManagementService(
        applications=services.applications,
        materials=services.materials,
        feedbacks=services.feedbacks,
        assistant_service=app.state.assistant_service,
        job_exploration_service=job_exploration,
        resume_provider=resume_store.get_active_confirmed,
        schedule_service=schedule_workspace.schedule,
        mail_events=mail_events,
    )
    return app


def main() -> None:
    args = _parse_args()
    runtime_dir = Path(args.runtime_dir).resolve()
    _configure_environment(runtime_dir, args.backend)
    if args.backend == "mysql" and args.reset_mysql:
        _reset_mysql_schema()
    application = build_application(runtime_dir, args.backend)
    import uvicorn

    uvicorn.run(application, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

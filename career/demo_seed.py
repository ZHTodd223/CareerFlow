"""P6-A 合成演示数据初始化入口（独立演示库、独立运行目录；只写入合成样例）。

用法（详见 README 与 docs/ACCEPTANCE.md）：
    uv run python -m career.demo_seed init
    uv run python -m career.demo_seed init --database careerflow_demo --reset-demo

本模块不会读取或写入真实邮箱/真实业务库。目标 MySQL 数据库名必须含演示标记
（demo_ 前缀或 _demo 后缀），且只有空库或本模块创建并带 p6a_demo_seed_meta
标记的库才允许写入；--reset-demo 也只会重建本模块标记过的演示库。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
import json
import re
import shutil
import sys
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from career.mail.event_repository import SqliteMailEventRepository
from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.mail.models import MailboxKey, MailMessage
from career.mail.repository import SqliteMailRepository
from career.schedule.models import (
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.repository import ScheduleRepository


ROOT = Path(__file__).resolve().parents[1]
BEIJING = ZoneInfo("Asia/Shanghai")
DEMO_HOME_DEFAULT = ROOT / ".runtime" / "demo"
DEMO_EMAIL_MARKER = "【P6-A 合成演示邮件｜非真实招聘方来信｜请勿回复】"
DEMO_SCHEDULE_MARKER = "【合成演示】"
DEMO_SEED_VERSION = "p6a-demo-v1"
DEMO_META_TABLE = "p6a_demo_seed_meta"
DEMO_META_OWNER = "careerflow-p6a-demo"
DEMO_ACCOUNT_ID = "primary"
DEMO_MAILBOX = "INBOX"
DEMO_UID_VALIDITY = 1
DEMO_RESUME_ASSET = ROOT / "demo" / "assets" / "synthetic_resume_a.pdf"
DEMO_SCHEMA_FILES = (
    ROOT / "career" / "db" / "schema.sql",
    ROOT / "career" / "db" / "approval_schema.sql",
    ROOT / "career" / "db" / "planning_schema.sql",
    ROOT / "career" / "db" / "feedback_schema.sql",
    ROOT / "career" / "db" / "course_schema.sql",
)
_OWNED_DB_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


@dataclass(frozen=True)
class SyntheticMail:
    message: MailMessage
    events: tuple[JobMailEvent, ...]


@dataclass(frozen=True)
class DemoDataset:
    seed_date: date
    generated_at: datetime
    mails: tuple[SyntheticMail, ...]
    schedules: tuple[ScheduleItem, ...]
    resume_asset: Path

    @property
    def mail_count(self) -> int:
        return len(self.mails)

    @property
    def event_count(self) -> int:
        return sum(len(item.events) for item in self.mails)


def validate_demo_database_name(name: str) -> str:
    """只接受明确标记为演示的 MySQL 数据库名，拒绝真实业务库名。"""
    if not isinstance(name, str) or not name or name.strip() != name:
        raise ValueError("演示数据库名不能为空或包含首尾空白")
    if not _OWNED_DB_RE.fullmatch(name):
        raise ValueError("演示数据库名只能包含字母、数字、下划线，且以字母或下划线开头（最长 64）")
    lowered = name.lower()
    if not (lowered.startswith("demo_") or lowered.endswith("_demo")):
        raise ValueError(
            "演示数据库名必须以 demo_ 开头或以 _demo 结尾（例如 careerflow_demo）；"
            "拒绝使用未带演示标记的数据库名"
        )
    return name


def demo_home(demo_home_dir: Path | str | None = None) -> Path:
    if demo_home_dir is None:
        return DEMO_HOME_DEFAULT.resolve()
    return Path(demo_home_dir).resolve()


def demo_runtime_dir(database: str, demo_home_dir: Path | str | None = None) -> Path:
    """每个演示库对应一个独立的 .runtime/demo/<database>/ 运行目录。"""
    validate_demo_database_name(database)
    home = demo_home(demo_home_dir)
    target = (home / database).resolve()
    if target.parent != home or target.name != database:
        raise ValueError("演示运行目录超出允许的 .runtime/demo 范围")
    return target


def _uid(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, "careerflow-p6a-demo:" + label))


def _date_text(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}-{value.day:02d}"


def _at(seed_date: date, day_offset: int, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(
        seed_date + timedelta(days=day_offset), time(hour, minute), tzinfo=BEIJING
    )


def _slot_text(value: datetime) -> str:
    return _date_text(value.date()) + f" {value.hour:02d}:{value.minute:02d}（北京时间）"


def _box() -> MailboxKey:
    return MailboxKey(account_id=DEMO_ACCOUNT_ID, mailbox=DEMO_MAILBOX)


def build_demo_dataset(generated_at: datetime | None = None) -> DemoDataset:
    """按运行日生成合成样例；所有日期都相对 Asia/Shanghai 的当天。

    固定课程 A 在 D+3 14:30-16:00，合成面试邀请在 D+3 14:00-15:00，二者故意重叠；
    固定课程 B 在 D+5 10:30-12:00，另一个合成邀请在 D+5 10:00-11:00。
    改期通知把第一个面试改到 D+4 15:00；三个合成回复事件用于演练人工关联回复。
    """
    generated = generated_at or datetime.now(BEIJING)
    if generated.tzinfo is None or generated.utcoffset() is None:
        raise ValueError("generated_at 必须为带时区的 datetime")
    generated = generated.astimezone(BEIJING)
    seed_date = generated.date()
    box = _box()

    inv_qh_time = _at(seed_date, 3, 14, 0)
    inv_xh_time = _at(seed_date, 5, 10, 0)
    res_qh_time = _at(seed_date, 4, 15, 0)
    inv_qh_text = _slot_text(inv_qh_time)
    inv_xh_text = _slot_text(inv_xh_time)
    old_qh_text = _slot_text(inv_qh_time)
    res_qh_text = _slot_text(res_qh_time)
    warning = "P6-A 合成演示预置事件：来信为虚构，事件也不是真实模型识别结果，请人工核对。"

    def message(uid: int, slug: str, subject: str, sender: str, body: str) -> MailMessage:
        return MailMessage(
            mailbox=box,
            message_id=f"<p6a-demo-{slug}@example.invalid>",
            uid=uid,
            uid_validity=DEMO_UID_VALIDITY,
            subject=subject,
            sender=sender,
            received_at=generated - timedelta(days=7 - uid),
            body_text=body,
            has_attachments=False,
            is_read=True,
        )

    def event(
        item: MailMessage,
        *,
        slug: str,
        event_type: MailEventType,
        company: str,
        position: str,
        event_time: datetime | None,
        location: str,
        evidence: dict[str, str],
    ) -> JobMailEvent:
        for value in evidence.values():
            if value not in item.body_text:
                raise ValueError("合成事件 evidence 必须是邮件正文的逐字片段")
        return JobMailEvent(
            event_id=_uid("event:" + slug),
            mailbox=box,
            source_message_id=item.message_id,
            event_index=0,
            event_type=event_type,
            status=MailEventStatus.EXTRACTED,
            company=company,
            position=position,
            event_time=event_time,
            location=location,
            deadline=None,
            evidence=evidence,
            warnings=[warning],
            extracted_at=generated,
        )

    qh_company = "青禾合成科技有限公司"
    qh_position = "后端开发实习生（AI方向）"
    xh_company = "星河合成数据有限公司"
    xh_position = "数据开发实习生"

    invite_qh_body = "\n".join([
        DEMO_EMAIL_MARKER,
        "这是一封 CareerFlow P6-A 合成演示邮件。发件人地址、公司、岗位、时间和地点均为虚构，不是真实招聘邀请，请勿回复。",
        "事件类型：面试邀请",
        f"虚构公司：{qh_company}",
        f"虚构岗位：{qh_position}",
        f"面试时间：{inv_qh_text}",
        "预计时长：60 分钟（至 15:00）",
        "面试地点：线上会议（合成）",
        "提示：本邀请的面试时间与合成演示固定课程 A 时间重叠，可用于演练冲突识别。",
        "（合成演示数据，不代表任何真实招聘结果）",
    ])
    invite_qh = message(
        1, "invite-qinghe", "[P6-A 合成演示] 面试邀请｜青禾合成科技｜后端开发实习生（AI方向）",
        "hr@qinghe-synthetic.example.invalid", invite_qh_body,
    )

    invite_xh_body = "\n".join([
        DEMO_EMAIL_MARKER,
        "这是一封 CareerFlow P6-A 合成演示邮件。发件人地址、公司、岗位、时间和地点均为虚构，不是真实招聘邀请，请勿回复。",
        "事件类型：面试邀请",
        f"虚构公司：{xh_company}",
        f"虚构岗位：{xh_position}",
        f"面试时间：{inv_xh_text}",
        "预计时长：60 分钟（至 11:00）",
        "面试地点：线上会议（合成）",
        "提示：本邀请的面试时间与合成演示固定课程 B 时间重叠，可用于演练冲突识别。",
        "（合成演示数据，不代表任何真实招聘结果）",
    ])
    invite_xh = message(
        2, "invite-xinghe", "[P6-A 合成演示] 面试邀请｜星河合成数据｜数据开发实习生",
        "hr@xinghe-synthetic.example.invalid", invite_xh_body,
    )

    res_qh_body = "\n".join([
        DEMO_EMAIL_MARKER,
        "这是一封 CareerFlow P6-A 合成演示的改期通知样例，不是真实招聘来信，请勿回复。",
        "事件类型：面试改期通知",
        f"虚构公司：{qh_company}",
        f"虚构岗位：{qh_position}",
        f"原面试时间：{old_qh_text}",
        f"新面试时间：{res_qh_text}",
        "面试地点：线上会议（合成）",
        "（合成演示数据，不代表任何真实招聘结果）",
    ])
    res_qh = message(
        3, "reschedule-qinghe", "[P6-A 合成演示] 面试改期通知｜青禾合成科技｜后端开发实习生（AI方向）",
        "hr@qinghe-synthetic.example.invalid", res_qh_body,
    )

    def reply_message(uid: int, slug: str, company: str, position: str, text: str, label: str) -> MailMessage:
        body = "\n".join([
            DEMO_EMAIL_MARKER,
            "这是一封 CareerFlow P6-A 合成演示的模拟招聘方回复样例：发件人并非真实招聘方，内容不产生任何真实招聘结果。",
            f"虚构公司：{company}",
            f"虚构岗位：{position}",
            "招聘方合成回复：" + text,
            "（合成演示数据，仅用于人工核对、人工关联回复与本地模拟规划；请勿回复。）",
        ])
        return message(uid, slug, "[P6-A 合成演示] 模拟回复｜" + company.replace("有限公司", "") + "｜" + label, "hr@synthetic.example.invalid", body)

    reply_qh1 = reply_message(4, "reply-qinghe-accept-1", qh_company, qh_position, "我们接受你提出的候选面试时段。", "接受候选时段")
    reply_qh2 = reply_message(5, "reply-qinghe-accept-replan", qh_company, qh_position, "我们接受重新规划后的候选面试时段。", "接受重规划后的候选时段")
    reply_xh = reply_message(6, "reply-xinghe-accept-1", xh_company, xh_position, "我们接受你提出的候选面试时段。", "接受候选时段")

    mails: tuple[SyntheticMail, ...] = (
        SyntheticMail(invite_qh, (event(invite_qh, slug="invite-qinghe", event_type=MailEventType.INTERVIEW,
            company=qh_company, position=qh_position, event_time=inv_qh_time, location="线上会议（合成）",
            evidence={"event_type": "面试邀请", "company": qh_company, "position": qh_position,
                      "event_time": inv_qh_text, "location": "线上会议（合成）"}),)),
        SyntheticMail(invite_xh, (event(invite_xh, slug="invite-xinghe", event_type=MailEventType.INTERVIEW,
            company=xh_company, position=xh_position, event_time=inv_xh_time, location="线上会议（合成）",
            evidence={"event_type": "面试邀请", "company": xh_company, "position": xh_position,
                      "event_time": inv_xh_text, "location": "线上会议（合成）"}),)),
        SyntheticMail(res_qh, (event(res_qh, slug="reschedule-qinghe", event_type=MailEventType.RESCHEDULE,
            company=qh_company, position=qh_position, event_time=res_qh_time, location="线上会议（合成）",
            evidence={"event_type": "面试改期通知", "company": qh_company, "position": qh_position,
                      "event_time": res_qh_text, "location": "线上会议（合成）"}),)),
        SyntheticMail(reply_qh1, (event(reply_qh1, slug="reply-qinghe-1", event_type=MailEventType.RESCHEDULE,
            company=qh_company, position=qh_position, event_time=None, location="",
            evidence={"event_type": "招聘方合成回复：我们接受你提出的候选面试时段。", "company": qh_company,
                      "position": qh_position}),)),
        SyntheticMail(reply_qh2, (event(reply_qh2, slug="reply-qinghe-2", event_type=MailEventType.RESCHEDULE,
            company=qh_company, position=qh_position, event_time=None, location="",
            evidence={"event_type": "招聘方合成回复：我们接受重新规划后的候选面试时段。", "company": qh_company,
                      "position": qh_position}),)),
        SyntheticMail(reply_xh, (event(reply_xh, slug="reply-xinghe-1", event_type=MailEventType.RESCHEDULE,
            company=xh_company, position=xh_position, event_time=None, location="",
            evidence={"event_type": "招聘方合成回复：我们接受你提出的候选面试时段。", "company": xh_company,
                      "position": xh_position}),)),
    )

    def schedule(slug: str, title: str, start: datetime, end: datetime, location: str) -> ScheduleItem:
        return ScheduleItem(
            item_id=_uid("schedule:" + slug),
            title=DEMO_SCHEDULE_MARKER + title,
            kind=ScheduleKind.COURSE,
            flexibility=ScheduleFlexibility.FIXED,
            time_range=TimeRange(start=start, end=end),
            location=location,
            note="CareerFlow P6-A 合成演示数据，非真实课程安排；不可移动课程只用于演示冲突识别与重规划。",
            created_at=generated,
            updated_at=generated,
        )

    schedules = (
        schedule("course-a", "固定课程 A（不可移动）", _at(seed_date, 3, 14, 30), _at(seed_date, 3, 16, 0), "青禾合成大学·教学楼 A101（虚构）"),
        schedule("course-b", "固定课程 B（不可移动）", _at(seed_date, 5, 10, 30), _at(seed_date, 5, 12, 0), "星河合成大学·教学楼 B203（虚构）"),
    )
    return DemoDataset(
        seed_date=seed_date,
        generated_at=generated,
        mails=mails,
        schedules=schedules,
        resume_asset=DEMO_RESUME_ASSET,
    )


def seed_mail_store(mail_db: Path | str, dataset: DemoDataset) -> dict[str, int]:
    """向一个尚不存在的演示邮件 SQLite 文件写入合成邮件与预置事件。"""
    path = Path(mail_db)
    if path.exists() and path.stat().st_size > 0:
        raise ValueError("演示邮件数据库已存在且非空；拒绝覆盖，请使用新的演示运行目录或 --reset-demo")
    messages = [item.message for item in dataset.mails]
    with SqliteMailRepository(path) as repository:
        inserted = repository.commit_sync(messages, None)
        stored = repository.count_messages(None)
    if inserted != len(messages) or stored != len(messages):
        raise RuntimeError("演示邮件未全部写入，已中止")
    saved_events = 0
    with SqliteMailEventRepository(path) as repository:
        for item in dataset.mails:
            saved = repository.save_extraction(item.message, list(item.events))
            saved_events += len(saved)
        event_count = len(repository.list_events())
    if saved_events != dataset.event_count or event_count != dataset.event_count:
        raise RuntimeError("演示邮件事件未全部写入，已中止")
    return {"mail_messages": stored, "mail_events": event_count}


def seed_schedule_repository(repository: ScheduleRepository, dataset: DemoDataset) -> list[ScheduleItem]:
    """用业务 ScheduleRepository 写入合成固定课程；返回实际写入的副本。"""
    saved: list[ScheduleItem] = []
    for item in dataset.schedules:
        saved.append(repository.create(item))
    return saved


def _sql_statements(sql: str) -> list[str]:
    """去掉整行 SQL 注释后按分号拆出 statements（仅用于本模块随附的 DDL 脚本）。"""
    body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    return [part.strip() for part in body.split(";") if part.strip()]


def _mysql_connection(config, *, database: str | None):
    import pymysql

    kwargs = dict(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password,
        charset="utf8mb4",
        autocommit=True,
        connect_timeout=config.connect_timeout,
        read_timeout=config.read_timeout,
        write_timeout=config.write_timeout,
        cursorclass=pymysql.cursors.DictCursor,
    )
    if database is not None:
        kwargs["database"] = database
    return pymysql.connect(**kwargs)


def validate_demo_seed_meta(meta: dict[str, str]) -> None:
    """启动闸门的纯校验：必须是本工具归属、初始化完成、当前版本的演示库元数据。"""
    if not isinstance(meta, dict) or not meta:
        raise ValueError("目标 MySQL 数据库缺少 p6a_demo_seed_meta 或为空的初始化元数据")
    if meta.get("owner") != DEMO_META_OWNER:
        raise ValueError("p6a_demo_seed_meta.owner 不是本工具的演示库归属")
    if meta.get("status") != "complete":
        raise ValueError("p6a_demo_seed_meta.status 不是 complete，演示库初始化未完成")
    if meta.get("seed_version") != DEMO_SEED_VERSION:
        raise ValueError("p6a_demo_seed_meta.seed_version 与当前启动器要求不一致")
    if meta.get("synthetic") != "1":
        raise ValueError("p6a_demo_seed_meta 缺少 synthetic=1 标记")


def verify_demo_database_meta(config, *, database: str | None = None) -> dict[str, str]:
    """启动前只读查询目标 MySQL 演示库的 p6a_demo_seed_meta，校验归属/状态/版本。

    这里只执行 SELECT，不创建数据库/表、不写任何业务数据；任何失败均抛 ValueError，
    由演示启动器拒绝启动。"""
    name = validate_demo_database_name(database or config.database)
    connection = None
    try:
        connection = _mysql_connection(config, database=name)
        with connection.cursor() as cursor:
            cursor.execute("SELECT seed_key, seed_value FROM " + DEMO_META_TABLE)
            rows = cursor.fetchall()
        meta = {str(row["seed_key"]): str(row["seed_value"]) for row in rows}
    except Exception as exc:
        raise ValueError(
            "无法读取目标 MySQL 演示库的 p6a_demo_seed_meta（库不存在/无权限/不是本工具初始化的演示库）："
            + type(exc).__name__
        ) from None
    finally:
        if connection is not None:
            connection.close()
    validate_demo_seed_meta(meta)
    return meta


def _schema_tables(cursor, database: str) -> set[str]:
    cursor.execute(
        "SELECT TABLE_NAME AS name FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'",
        (database,),
    )
    return {str(row["name"]).lower() for row in cursor.fetchall()}


def _write_meta(cursor, values: dict[str, str]) -> None:
    for key, value in values.items():
        cursor.execute(
            f"INSERT INTO {DEMO_META_TABLE} (seed_key, seed_value) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE seed_value = VALUES(seed_value)",
            (key, value),
        )


def _apply_schema(database: str, config) -> None:
    connection = _mysql_connection(config, database=database)
    try:
        with connection.cursor() as cursor:
            for path in DEMO_SCHEMA_FILES:
                sql = Path(path).read_text(encoding="utf-8")
                for statement in _sql_statements(sql):
                    cursor.execute(statement)
            cursor.execute(
                f"CREATE TABLE IF NOT EXISTS {DEMO_META_TABLE} ("
                "seed_key VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL, "
                "seed_value TEXT NOT NULL, PRIMARY KEY (seed_key)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"
            )
            _write_meta(cursor, {
                "owner": DEMO_META_OWNER,
                "seed_version": DEMO_SEED_VERSION,
                "synthetic": "1",
                "status": "in_progress",
            })
    finally:
        connection.close()


def _remove_demo_runtime_dir(runtime_dir: Path, home: Path) -> None:
    resolved = runtime_dir.resolve()
    if resolved.parent != home or resolved == home:
        raise ValueError("拒绝清理演示运行目录之外的路径")
    if resolved.exists():
        shutil.rmtree(resolved)


def initialize_demo(
    config,
    *,
    reset_demo: bool = False,
    generated_at: datetime | None = None,
    home_dir: Path | str | None = None,
) -> dict:
    """创建或校验独立演示库与运行目录，写入合成邮件、日程、简历。

    config 为 career.db.session.MySQLConfig（这里只使用其 host/port/user/password/database）。
    返回可打印/序列化的摘要；同一演示库重复执行默认不改现有数据。
    """
    from career.db.session import MySQLDatabase
    from career.schedule.mysql_repository import MySQLScheduleRepository

    database = validate_demo_database_name(config.database)
    from career.demo_jobs import DEMO_JOBS_PATH, load_demo_job_specs
    job_specs = load_demo_job_specs()
    home = demo_home(home_dir)
    runtime_dir = demo_runtime_dir(database, home)
    mail_db = runtime_dir / "mail.db"
    marker_path = runtime_dir / "seed.json"
    admin_connection = _mysql_connection(config, database=None)
    try:
        with admin_connection.cursor() as cursor:
            cursor.execute(
                "SELECT SCHEMA_NAME AS name FROM information_schema.SCHEMATA WHERE LOWER(SCHEMA_NAME) = LOWER(%s)",
                (database,),
            )
            row = cursor.fetchone()
            exists = row is not None
            if exists and str(row["name"]) != database:
                raise ValueError("已存在仅大小写不同的数据库名；请换一个全新的演示库名")
            tables: set[str] = set()
            if exists:
                tables = _schema_tables(cursor, database)
            is_owned = False
            meta: dict[str, str] = {}
            if exists and DEMO_META_TABLE in tables:
                cursor.execute(f"SELECT seed_key, seed_value FROM `{database}`.{DEMO_META_TABLE}")
                meta = {str(item["seed_key"]): str(item["seed_value"]) for item in cursor.fetchall()}
                is_owned = meta.get("owner") == DEMO_META_OWNER
            if exists and tables and not is_owned:
                raise ValueError(
                    "目标库已存在非空数据且缺少 p6a_demo_seed_meta 归属标记；"
                    "它不是本工具创建的演示库，拒绝写入/清空"
                )
            already_complete = bool(is_owned and meta.get("status") == "complete")
            if already_complete and not reset_demo:
                if not marker_path.is_file():
                    raise ValueError(
                        "演示库已初始化，但对应运行目录缺少 seed.json；请确认路径或使用 --reset-demo"
                    )
                return {
                    "status": "already_initialized",
                    "database": database,
                    "runtime_dir": str(runtime_dir),
                    "mail_db": str(mail_db),
                    "seed_date": meta.get("seed_date", ""),
                    "message": "演示库已存在且归属/完成标记有效；本次未修改任何数据。",
                }
            if is_owned and not already_complete and not reset_demo:
                raise ValueError(
                    "演示库的初始化未完成（p6a_demo_seed_meta 仍在 in_progress）；"
                    "请使用 --reset-demo 只重建这个演示库"
                )
            if reset_demo and exists and not is_owned:
                raise ValueError("拒绝重置：未找到本工具的演示库归属标记")
            # 先确认运行目录安全，再做任何写操作。
            if reset_demo:
                _remove_demo_runtime_dir(runtime_dir, home)
            elif runtime_dir.exists() and any(runtime_dir.iterdir()):
                raise ValueError(
                    "演示运行目录已存在且非空（可能来自旧初始化）；"
                    "如确认是旧的演示目录，请使用 --reset-demo"
                )
            if reset_demo and exists:
                cursor.execute(f"DROP DATABASE `{database}`")
                exists = False
            if not exists:
                cursor.execute(
                    f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                )
    finally:
        admin_connection.close()

    _apply_schema(database, config)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    dataset = build_demo_dataset(generated_at=generated_at)
    counts = seed_mail_store(mail_db, dataset)
    db = MySQLDatabase(replace(config, database=database))
    repository = MySQLScheduleRepository(db)
    seed_schedule_repository(repository, dataset)
    if len(repository.list_all()) != len(dataset.schedules):
        raise RuntimeError("演示日程数量与预期不符")
    if not dataset.resume_asset.is_file():
        raise FileNotFoundError("缺少合成 PDF 简历文件：" + str(dataset.resume_asset))
    runtime_resume = runtime_dir / "synthetic_resume.pdf"
    shutil.copyfile(dataset.resume_asset, runtime_resume)
    runtime_jobs = runtime_dir / "synthetic_jobs.json"
    shutil.copyfile(DEMO_JOBS_PATH, runtime_jobs)
    with db.transaction() as cursor:
        cursor.execute("SELECT COUNT(*) AS n FROM schedules")
        schedule_count = int(cursor.fetchone()["n"])
        cursor.execute(f"SELECT COUNT(*) AS n FROM {DEMO_META_TABLE}")
        _ = int(cursor.fetchone()["n"])
        _write_meta(cursor, {
            "status": "complete",
            "seed_date": dataset.seed_date.isoformat(),
            "generated_at": dataset.generated_at.isoformat(),
            "seed_version": DEMO_SEED_VERSION,
            "synthetic": "1",
        })
    summary = {
        "status": "initialized",
        "synthetic": True,
        "seed_version": DEMO_SEED_VERSION,
        "seed_date": dataset.seed_date.isoformat(),
        "generated_at": dataset.generated_at.isoformat(),
        "database": database,
        "runtime_dir": str(runtime_dir),
        "mail_db": str(mail_db),
        "resume_pdf": str(runtime_resume),
        "synthetic_jobs": len(job_specs),
        "synthetic_jobs_file": str(runtime_jobs),
        "counts": {
            "schedules": len(dataset.schedules),
            "mail_messages": counts["mail_messages"],
            "mail_events": counts["mail_events"],
        },
        "schema_schedule_count": schedule_count,
    }
    marker_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _settings_target(database_override: str | None = None):
    from config import Settings
    from career.db.session import MySQLConfig

    settings = Settings()
    database = database_override or settings.careerflow_mysql_database
    password = settings.careerflow_mysql_password
    if hasattr(password, "get_secret_value"):
        password = password.get_secret_value()
    return MySQLConfig(
        host=settings.careerflow_mysql_host,
        port=settings.careerflow_mysql_port,
        user=settings.careerflow_mysql_user,
        password=str(password),
        database=database,
    )


def _print_summary(summary: dict) -> None:
    if summary.get("status") == "already_initialized":
        print("P6-A 合成演示库已初始化，本次未修改数据。")
    else:
        print("P6-A 合成演示环境已初始化（全部为合成数据，未调用模型，未访问真实邮箱）。")
    print("  MySQL 演示库：" + str(summary["database"]))
    print("  运行目录：" + str(summary["runtime_dir"]))
    print("  邮件库：" + str(summary["mail_db"]))
    if summary.get("resume_pdf"):
        print("  合成 PDF 简历：" + str(summary["resume_pdf"]))
    if summary.get("synthetic_jobs") is not None:
        print("  合成岗位样例：" + str(summary["synthetic_jobs"]) + " 条（演示会话启动时自动载入当前会话的手动岗位库；未调用模型）")
    if summary.get("seed_date"):
        print("  合成日期基准（Asia/Shanghai）：" + str(summary["seed_date"]))
    counts = summary.get("counts")
    if counts:
        print(
            "  写入数量：日程 {schedules} 条；合成邮件 {mail_messages} 封；预置合成事件 {mail_events} 条".format(
                **counts
            )
        )
    print("  启动命令（保持同一终端中的 CAREERFLOW_MYSQL_* 环境）：")
    print("    uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531 --server.headless true")
    print("  演示启动器会隔离真实 IMAP 与向量；OfferDao/JobRadar 仍按本机配置只读可用（如已配置）；使用本演示库与本运行目录。")
    if summary.get("status") == "initialized":
        print("  重新生成相对于今天的演示日期：再次运行 init 并加 --reset-demo（只重建本工具标记的演示库和运行目录）。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m career.demo_seed",
        description="创建/校验 CareerFlow P6-A 独立合成演示环境（MySQL 演示库 + 运行目录 + 合成邮件/日程/简历）。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init", help="初始化独立演示库与合成数据")
    init_parser.add_argument(
        "--database",
        default=None,
        help="演示 MySQL 库名，必须 demo_ 开头或 _demo 结尾；省略时取 CAREERFLOW_MYSQL_DATABASE。",
    )
    init_parser.add_argument(
        "--reset-demo",
        action="store_true",
        help="仅重建本工具标记过的演示库和 .runtime/demo/<database> 运行目录（会清除其中旧演示数据）。",
    )
    args = parser.parse_args(argv)
    try:
        config = _settings_target(args.database)
        validate_demo_database_name(config.database)
        summary = initialize_demo(config, reset_demo=args.reset_demo)
    except Exception as exc:
        print("演示数据初始化失败：" + type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        print("未触碰未带演示标记的数据库；如连接配置有误请检查 CAREERFLOW_MYSQL_*。", file=sys.stderr)
        return 2
    _print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

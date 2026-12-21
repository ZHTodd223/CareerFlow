"""P6-A 合成演示岗位：复用现有手动岗位（manual source）格式与确认逻辑。

不新增岗位 Provider/适配器，不修改匹配或判定代码。JSON 中的每条合成岗位在演示当天
按相对日期生成 `JobDraft`，经 `ManualJobService.prepare` 与 `confirm` 形成
`ConfirmedImportJob`，再由演示启动器写入当前 Streamlit 会话的 `manual_job_store`
（与「导入岗位」页确认后保存的对象类型相同，不写数据库、不调用模型）。

样例覆盖：偏好匹配、城市/岗位名称偏好差异、截止日期硬条件 FAIL、信息不足 UNKNOWN。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from career.jobs.manual_job_models import ConfirmedImportJob, JobDraft
from career.jobs.manual_job_service import ManualJobService

ROOT = Path(__file__).resolve().parents[1]
DEMO_JOBS_PATH = ROOT / "demo" / "assets" / "synthetic_jobs.json"
DEMO_JOB_ORIGIN = "P6-A 合成演示岗位（虚构，非真实招聘）"
DEMO_JOB_BANNER = "【P6-A 合成演示岗位｜非真实招聘信息｜虚构公司与岗位】"
BEIJING = ZoneInfo("Asia/Shanghai")
ALLOWED_MIN, ALLOWED_MAX = 4, 6


def load_demo_job_specs() -> list[dict]:
    """读取演示岗位定义；逐条校验基本字段和合成标记，返回新副本。"""
    data = json.loads(DEMO_JOBS_PATH.read_text(encoding="utf-8"))
    if data.get("synthetic") is not True:
        raise ValueError("合成岗位资产必须显式标记 synthetic=true")
    jobs = data.get("jobs")
    if not isinstance(jobs, list) or not (ALLOWED_MIN <= len(jobs) <= ALLOWED_MAX):
        raise ValueError("合成岗位资产必须包含 4–6 条岗位")
    slugs: set[str] = set()
    for spec in jobs:
        if not isinstance(spec, dict):
            raise ValueError("合成岗位条目必须是对象")
        slug = spec.get("slug")
        if not isinstance(slug, str) or not slug.strip() or slug in slugs:
            raise ValueError("合成岗位 slug 必须为非空且唯一的字符串")
        slugs.add(slug)
        if not str(spec.get("title") or "").strip() or not str(spec.get("company") or "").strip():
            raise ValueError("合成岗位必须有岗位名称与公司")
        if "合成" not in str(spec["company"]):
            raise ValueError("合成岗位公司名必须带‘合成’标记，避免冒充真实招聘方")
    return json.loads(json.dumps(jobs, ensure_ascii=False))


def _jd_text(spec: dict, draft: JobDraft) -> str:
    """从同一条合成 JobDraft 渲染可阅读的原始 JD 文本（不是模型输出）。"""
    def maybe(value: object) -> str:
        return value if value not in (None, "") else "未注明"

    lines = [
        DEMO_JOB_BANNER,
        "说明：这是 CareerFlow P6-A 的合成演示岗位，不是真实招聘信息，请勿据此投递；岗位与公司均为虚构。",
        "岗位名称：" + draft.title,
        "虚构公司：" + draft.company,
        "城市：" + ("、".join(draft.cities) if draft.cities else "未注明"),
        "招聘类型：" + ("、".join(draft.recruit_labels) if draft.recruit_labels else "未注明"),
        "岗位职责：" + maybe(draft.description),
        "任职要求：" + maybe(draft.requirements),
        "最低学历：" + maybe(draft.degree_min),
        "毕业届次：" + (str(draft.grad_year) + " 届" if draft.grad_year else "未注明"),
        "发布日期：" + (draft.published_at.isoformat() if draft.published_at else "未注明"),
        "截止日期：" + (draft.deadline.isoformat() if draft.deadline else "未注明"),
        "有效期说明：" + maybe(draft.validity_note),
    ]
    return "\n".join(lines)


def job_record_id(slug: str) -> str:
    """稳定、可复用的手动岗位 UUID（文档里的 manual:<uuid> 可直接传给匹配工具）。"""
    return str(uuid5(NAMESPACE_URL, "careerflow-p6a-demo-job:" + slug))


def build_demo_jobs(as_of: date | None = None) -> list[ConfirmedImportJob]:
    """按演示当天生成 5 条已确认手动岗位快照（日期偏移，不读取真实来源）。

    仅使用 ManualJobService 的既有草稿/确认接口；不调用 `extract`，因此不访问模型。
    """
    reference = as_of or datetime.now(BEIJING).date()
    if isinstance(reference, datetime) or not isinstance(reference, date):
        raise TypeError("as_of 必须是 date，不能是 datetime")
    service = ManualJobService()
    snapshots: list[ConfirmedImportJob] = []
    for spec in load_demo_job_specs():
        def relative(field: str):
            offset = spec.get(field)
            if offset is None:
                return None
            if isinstance(offset, bool) or not isinstance(offset, int):
                raise ValueError("合成岗位日期偏移必须是整数或 null")
            return reference + timedelta(days=offset)

        draft = JobDraft(
            title=spec["title"],
            company=spec["company"],
            cities=list(spec.get("cities") or []),
            recruit_types=list(spec.get("recruit_types") or []),
            recruit_labels=list(spec.get("recruit_labels") or []),
            description=spec.get("description"),
            requirements=spec.get("requirements"),
            degree_min=spec.get("degree_min"),
            grad_year=spec.get("grad_year"),
            published_at=relative("published_offset_days"),
            deadline=relative("deadline_offset_days"),
            validity_note=spec.get("validity_note"),
            origin=DEMO_JOB_ORIGIN,
        )
        record_id = job_record_id(spec["slug"])
        record = service.prepare(
            raw_text=_jd_text(spec, draft),
            title=draft.title,
            company=draft.company,
            origin=DEMO_JOB_ORIGIN,
            record_id=record_id,
        )
        # 这是演示预载的已确认合成快照：内容不是模型提取，不伪造模型证据。
        # 走 ManualJobService.confirm 的校验与统一 Job 映射，但不调用模型。
        prepared = record.model_copy(update={"draft": draft, "extracted": True})
        confirmed = service.confirm(prepared, draft=draft, acknowledged=True)
        snapshot = confirmed.confirmed
        if snapshot is None or snapshot.job.source != "manual":
            raise RuntimeError("合成手动岗位确认失败")
        snapshots.append(snapshot)
    return snapshots

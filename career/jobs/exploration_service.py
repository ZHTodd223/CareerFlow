"""岗位探索服务端编排：真实搜索、可信岗位登记、规则批量匹配与受控助手交接。"""
from __future__ import annotations

import json
import os
import re
import tempfile
from collections import OrderedDict
from datetime import date, datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Callable, Literal
from uuid import uuid4

from career.db.models import JobSnapshot
from career.jobs.exploration_errors import (
    JobExplorationInvalidRequestError,
    JobImportConflictError,
    JobImportError,
    JobReferenceNotFoundError,
    JobRegistryPersistenceError,
    JobSnapshotStaleError,
)
from career.jobs.exploration_models import (
    MATCH_CATEGORY_LABELS,
    SOURCE_LABELS,
    JobExplorationItem,
    JobExplorationMatchRequest,
    JobExplorationSearchRequest,
    JobExplorationSearchResponse,
    JobMatchItem,
    JobReference,
    ManualImportConfirmRequest,
    ManualImportDraftRequest,
    ManualImportExtractRequest,
    ManualImportLocalDraftRequest,
    ManualImportRecordResponse,
    MatchBatchResponse,
    SourceSearchStatus,
    TrustedJobHandoffRequest,
    TrustedJobHandoffResponse,
    TrustedJobRecord,
    job_snapshot_hash,
)
from career.jobs.manual_job_models import ImportRecord
from career.jobs.manual_job_service import ManualJobService
from career.jobs.models import Job, JobFreshness, JobQuery, JobSearchStatus
from career.jobs.service import JobService
from career.matching.models import CriterionKind, MatchVerdict
from career.matching.service import MatchingService
from career.schemas import ConfirmedResume
from config import ROOT

OFFERDAO_MAX_CITIES = 8
# 简历模型没有招聘类型偏好字段，recruit_type 的 UNKNOWN 属于“系统无对应判断能力”，
# 不单独把岗位推入“存在待核对项”，但仍保留真实 UNKNOWN 结论与解释。
UNVERIFIABLE_CRITERIA = frozenset({CriterionKind.RECRUIT_TYPE})
ACTIONABLE_UNKNOWN_CRITERIA = frozenset({
    CriterionKind.DEGREE, CriterionKind.GRAD_YEAR, CriterionKind.STATUS, CriterionKind.DEADLINE,
})
MAX_TRUSTED_RECORDS = 500
MAX_IMPORT_RECORDS = 50
MAX_MATCH_BATCHES = 20
# 手动确认岗位与已有收藏绑定的岗位不参与搜索缓存容量淘汰。
PROTECTED_RECORD_ORIGINS = frozenset({"manual_import", "favorite"})


def _default_registry_path() -> Path:
    raw = os.environ.get("CAREERFLOW_TRUSTED_JOBS_FILE", "").strip()
    if not raw:
        try:
            from config import settings

            raw = str(getattr(settings, "careerflow_trusted_jobs_file", "") or "").strip()
        except Exception:
            raw = ""
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = ROOT / path
        return path
    return ROOT / ".runtime" / "job_exploration_trusted_jobs.json"

# 只从来源原文中逐字识别常见技术关键词，不推断、不补全、不生成技能要求。
SKILL_VOCABULARY = (
    "Python", "Java", "JavaScript", "TypeScript", "Go", "C++", "C#", "Rust", "SQL",
    "Spring Boot", "Spring", "MySQL", "PostgreSQL", "Redis", "MongoDB", "Kafka",
    "Docker", "Kubernetes", "Git", "Linux", "PyTorch", "TensorFlow", "LangChain",
    "RAG", "LLM", "FastAPI", "Django", "Flask", "Vue", "React", "Node.js",
    "MyBatis", "Spring Cloud", "Elasticsearch", "Spark", "Flink", "Pandas",
    "NumPy", "scikit-learn", "Transformer", "OpenAI", "Agent", "REST", "GraphQL",
    "HTML", "CSS", "Tailwind", "pytest", "unittest", "CI/CD", "AWS", "Azure",
    "Excel", "Power BI", "Tableau", "Figma", "产品设计", "数据分析", "机器学习",
    "深度学习", "自然语言处理", "计算机视觉", "后端开发", "前端开发", "测试",
)


def extract_skill_tags(job: Job) -> list[str]:
    """仅从任职要求原文中逐字识别技能词；避免把 "Go" 误匹配进 "Google"。"""
    text = job.requirements or ""
    if not text:
        return []
    tags: list[str] = []
    for skill in SKILL_VOCABULARY:
        if any("\u4e00" <= char <= "\u9fff" for char in skill):
            matched = skill in text
        else:
            pattern = r"(?<![A-Za-z0-9+#.])" + re.escape(skill) + r"(?![A-Za-z0-9+#.])"
            matched = re.search(pattern, text, re.IGNORECASE) is not None
        if matched and skill not in tags:
            tags.append(skill)
        if len(tags) >= 8:
            break
    return tags


def job_risk_flags(job: Job) -> list[str]:
    """数据时效与招聘状态风险独立展示，不等同于简历匹配程度。"""
    flags: list[str] = []
    if job.freshness is JobFreshness.STALE:
        flags.append("招聘信息可能已过期，请核实是否仍在招聘")
    elif job.freshness is JobFreshness.NOT_SEEN:
        flags.append("最近一次采集未重现，招聘信息可能已过期，请核实是否仍在招聘")
    if job.status.value == "unknown":
        flags.append("来源未确认招聘状态")
    if job.validity_note:
        flags.append(f"来源有效期说明：{job.validity_note}")
    return flags


def skill_evidence_count(job: Job, resume: ConfirmedResume) -> int:
    """计算岗位原文技能词与已确认简历技能的真实交集数量；不推断用户未体现的技能。"""
    tags = extract_skill_tags(job)
    resume_skills = {s.name.strip().casefold() for s in resume.profile.skills if s.name.strip()}
    return sum(1 for tag in tags if tag.casefold() in resume_skills)


def preference_alignment(match, resume: ConfirmedResume) -> int:
    """按简历已声明的意向城市/目标岗位计算真实偏好符合维度数（0–2，非百分比）。"""
    mismatched = {item.kind.value for item in match.preference_mismatches}
    aligned = 0
    if resume.preferences.target_cities and "city" not in mismatched:
        aligned += 1
    if resume.preferences.target_roles and "target_role" not in mismatched:
        aligned += 1
    return aligned


def classify_match(match, resume: ConfirmedResume) -> dict:
    """按后端真实判定语义分类，区分无判断能力、待核对资格、偏好差异与数据风险。"""
    has_fail = any(item.verdict is MatchVerdict.FAIL for item in match.criteria)
    actionable_unknown = [
        item for item in match.criteria
        if item.verdict is MatchVerdict.UNKNOWN and item.kind in ACTIONABLE_UNKNOWN_CRITERIA
    ]
    unverifiable = [
        item for item in match.criteria
        if item.verdict is MatchVerdict.UNKNOWN and item.kind in UNVERIFIABLE_CRITERIA
    ]
    if has_fail:
        category = "hard_mismatch"
    elif actionable_unknown:
        category = "needs_review"
    else:
        category = "condition_match"
    notes: list[str] = []
    if unverifiable:
        kinds = "、".join(CRITERION_DISPLAY_LABELS.get(item.kind.value, item.kind.value) for item in unverifiable)
        notes.append(f"{kinds}：当前简历没有对应偏好信息，无法判断是否符合（信息不足，待核实）")
    if match.preference_mismatches:
        notes.append("存在求职偏好差异，仅影响排序与提示，不判定为硬性不符")
    risk_flags = job_risk_flags(match.job)
    if category == "condition_match":
        notes.append("条件匹配不代表招聘仍然有效，请核对招聘信息是否已过期")
    return {
        "category": category,
        "label": MATCH_CATEGORY_LABELS[category],
        "review_criteria_count": len(actionable_unknown),
        "unverifiable_criteria_count": len(unverifiable),
        "classification_note": "；".join(notes),
        "risk_flags": risk_flags,
    }


CRITERION_DISPLAY_LABELS = {
    CriterionKind.STATUS: "招聘状态",
    CriterionKind.RECRUIT_TYPE: "招聘类型",
    CriterionKind.DEGREE: "最低学历要求",
    CriterionKind.GRAD_YEAR: "毕业届次",
    CriterionKind.DEADLINE: "截止日期",
}

CATEGORY_RANK = {"condition_match": 0, "needs_review": 1, "hard_mismatch": 2, "unmatched": 3}


def match_sort_key(match: JobMatchItem, original_index: int) -> tuple:
    """同类内按真实偏好符合、技能依据、有效条件通过数、待核对数及原始顺序稳定排序。"""
    return (
        CATEGORY_RANK[match.category],
        -match.preference_alignment,
        -match.skill_evidence_count,
        -match.pass_criteria_count,
        match.review_criteria_count,
        original_index,
    )

class TrustedJobRegistry:
    """服务端唯一的可信岗位记录表：来源、身份、快照摘要、写入时间与有效性。

    前端只能提交 (job_identity, snapshot_hash)，不能提交 Job 对象。
    记录持久化到 .runtime 仅供本机重启后恢复收藏/引用，不作为外部事实来源。
    """

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else _default_registry_path()
        self._records: OrderedDict[str, TrustedJobRecord] = OrderedDict()
        # 会话 → 精确目标岗位绑定 (job_identity, snapshot_hash)，不依赖自然语言名称。
        self._session_targets: dict[str, tuple[str, str]] = {}
        # 通过可信引用收藏时的快照摘要。收藏仓储只保留 JobSnapshot 白名单字段，
        # 不能在登记表更新后把旧收藏“自动升级”成新快照；这里记录收藏当时绑定的摘要。
        self._favorite_refs: dict[str, str] = {}
        self._lock = RLock()
        self._load_error: str | None = None
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("登记文件根节点必须是对象")
            items = payload.get("records", [])
            if not isinstance(items, list):
                raise ValueError("登记文件 records 必须是列表")
            for raw in items:
                record = TrustedJobRecord.model_validate(raw)
                self._records[record.identity] = record
            refs = payload.get("favorite_refs", {})
            if not isinstance(refs, dict):
                raise ValueError("登记文件 favorite_refs 必须是对象")
            self._favorite_refs = {
                str(identity): str(snapshot_hash)
                for identity, snapshot_hash in refs.items()
                if isinstance(identity, str) and isinstance(snapshot_hash, str)
            }
        except (OSError, ValueError, TypeError) as exc:
            # 不清空磁盘文件，也不把空表当作真实状态；后续读写明确报错，避免覆盖损坏数据。
            self._records.clear()
            self._favorite_refs.clear()
            self._load_error = f"可信岗位登记文件无法读取：{self.path}（{type(exc).__name__}）"

    def _ensure_usable(self) -> None:
        if self._load_error:
            raise JobRegistryPersistenceError(self._load_error)

    def _save(self) -> None:
        self._persist(self._records, self._favorite_refs)

    def _persist(
        self,
        records: OrderedDict[str, TrustedJobRecord],
        refs: dict[str, str],
    ) -> None:
        temporary: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "records": [record.model_dump(mode="json") for record in records.values()],
                "favorite_refs": dict(refs),
            }
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                json.dump(payload, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            temporary = None
        except OSError as exc:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            raise JobRegistryPersistenceError(
                "可信岗位登记保存失败，原记录未变，请稍后重试。"
            ) from exc

    def record_jobs(
        self,
        jobs: list[Job],
        *,
        origin: Literal["search", "manual_import", "favorite"],
        source_label: str,
        snapshot_kind: Literal["live_search", "historical_snapshot", "manual_import"],
        source_status: str = "ok",
        source_message: str = "",
    ) -> list[JobExplorationItem]:
        with self._lock:
            self._ensure_usable()
            now = datetime.now(timezone.utc)
            records = OrderedDict(self._records)
            items: list[JobExplorationItem] = []
            for job in jobs:
                digest = job_snapshot_hash(job)
                record = TrustedJobRecord(
                    job=job.model_copy(deep=True),
                    snapshot_hash=digest,
                    origin=origin,
                    recorded_at=now,
                    source_label=source_label,
                    snapshot_kind=snapshot_kind,
                )
                records[record.identity] = record
                items.append(self.to_item(record, source_status=source_status, source_message=source_message))
            while len(records) > MAX_TRUSTED_RECORDS:
                victim = next(
                    (
                        identity
                        for identity, item in records.items()
                        if item.origin not in PROTECTED_RECORD_ORIGINS
                        and identity not in self._favorite_refs
                    ),
                    None,
                )
                if victim is None:
                    break
                del records[victim]
            # 先原子落盘成功，再替换内存状态；失败时原记录保持不变。
            self._persist(records, self._favorite_refs)
            self._records = records
            return items

    @staticmethod
    def to_item(
        record: TrustedJobRecord,
        *,
        source_status: str = "ok",
        source_message: str = "",
    ) -> JobExplorationItem:
        return JobExplorationItem(
            job=record.job.model_copy(deep=True),
            snapshot_hash=record.snapshot_hash,
            origin=record.origin,
            source_label=record.source_label,
            snapshot_kind=record.snapshot_kind,
            source_status=source_status,
            source_message=source_message,
            recorded_at=record.recorded_at,
            skill_tags=extract_skill_tags(record.job),
            trusted=True,
            risk_flags=job_risk_flags(record.job),
        )

    def bind_session_target(self, session_id: str, identity: str, snapshot_hash: str) -> None:
        """服务端保存本次交接的精确目标岗位引用。"""
        self._session_targets[session_id] = (identity, snapshot_hash)

    def session_target(self, session_id: str) -> dict:
        """返回会话的目标岗位绑定与当前有效性。"""
        bound = self._session_targets.get(session_id)
        if bound is None:
            raise JobReferenceNotFoundError(f"会话 {session_id} 没有岗位探索交接的目标岗位引用。")
        identity, snapshot_hash = bound
        record = self.get(identity)
        is_current = record is not None and record.snapshot_hash == snapshot_hash
        return {
            "session_id": session_id,
            "job_identity": identity,
            "snapshot_hash": snapshot_hash,
            "is_current": is_current,
            "message": "" if is_current else "目标岗位快照已变化，请从岗位探索页面重新交接。",
        }

    def get(self, identity: str) -> TrustedJobRecord | None:
        with self._lock:
            self._ensure_usable()
            record = self._records.get(identity)
            return record.model_copy(deep=True) if record is not None else None

    def remember_favorite_reference(self, identity: str, snapshot_hash: str) -> None:
        """记录可信引用收藏所对应的快照摘要，随登记表一起持久化。"""
        with self._lock:
            self._ensure_usable()
            refs = dict(self._favorite_refs)
            refs[identity] = snapshot_hash
            self._persist(self._records, refs)
            self._favorite_refs = refs

    def forget_favorite_reference(self, identity: str) -> None:
        """取消收藏后清理绑定摘要，避免残留摘要继续占用容量保护或影响重新收藏。"""
        with self._lock:
            self._ensure_usable()
            if identity not in self._favorite_refs:
                return
            refs = dict(self._favorite_refs)
            refs.pop(identity, None)
            self._persist(self._records, refs)
            self._favorite_refs = refs

    def favorite_snapshot_hash(self, identity: str) -> str | None:
        """该岗位的收藏在保存时绑定的快照摘要；没有可信引用收藏时返回 None。"""
        with self._lock:
            self._ensure_usable()
            return self._favorite_refs.get(identity)

    def is_current(self, identity: str, snapshot_hash: str) -> bool:
        """登记表中的当前快照是否仍是这个引用；供会话交接目标的执行前校验使用。"""
        with self._lock:
            self._ensure_usable()
            record = self._records.get(identity) if isinstance(identity, str) else None
            return record is not None and record.snapshot_hash == snapshot_hash

    def list_records(self, *, limit: int = 100) -> list[TrustedJobRecord]:
        """按记录时间倒序列出服务端可信岗位，供投递向导选择。"""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1–500 的整数")
        with self._lock:
            self._ensure_usable()
            records = sorted(
                (record.model_copy(deep=True) for record in self._records.values()),
                key=lambda item: (item.recorded_at, item.identity),
                reverse=True,
            )
            return records[:limit]

    def require(self, identity: str, snapshot_hash: str) -> TrustedJobRecord:
        record = self.get(identity)
        if record is None:
            raise JobReferenceNotFoundError(f"服务端没有该岗位的可信记录：{identity}；请重新搜索后匹配。")
        if record.snapshot_hash != snapshot_hash:
            raise JobSnapshotStaleError(
                f"岗位 {identity} 的快照已变化，旧匹配结果已失效，请重新搜索并匹配。"
            )
        return record


class JobExplorationService:
    """岗位探索业务服务：复用现有 JobService / FavoriteService / MatchingService。"""

    def __init__(
        self,
        *,
        job_service: JobService | None = None,
        favorite_service=None,
        matching_service: MatchingService | None = None,
        manual_import_service: ManualJobService | None = None,
        assistant_service=None,
        confirmed_resume_provider: Callable[[], ConfirmedResume | None] | None = None,
        registry: TrustedJobRegistry | None = None,
        snapshot_status_reader: Callable | None = None,
    ) -> None:
        self.job_service = job_service or JobService()
        self.favorite_service = favorite_service
        self.matching_service = matching_service or MatchingService()
        self.manual_import_service = manual_import_service or ManualJobService()
        self.assistant_service = assistant_service
        self.confirmed_resume_provider = confirmed_resume_provider
        self.registry = registry or TrustedJobRegistry()
        self.snapshot_status_reader = snapshot_status_reader
        self._import_records: OrderedDict[str, ImportRecord] = OrderedDict()
        self._match_batches: OrderedDict[str, tuple[MatchBatchResponse, dict[str, str]]] = OrderedDict()
        # 收藏仓储已写入、但可信引用摘要保存失败时的待重试绑定；不落盘，重启后需重新收藏。
        self._pending_favorite_bindings: dict[str, str] = {}
        # 手动确认已保存、但可信登记失败时的原始确认请求；用于区分原请求重试与新输入。
        self._pending_import_confirmations: dict[str, ManualImportConfirmRequest] = {}
        # 收藏完整业务操作（检查旧收藏/写入仓储/记录绑定/取消）采用单进程单实例锁。
        self._favorite_lock = RLock()

    def _active_resume(self) -> ConfirmedResume:
        if self.confirmed_resume_provider is None:
            raise JobExplorationInvalidRequestError("服务端尚未装配已确认简历来源。")
        resume = self.confirmed_resume_provider()
        if not isinstance(resume, ConfirmedResume):
            raise JobExplorationInvalidRequestError("尚未确认简历，请先前往「我的简历」页面确认后再使用。")
        return resume

    def _snapshot_time(self) -> str | None:
        if self.snapshot_status_reader is None:
            return None
        try:
            status = self.snapshot_status_reader()
            return getattr(status, "data_as_of", None) or None
        except Exception:
            return None

    def search(self, payload: JobExplorationSearchRequest) -> JobExplorationSearchResponse:
        """按数据源执行有边界的真实查询，明确报告覆盖城市与部分失败。"""
        sources = list(dict.fromkeys(payload.sources))
        if not sources:
            raise JobExplorationInvalidRequestError("请至少选择一个数据源。")
        source_statuses: list[SourceSearchStatus] = []
        warnings: list[str] = []
        merged_jobs: list[Job] = []
        searched_at = datetime.now(timezone.utc)

        for source in sources:
            covered = payload.cities[:OFFERDAO_MAX_CITIES] if source == "offerdao" else list(payload.cities)
            uncovered = payload.cities[len(covered):]
            query = JobQuery(
                keyword=payload.keyword,
                cities=covered,
                recruit_types=list(payload.recruit_types),
                limit=payload.limit,
                offset=payload.offset,
            )
            service_result = self.job_service.search(query, sources=[source])
            raw = service_result.results[source]
            status = SourceSearchStatus(
                source=source,
                source_label=SOURCE_LABELS.get(source, source),
                status=raw.status.value,
                message=raw.message,
                requested_cities=list(payload.cities),
                covered_cities=covered,
                uncovered_cities=uncovered,
                limit=payload.limit,
                offset=payload.offset,
                result_count=len(raw.jobs),
            )
            source_statuses.append(status)
            if uncovered:
                cities_text = "、".join(uncovered)
                warnings.append(
                    f"{status.source_label} 单次查询最多覆盖 {OFFERDAO_MAX_CITIES} 个城市；"
                    f"本次已查询 {len(covered)} 个，未查询：{cities_text}。"
                    "请缩小城市范围后重新搜索，这些城市不会被静默忽略。"
                )
            if raw.status in (JobSearchStatus.FAILED, JobSearchStatus.UNAVAILABLE):
                warnings.append(f"{status.source_label}：{raw.message}")
            elif raw.status == JobSearchStatus.EMPTY:
                warnings.append(f"{status.source_label}：当前条件下未返回岗位。")
            elif raw.status == JobSearchStatus.OK:
                merged_jobs.extend(raw.jobs)

        unique_jobs: list[Job] = []
        seen: set[str] = set()
        for job in merged_jobs:
            if job.identity in seen:
                continue
            seen.add(job.identity)
            unique_jobs.append(job)
        deduplicated = len(merged_jobs) - len(unique_jobs)
        if deduplicated:
            warnings.append(f"跨来源按岗位身份去重 {deduplicated} 条。")
        if len(unique_jobs) >= payload.limit:
            warnings.append(
                f"每个数据源单次最多返回 {payload.limit} 条，当前结果已达上限；"
                "如需更多请使用分页或调整筛选条件。"
            )

        source_kind = {"job_radar": "historical_snapshot", "offerdao": "live_search"}
        items: list[JobExplorationItem] = []
        for status in source_statuses:
            if status.status != "ok":
                continue
            source_jobs = [job for job in unique_jobs if job.source == status.source]
            items.extend(
                self.registry.record_jobs(
                    source_jobs,
                    origin="search",
                    source_label=status.source_label,
                    snapshot_kind=source_kind.get(status.source, "historical_snapshot"),
                    source_status="ok",
                    source_message=status.message,
                )
            )
        # 保持合并后的来源顺序，而不是按 source_statuses 重排。
        by_identity = {item.job.identity: item for item in items}
        ordered_items = [by_identity[job.identity] for job in unique_jobs if job.identity in by_identity]

        return JobExplorationSearchResponse(
            jobs=ordered_items,
            source_statuses=source_statuses,
            warnings=warnings,
            searched_at=searched_at,
            keyword=payload.keyword,
            cities=list(payload.cities),
            recruit_types=list(payload.recruit_types),
            limit=payload.limit,
            offset=payload.offset,
            deduplicated_count=deduplicated,
            snapshot_time=self._snapshot_time(),
        )

    def _favorite_is_trusted(self, favorite, record: TrustedJobRecord | None) -> bool:
        if record is None:
            return False
        if record.snapshot_hash != job_snapshot_hash(record.job):
            return False
        identity = favorite.job.identity
        if self.registry.favorite_snapshot_hash(identity) != record.snapshot_hash:
            return False
        return favorite.job == JobSnapshot.from_job(record.job)

    def _favorite_item(
        self,
        favorite,
        record: TrustedJobRecord | None = None,
    ) -> JobExplorationItem:
        """收藏条目统一展示：只有匹配当前可信绑定摘要的快照才可标为可信。"""
        snapshot = favorite.job
        identity = snapshot.identity
        if record is None:
            record = self.registry.get(identity)
        if self._favorite_is_trusted(favorite, record):
            return self.registry.to_item(record, source_status="saved")
        bound_hash = self.registry.favorite_snapshot_hash(identity)
        if record is not None and bound_hash is not None:
            message = "岗位快照已变化，已保留历史收藏；请先移除收藏后重新搜索并重新收藏以建立新绑定。"
            risk_flags = ["岗位快照已变化，历史收藏不可直接匹配或进入 Agent 上下文"]
        else:
            message = "历史收藏缺少可信来源记录，请重新搜索或人工核验导入后再匹配/分析。"
            risk_flags = ["历史收藏缺少可信快照，不可直接匹配或进入 Agent 上下文"]
        # 只展示收藏摘要，不写入可信登记表；快照摘要为空，后续匹配/交接必然被拒。
        job = Job(
            source=snapshot.source,
            source_job_id=snapshot.source_job_id,
            title=snapshot.title,
            company=snapshot.company,
            cities=list(snapshot.cities),
            source_url=snapshot.source_url,
        )
        return JobExplorationItem(
            job=job,
            snapshot_hash="",
            origin="favorite",
            source_label=SOURCE_LABELS.get(snapshot.source, snapshot.source),
            snapshot_kind="historical_snapshot",
            source_status="saved",
            source_message=message,
            recorded_at=favorite.created_at,
            skill_tags=[],
            trusted=False,
            risk_flags=risk_flags,
        )

    def add_favorite_by_reference(self, ref: JobReference) -> JobExplorationItem:
        """新页面收藏只接受可信岗位引用；重复收藏保留旧快照，不静默升级旧引用。"""
        if self.favorite_service is None:
            raise JobExplorationInvalidRequestError("收藏服务未装配。")
        with self._favorite_lock:
            record = self.registry.require(ref.job_identity, ref.snapshot_hash)
            existing = self.favorite_service.get(record.identity)
            if existing is not None:
                if self._favorite_is_trusted(existing, record):
                    self._pending_favorite_bindings.pop(record.identity, None)
                    return self.registry.to_item(record, source_status="saved")
                pending_hash = self._pending_favorite_bindings.get(record.identity)
                if pending_hash == record.snapshot_hash and existing.job == JobSnapshot.from_job(record.job):
                    try:
                        self.registry.remember_favorite_reference(record.identity, record.snapshot_hash)
                    except JobRegistryPersistenceError as exc:
                        raise JobRegistryPersistenceError(
                            "收藏已保存，但可信岗位引用未能保存；请重试收藏操作以补全可信绑定。"
                        ) from exc
                    self._pending_favorite_bindings.pop(record.identity, None)
                    return self.registry.to_item(record, source_status="saved")
                # 已有收藏（含缺少摘要或岗位已变化）保留原快照，与刷新后收藏列表保持同一结果。
                return self._favorite_item(existing, record)
            stored = self.favorite_service.add(record.job)
            if stored.job != JobSnapshot.from_job(record.job):
                return self._favorite_item(stored, record)
            try:
                self.registry.remember_favorite_reference(record.identity, record.snapshot_hash)
            except JobRegistryPersistenceError as exc:
                self._pending_favorite_bindings[record.identity] = record.snapshot_hash
                raise JobRegistryPersistenceError(
                    "收藏已保存，但可信岗位引用未能保存；请重试收藏操作以补全可信绑定。"
                ) from exc
            self._pending_favorite_bindings.pop(record.identity, None)
            return self.registry.to_item(record, source_status="saved")

    def remove_favorite(self, job_identity: str) -> bool:
        """取消收藏并同步清理待重试绑定与可信引用；失败可幂等重试清理。"""
        if self.favorite_service is None:
            raise JobExplorationInvalidRequestError("收藏服务未装配。")
        with self._favorite_lock:
            removed = self.favorite_service.remove(job_identity)
            self._pending_favorite_bindings.pop(job_identity, None)
            try:
                self.registry.forget_favorite_reference(job_identity)
            except JobRegistryPersistenceError as exc:
                raise JobRegistryPersistenceError(
                    "收藏已移除，但可信岗位引用状态未能清理；请重试移除操作。"
                ) from exc
            return removed

    def list_favorites(self, limit: int = 100) -> list[JobExplorationItem]:
        """历史收藏仍可查看；缺少可信来源记录时绝不自动升级为可信岗位。"""
        if self.favorite_service is None:
            raise JobExplorationInvalidRequestError("收藏服务未装配。")
        with self._favorite_lock:
            favorites = self.favorite_service.list_by_user(limit=limit)
            return [self._favorite_item(favorite) for favorite in favorites]

    def list_trusted(self, limit: int = 100) -> list[JobExplorationItem]:
        """只读列出服务端已登记的可信岗位记录。"""
        return [
            self.registry.to_item(record, source_status="saved")
            for record in self.registry.list_records(limit=limit)
        ]

    def match_batch(self, payload: JobExplorationMatchRequest) -> MatchBatchResponse:
        """用户主动确认后对明确范围内的服务端可信岗位做确定性规则匹配与稳定排序。"""
        if payload.confirmed is not True:
            raise JobExplorationInvalidRequestError("请先确认使用当前已生效简历后再匹配。")
        resume = self._active_resume()
        records = [self.registry.require(ref.job_identity, ref.snapshot_hash) for ref in payload.job_refs]
        jobs = [record.job for record in records]
        as_of = payload.as_of or date.today()
        batch = self.matching_service.match(resume, jobs, as_of=as_of, max_candidates=len(jobs))
        by_identity = {record.identity: record for record in records}
        matched_at = batch.matches[0].matched_at if batch.matches else datetime.now(timezone.utc)
        matches: list[JobMatchItem] = []
        for original_index, match in enumerate(batch.matches):
            info = classify_match(match, resume)
            item = self.registry.to_item(by_identity[match.job.identity])
            item.match_category = info["category"]
            item.match_label = info["label"]
            item.risk_flags = info["risk_flags"]
            matches.append(JobMatchItem(
                item=item,
                hard_pass=match.hard_pass,
                criteria=match.criteria,
                preference_mismatches=match.preference_mismatches,
                gaps=match.gaps,
                category=info["category"],
                label=info["label"],
                matched_at=match.matched_at,
                pass_criteria_count=sum(1 for c in match.criteria if c.verdict is MatchVerdict.PASS),
                unknown_criteria_count=sum(1 for c in match.criteria if c.verdict is MatchVerdict.UNKNOWN),
                review_criteria_count=info["review_criteria_count"],
                unverifiable_criteria_count=info["unverifiable_criteria_count"],
                preference_alignment=preference_alignment(match, resume),
                skill_evidence_count=skill_evidence_count(match.job, resume),
                classification_note=info["classification_note"],
                risk_flags=info["risk_flags"],
                original_index=original_index,
            ))
        matches.sort(key=lambda m: match_sort_key(m, m.original_index))
        counts = {key: 0 for key in MATCH_CATEGORY_LABELS}
        for match in matches:
            counts[match.category] += 1
        batch_id = str(uuid4())
        response = MatchBatchResponse(
            batch_id=batch_id,
            scope=payload.scope,
            resume_confirmed_at=resume.confirmed_at,
            as_of=as_of,
            matched_at=matched_at,
            counts=counts,
            matches=matches,
            job_refs=list(payload.job_refs),
        )
        hashes = {ref.job_identity: ref.snapshot_hash for ref in payload.job_refs}
        self._match_batches[batch_id] = (response, hashes)
        while len(self._match_batches) > MAX_MATCH_BATCHES:
            self._match_batches.popitem(last=False)
        return response

    def get_match_batch(self, batch_id: str) -> MatchBatchResponse:
        found = self._match_batches.get(batch_id)
        if found is None:
            raise JobReferenceNotFoundError(f"匹配批次不存在或已过期：{batch_id}")
        response, hashes = found
        current = response.model_copy(deep=True)
        reasons: list[str] = []
        active = self.confirmed_resume_provider() if self.confirmed_resume_provider else None
        if not isinstance(active, ConfirmedResume) or active.confirmed_at != response.resume_confirmed_at:
            reasons.append("当前已生效简历版本已变化，旧匹配结果已失效。")
        if response.as_of != date.today():
            reasons.append("参照日期已变化，截止日期判定需重新计算。")
        for identity, digest in hashes.items():
            record = self.registry.get(identity)
            if record is None or record.snapshot_hash != digest:
                reasons.append(f"岗位 {identity} 的快照已变化，旧匹配结果已失效。")
                break
        if reasons:
            current.is_current = False
            current.stale_reason = " ".join(reasons)
        return current

    def handoff_job(self, payload: TrustedJobHandoffRequest) -> TrustedJobHandoffResponse:
        """把服务端可信岗位写入指定助手会话，并保存精确目标岗位引用。"""
        if self.assistant_service is None:
            raise JobExplorationInvalidRequestError("助手服务未装配，无法建立可信上下文。")
        record = self.registry.require(payload.job_identity, payload.snapshot_hash)
        result = self.assistant_service.set_trusted_jobs(payload.session_id, [record.job])
        # 目标绑定写入同一个 ToolSessionState（模型不可见、不可改）；工具在执行前用它校验引用。
        self.assistant_service.bind_handoff_target(
            payload.session_id,
            record.identity,
            record.snapshot_hash,
            is_current=self.registry.is_current,
        )
        self.registry.bind_session_target(payload.session_id, record.identity, record.snapshot_hash)
        return TrustedJobHandoffResponse(
            session_id=payload.session_id,
            job_identity=record.identity,
            snapshot_hash=record.snapshot_hash,
            target_prompt_ref=f"identity={record.identity}, snapshot_hash={record.snapshot_hash[:16]}",
            origin=record.origin,
            source_label=record.source_label,
            stored_count=result["storedCount"],
            session_job_count=result["sessionJobCount"],
            message="目标岗位已按服务端可信快照绑定；发送与简历授权仍需用户主动确认。",
        )

    def get_handoff_target(self, session_id: str) -> dict:
        return self.registry.session_target(session_id)

    def _get_import_record(self, record_id: str) -> ImportRecord:
        record = self._import_records.get(record_id)
        if record is None:
            raise JobImportError("导入草稿不存在或已过期，请重新粘贴 JD。")
        return record.model_copy(deep=True)

    def _save_import_record(self, record: ImportRecord) -> None:
        self._import_records[record.record_id] = record
        while len(self._import_records) > MAX_IMPORT_RECORDS:
            self._import_records.popitem(last=False)

    @staticmethod
    def _import_response(record: ImportRecord, *, used_model: bool = False) -> ManualImportRecordResponse:
        confirmed_item = None
        if record.confirmed is not None:
            confirmed_item = JobExplorationItem(
                job=record.confirmed.job,
                snapshot_hash=job_snapshot_hash(record.confirmed.job),
                origin="manual_import",
                source_label="手动导入",
                snapshot_kind="manual_import",
                source_status="saved",
                source_message="用户人工核验并确认导入",
                recorded_at=record.confirmed.confirmed_at,
                skill_tags=extract_skill_tags(record.confirmed.job),
            )
        return ManualImportRecordResponse(
            record_id=record.record_id,
            cleaned_text=record.cleaned_text,
            draft=record.draft,
            issues=list(record.issues),
            extracted=record.extracted,
            confirmed_item=confirmed_item,
            used_model=used_model,
            revision=record.revision,
        )

    def prepare_import(self, payload: ManualImportDraftRequest) -> ManualImportRecordResponse:
        """本地清洗并生成工作记录，不调用模型。"""
        try:
            record = self.manual_import_service.prepare(
                raw_text=payload.raw_text,
                title=payload.title,
                company=payload.company,
                origin=payload.origin,
                source_url=payload.source_url,
            )
        except Exception as exc:
            raise JobImportError(str(exc)) from None
        self._save_import_record(record)
        return self._import_response(record)

    def extract_import(self, payload: ManualImportExtractRequest) -> ManualImportRecordResponse:
        """仅在用户明确授权后调用模型结构化提取。"""
        record = self._get_import_record(payload.record_id)
        if record.confirmed is not None:
            raise JobImportError("该记录已确认导入，不能再次提取覆盖；请重新粘贴 JD 创建新的导入记录。")
        if record.revision != payload.expected_revision:
            raise JobImportConflictError("导入记录已被其他操作更新，请刷新后重试。")
        if payload.consented is not True:
            raise JobImportError("尚未同意将招聘文本发送给模型，未调用模型。")
        try:
            updated = self.manual_import_service.extract(record, consented=True)
        except Exception as exc:
            raise JobImportError(str(exc)) from None
        self._save_import_record(updated)
        return self._import_response(updated, used_model=True)

    def local_draft_import(self, payload: ManualImportLocalDraftRequest) -> ManualImportRecordResponse:
        """不调用模型，把用户人工填写的字段固化为待确认草稿。"""
        record = self._get_import_record(payload.record_id)
        if record.confirmed is not None:
            raise JobImportError("该记录已确认，请重新粘贴 JD 创建新的导入记录。")
        if record.revision != payload.expected_revision:
            raise JobImportConflictError("导入记录已被其他操作更新，请刷新后重试。")
        draft = payload.draft.model_copy(deep=True)
        if record.user_title and not draft.title:
            draft.title = record.user_title
        if record.user_company and not draft.company:
            draft.company = record.user_company
        if record.user_source and not draft.origin:
            draft.origin = record.user_source
        if record.user_url and not draft.source_url:
            draft.source_url = record.user_url
        updated = record.model_copy(deep=True, update={
            "draft": draft, "extracted": True, "issues": [],
            "revision": record.revision + 1, "version": record.version + 1,
        })
        self._save_import_record(updated)
        return self._import_response(updated)

    def confirm_import(self, payload: ManualImportConfirmRequest) -> ManualImportRecordResponse:
        """人工核验后确认导入，并登记为服务端可信手动岗位。"""
        record = self._get_import_record(payload.record_id)
        if payload.acknowledged is not True:
            raise JobImportError("请勾选人工核验确认后再导入。")
        pending_payload = self._pending_import_confirmations.get(record.record_id)
        if pending_payload is not None and record.confirmed is not None:
            if payload.model_dump() == pending_payload.model_dump():
                # 原请求重试：不重复确认，只补写可信岗位登记；不因上次确认推进
                # revision 而拒绝，也不重复覆盖已确认快照。
                self._register_confirmed_import(record)
                self._pending_import_confirmations.pop(record.record_id, None)
                return self._import_response(record)
            # 用户已修改输入：按新确认请求继续处理，绝不返回旧待重试结果。
        elif record.revision != payload.expected_revision:
            raise JobImportConflictError("导入记录已被其他操作更新，请刷新后重试。")
        try:
            updated = self.manual_import_service.confirm(
                record,
                draft=payload.draft,
                source_url=payload.source_url,
                title=payload.title,
                company=payload.company,
                origin=payload.origin,
                acknowledged=True,
            )
        except Exception as exc:
            raise JobImportError(str(exc)) from None
        self._save_import_record(updated)
        if updated.confirmed is not None:
            try:
                self._register_confirmed_import(updated)
            except JobRegistryPersistenceError as exc:
                self._pending_import_confirmations[updated.record_id] = payload.model_copy(deep=True)
                raise JobRegistryPersistenceError(
                    "手动岗位已确认并保存在会话中，但可信岗位登记未能保存；"
                    "请重试原确认请求，或修改草稿后提交新的确认请求。"
                ) from exc
            self._pending_import_confirmations.pop(updated.record_id, None)
        return self._import_response(updated)

    def _register_confirmed_import(self, record: ImportRecord) -> None:
        if record.confirmed is None:
            return
        self.registry.record_jobs(
            [record.confirmed.job],
            origin="manual_import",
            source_label="手动导入",
            snapshot_kind="manual_import",
            source_status="saved",
            source_message="用户人工核验并确认导入",
        )


__all__ = ["JobExplorationService", "TrustedJobRegistry", "extract_skill_tags"]

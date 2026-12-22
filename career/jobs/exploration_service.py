"""岗位探索服务端编排：真实搜索、可信岗位登记、规则批量匹配与受控助手交接。"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Literal
from uuid import uuid4

from career.jobs.exploration_errors import (
    JobExplorationInvalidRequestError,
    JobImportError,
    JobReferenceNotFoundError,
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
    ManualImportConfirmRequest,
    ManualImportDraftRequest,
    ManualImportExtractRequest,
    ManualImportLocalDraftRequest,
    ManualImportRecordResponse,
    MatchBatchResponse,
    SourceSearchStatus,
    TrustedJobHandoffRequest,
    TrustedJobRecord,
    job_snapshot_hash,
)
from career.jobs.manual_job_models import ImportRecord
from career.jobs.manual_job_service import ManualJobService
from career.jobs.models import Job, JobQuery, JobSearchStatus
from career.jobs.service import JobService
from career.matching.models import MatchVerdict
from career.matching.service import MatchingService
from career.schemas import ConfirmedResume
from config import ROOT

OFFERDAO_MAX_CITIES = 8
MAX_TRUSTED_RECORDS = 500
MAX_IMPORT_RECORDS = 50
MAX_MATCH_BATCHES = 20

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


class TrustedJobRegistry:
    """服务端唯一的可信岗位记录表：来源、身份、快照摘要、写入时间与有效性。

    前端只能提交 (job_identity, snapshot_hash)，不能提交 Job 对象。
    记录持久化到 .runtime 仅供本机重启后恢复收藏/引用，不作为外部事实来源。
    """

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else ROOT / ".runtime" / "job_exploration_trusted_jobs.json"
        self._records: OrderedDict[str, TrustedJobRecord] = OrderedDict()
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            items = payload.get("records", []) if isinstance(payload, dict) else []
            for raw in items:
                record = TrustedJobRecord.model_validate(raw)
                self._records[record.identity] = record
        except (OSError, ValueError, TypeError):
            # 运行时缓存损坏时从空表开始，不影响真实查询或简历可信源。
            self._records.clear()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"records": [record.model_dump(mode="json") for record in self._records.values()]}
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.path)
        except OSError:
            # 仅影响重启后的恢复；当前进程内记录仍有效。
            pass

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
        now = datetime.now(timezone.utc)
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
            self._records[record.identity] = record
            items.append(self.to_item(record, source_status=source_status, source_message=source_message))
        while len(self._records) > MAX_TRUSTED_RECORDS:
            self._records.popitem(last=False)
        self._save()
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
        )

    def get(self, identity: str) -> TrustedJobRecord | None:
        record = self._records.get(identity)
        return record.model_copy(deep=True) if record is not None else None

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

    def list_favorites(self, limit: int = 100) -> list[JobExplorationItem]:
        if self.favorite_service is None:
            raise JobExplorationInvalidRequestError("收藏服务未装配。")
        favorites = self.favorite_service.list_by_user(limit=limit)
        items: list[JobExplorationItem] = []
        for favorite in favorites:
            snapshot = favorite.job
            identity = snapshot.identity
            record = self.registry.get(identity)
            if record is not None and record.snapshot_hash == job_snapshot_hash(record.job):
                items.append(self.registry.to_item(record, source_status="saved"))
                continue
            # 收藏仓储只保存 JobSnapshot 白名单字段；重建时不推断缺失字段。
            job = Job(
                source=snapshot.source,
                source_job_id=snapshot.source_job_id,
                title=snapshot.title,
                company=snapshot.company,
                cities=list(snapshot.cities),
                source_url=snapshot.source_url,
            )
            items.extend(
                self.registry.record_jobs(
                    [job],
                    origin="favorite",
                    source_label=SOURCE_LABELS.get(snapshot.source, snapshot.source),
                    snapshot_kind="historical_snapshot",
                    source_status="saved",
                    source_message="来自已保存收藏的岗位摘要，详情可能不完整；重新搜索可更新快照。",
                )
            )
        return items

    @staticmethod
    def _category(match) -> tuple[str, str]:
        has_fail = any(item.verdict is MatchVerdict.FAIL for item in match.criteria)
        has_unknown = any(item.verdict is MatchVerdict.UNKNOWN for item in match.criteria)
        has_stale = any(gap.startswith("[数据时效]") for gap in match.gaps)
        if has_fail:
            return "hard_mismatch", MATCH_CATEGORY_LABELS["hard_mismatch"]
        if has_unknown or match.preference_mismatches or has_stale:
            return "needs_review", MATCH_CATEGORY_LABELS["needs_review"]
        return "condition_match", MATCH_CATEGORY_LABELS["condition_match"]

    def match_batch(self, payload: JobExplorationMatchRequest) -> MatchBatchResponse:
        """用户主动确认后对明确范围内的服务端可信岗位做确定性规则匹配。"""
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
        for match in batch.matches:
            category, label = self._category(match)
            item = self.registry.to_item(by_identity[match.job.identity])
            item.match_category = category
            item.match_label = label
            matches.append(JobMatchItem(
                item=item,
                hard_pass=match.hard_pass,
                criteria=match.criteria,
                preference_mismatches=match.preference_mismatches,
                gaps=match.gaps,
                category=category,
                label=label,
                matched_at=match.matched_at,
                pass_criteria_count=sum(1 for c in match.criteria if c.verdict is MatchVerdict.PASS),
                unknown_criteria_count=sum(1 for c in match.criteria if c.verdict is MatchVerdict.UNKNOWN),
            ))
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

    def handoff_job(self, payload: TrustedJobHandoffRequest) -> dict:
        """把服务端可信岗位写入指定助手会话；前端只传查找键。"""
        if self.assistant_service is None:
            raise JobExplorationInvalidRequestError("助手服务未装配，无法建立可信上下文。")
        record = self.registry.require(payload.job_identity, payload.snapshot_hash)
        result = self.assistant_service.set_trusted_jobs(payload.session_id, [record.job])
        return {
            "session_id": payload.session_id,
            "job_identity": record.identity,
            "snapshot_hash": record.snapshot_hash,
            "origin": record.origin,
            "source_label": record.source_label,
            "stored_count": result["storedCount"],
            "session_job_count": result["sessionJobCount"],
        }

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
            self.registry.record_jobs(
                [updated.confirmed.job],
                origin="manual_import",
                source_label="手动导入",
                snapshot_kind="manual_import",
                source_status="saved",
                source_message="用户人工核验并确认导入",
            )
        return self._import_response(updated)


__all__ = ["JobExplorationService", "TrustedJobRegistry", "extract_skill_tags"]
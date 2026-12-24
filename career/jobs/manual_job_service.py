"""P2-02-F：粘贴 JD → 同意调用 → 结构化与证据校验 → 编辑确认 → 统一手动 Job。"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from uuid import UUID, uuid4
from pathlib import Path
from urllib.parse import urlsplit

from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate, HumanMessagePromptTemplate
from pydantic import ValidationError

from career.jobs.manual_job_models import (
    ImportIssue,
    ImportNotice,
    ImportRecord,
    JobDraft,
    JobExtraction,
    LABEL_MAP,
    ManualJobNotice,
    ConfirmedImportJob,
)
from career.jobs.models import Job, JobFreshness, JobStatus, RecruitType
from config import ROOT
from model.factory import get_chat_model

MAX_JD_CHARS = 30_000
JOB_PROMPT_PATH = ROOT / "prompts" / "job_import.txt"
SOURCE = "manual"
_FIELDS = ("title", "company", "description", "requirements", "degree_min",
           "grad_year", "published_at", "deadline", "validity_note")
_LIST_FIELDS = ("cities", "recruit_labels")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR = re.compile(r"^\d{4}$")
_CONTROL_CHARS = {code: None for code in range(32) if code not in (9, 10)}
_CONTROL_CHARS.update({code: None for code in range(127, 160)})
_ZERO_WIDTH_CHARS = {ord(char): None for char in "\ufeff\u200b\u200c\u200d"}
_PROMPT = None


def _notice(reason: ManualJobNotice, message: str) -> ImportNotice:
    return ImportNotice(reason, message)


def load_job_prompt() -> str:
    """读独立提示词；测试可 patch 缓存以核对发送内容。"""
    global _PROMPT
    if _PROMPT is None:
        _PROMPT = JOB_PROMPT_PATH.read_text(encoding="utf-8")
    return _PROMPT


def clean_job_text(text: object, *, max_chars: int = MAX_JD_CHARS) -> str:
    """本地清洗并做长度校验，绝不调用模型。保留换行、段落与字面内容。"""
    if not isinstance(text, str):
        raise _notice(ManualJobNotice.EMPTY_TEXT, "待导入的 JD 必须是文本字符串。")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.translate(_CONTROL_CHARS).translate(_ZERO_WIDTH_CHARS)
    lines: list[str] = []
    for raw_line in normalized.split("\n"):
        line = raw_line.strip()
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    cleaned = "\n".join(lines).strip()
    if not cleaned:
        raise _notice(ManualJobNotice.EMPTY_TEXT, "请粘贴非空的 JD 文本；尚未调用模型。")
    if len(cleaned) > max_chars:
        raise _notice(ManualJobNotice.TOO_LONG,
                      f"JD 超过 {max_chars} 字符上限，请精简后重试；尚未调用模型。")
    return cleaned


def normalize_source_url(value: object) -> str | None:
    """仅接受可明确识别的 HTTP(S) 链接；不下载、不探测、不成为投递入口。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise _notice(ManualJobNotice.BAD_URL, "原始链接格式无效；请填写 http(s) 地址或留空。")
    text = value.strip()
    if not text:
        return None
    if any(char.isspace() or ord(char) < 32 for char in text) or len(text) > 2048:
        raise _notice(ManualJobNotice.BAD_URL, "原始链接格式无效；请填写不含空白的 http(s) 地址或留空。")
    try:
        parsed = urlsplit(text)
        _ = parsed.port
    except ValueError:
        raise _notice(ManualJobNotice.BAD_URL, "原始链接格式无效；请检查端口后重试。") from None
    if (parsed.scheme.lower() not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None):
        raise _notice(ManualJobNotice.BAD_URL, "原始链接仅支持带主机名的 http(s) 地址（不含内嵌账号）。")
    return text


def prepare_record(*, raw_text: str, title: str = "", company: str = "",
                   origin: str = "", source_url: str = "", record_id: str = "") -> ImportRecord:
    """只做本地校验/清洗，不接触模型；作为 UI 或复用调用方的入口。"""
    cleaned = clean_job_text(raw_text)
    user_title, user_company, user_origin = title.strip(), company.strip(), origin.strip()
    if len(user_title) > 200 or len(user_company) > 200 or len(user_origin) > 200:
        raise _notice(ManualJobNotice.INVALID_DRAFT, "岗位名称、公司或招聘来源名称过长，请精简。")
    normalized_url = normalize_source_url(source_url)
    return ImportRecord(
        record_id=record_id or str(uuid4()),
        raw_text=raw_text, cleaned_text=cleaned, user_title=user_title,
        user_company=user_company, user_source=user_origin,
        user_url=normalized_url or "",
    )


def build_import_messages(cleaned_text: str, *, prompt: str | None = None):
    """系统提示与数据消息分离；JD 只放 user 数据，不拼入提示词。"""
    template = ChatPromptTemplate.from_messages([
        SystemMessage(content=prompt if prompt is not None else load_job_prompt()),
        HumanMessagePromptTemplate.from_template("{jd_text}"),
    ])
    return template.invoke({"jd_text": cleaned_text}).to_messages()


def _get(extraction, field: str):
    if isinstance(extraction, dict):
        return extraction.get(field)
    return getattr(extraction, field)


def _to_pair(value, field: str, issues: list[ImportIssue]):
    # 允许 SimpleNamespace/Object-attribute 形式及字段 dict 形式，但不信任任意对象。
    raw_value = _get(value, "value") if not isinstance(value, str) else value
    raw_evidence = _get(value, "evidence") if not isinstance(value, str) else ""
    if raw_value is None:
        raw_value = ""
    if raw_evidence is None:
        raw_evidence = ""
    if not isinstance(raw_value, str) or not isinstance(raw_evidence, str):
        issues.append(ImportIssue(field=field, message="模型返回的字段或证据不是文本，已忽略。"))
        return "", ""
    return raw_value.strip(), raw_evidence.strip()


def _issue(issues: list[ImportIssue], field: str, message: str, value: str = "", evidence: str = ""):
    issues.append(ImportIssue(field=field, message=message, value=value, evidence=evidence))


def _valid_text(field: str, value, *, cleaned_text: str, issues: list[ImportIssue]):
    value_text, evidence = _to_pair(value, field, issues)
    if not value_text:
        if evidence:
            _issue(issues, field, "模型给出了证据但没有字段值，证据已忽略。", evidence=evidence)
        return ""
    if not evidence or evidence not in cleaned_text:
        _issue(issues, field, "字段缺少原始 JD 中逐字出现的有效证据，已留空。", value_text, evidence)
        return ""
    if value_text not in evidence:
        _issue(issues, field, "字段值未逐字出现在它给出的原文证据中，已留空。", value_text, evidence)
        return ""
    return value_text


def _chinese_date_matches(value: str, evidence: str) -> bool:
    """按提示词约定：仅明确年月日可转 ISO；没有任何偏移、推算或部分日期。"""
    year, month, day = (int(part) for part in value.split("-"))
    pattern = rf"(?<!\d){year}年0?{month}月0?{day}日"
    return re.search(pattern, evidence) is not None


def _valid_date(field: str, value, *, cleaned_text: str, issues: list[ImportIssue]):
    value_text, evidence = _to_pair(value, field, issues)
    if not value_text:
        if evidence:
            _issue(issues, field, "模型给出了证据但没有字段值，证据已忽略。", evidence=evidence)
        return None
    if not evidence or evidence not in cleaned_text:
        _issue(issues, field, "日期缺少原始 JD 中逐字出现的有效证据，已留空。", value_text, evidence)
        return None
    if not _DATE.fullmatch(value_text):
        _issue(issues, field, "日期不是 YYYY-MM-DD 格式；不得猜测或计算日期，已留空。", value_text, evidence)
        return None
    try:
        parsed = date.fromisoformat(value_text)
    except ValueError:
        _issue(issues, field, "日期无效，已留空。", value_text, evidence)
        return None
    if value_text not in evidence and not _chinese_date_matches(value_text, evidence):
        _issue(issues, field, "日期值未以相同年月日出现在它给出的原文证据中，已留空。", value_text, evidence)
        return None
    return parsed


def _valid_year(value, *, cleaned_text: str, issues: list[ImportIssue]):
    text = _valid_text("grad_year", value, cleaned_text=cleaned_text, issues=issues)
    if not text:
        return None
    if not _YEAR.fullmatch(text) or not 1900 <= int(text) <= 2200:
        _issue(issues, "grad_year", "毕业届次应为四位年份，已留空。", text)
        return None
    return int(text)


def _valid_list(field: str, value, *, cleaned_text: str, issues: list[ImportIssue]):
    if value is None:
        return []
    if not isinstance(value, list):
        _issue(issues, field, "列表字段格式无效，已忽略。")
        return []
    values: list[str] = []
    for index, item in enumerate(value):
        path = f"{field}[{index}]"
        text = _valid_text(path, item, cleaned_text=cleaned_text, issues=issues)
        if text and text not in values:
            values.append(text)
    return values


def validate_job_extraction(extraction, cleaned_text: str) -> tuple[JobDraft, list[ImportIssue]]:
    """逐字段核对原文；无效或无证据的事实清空并在 issues 保留模型值供核对。

    证据逐字存在只说明 model 没有捏造字样，不证明招聘条件真实或当前仍在招。
    """
    if not hasattr(extraction, "__getattr__") and not isinstance(extraction, dict):
        raise TypeError("待校验的提取结果无效")
    issues: list[ImportIssue] = []
    valid: dict[str, object] = {}
    evidence: dict[str, str] = {}
    for field in _FIELDS:
        if field in ("published_at", "deadline"):
            value = _valid_date(field, _get(extraction, field), cleaned_text=cleaned_text, issues=issues)
            if value is not None:
                valid[field] = value
                evidence[field] = _to_pair(_get(extraction, field), field, issues)[1]
        elif field == "grad_year":
            value = _valid_year(_get(extraction, field), cleaned_text=cleaned_text, issues=issues)
            if value is not None:
                valid[field] = value
                evidence[field] = _to_pair(_get(extraction, field), field, issues)[1]
        else:
            value = _valid_text(field, _get(extraction, field), cleaned_text=cleaned_text, issues=issues)
            if value:
                valid[field] = value
                evidence[field] = _to_pair(_get(extraction, field), field, issues)[1]
    for field in _LIST_FIELDS:
        values = _valid_list(field, _get(extraction, field), cleaned_text=cleaned_text, issues=issues)
        if values:
            valid[field] = values
            for item in _get(extraction, field):
                text = _get(item, "value") if not isinstance(item, str) else item
                _, ev = _to_pair(item, field, [])
                if isinstance(text, str) and ev and ev in cleaned_text and text.strip() in ev:
                    evidence[field] = ev
                    break
    labels = list(valid.get("recruit_labels", []))
    types = [LABEL_MAP.get(label.strip().lower(), LABEL_MAP.get(label.strip())) for label in labels]
    # 标签不能仅凭未经原文核对的语义新增，未识别标签保留但不猜类型。
    valid["recruit_types"] = list(dict.fromkeys(item for item in types if item is not None))
    try:
        draft = JobDraft(**valid, evidence=evidence,
                         evidence_fields=set(evidence.keys()))
    except ValidationError as exc:
        # 若模型返回跨字段矛盾（如截止日早于发布日期），不 silently 保留无效组合。
        for error in exc.errors():
            field = ".".join(str(part) for part in error["loc"])
            _issue(issues, field, "字段组合无效或模型输出格式不符，已清除相关日期或字段：" + error["msg"])
        for field in ("published_at", "deadline"):
            if any(error["loc"] and error["loc"][0] == field for error in exc.errors()):
                valid.pop(field, None)
                evidence.pop(field, None)
                valid["recruit_types"] = [LABEL_MAP.get(label.lower()) for label in labels
                                          if LABEL_MAP.get(label.lower()) is not None]
        try:
            draft = JobDraft(**valid, evidence=evidence, evidence_fields=set(evidence.keys()))
        except ValidationError:
            draft = JobDraft()
    return draft, issues


class ManualJobService:
    """模型调用只在显式授权且调用 extract_once 时发生；用户确认后才生成 Job。"""

    def __init__(self, *, model=None, max_chars: int = MAX_JD_CHARS):
        self.model = model
        self.max_chars = max_chars

    def prepare(self, *, raw_text: str, title: str = "", company: str = "",
                origin: str = "", source_url: str = "", record_id: str = "") -> ImportRecord:
        record = prepare_record(raw_text=raw_text, title=title, company=company,
                                origin=origin, source_url=source_url, record_id=record_id)
        if len(record.cleaned_text) > self.max_chars:
            raise _notice(ManualJobNotice.TOO_LONG, f"JD 超过 {self.max_chars} 字符上限，请精简后重试。")
        return record

    def extract(self, record: ImportRecord, *, consented: bool = False) -> ImportRecord:
        """一次结构化调用；未明确同意直接拒绝，失败保留原文且不写空草稿。"""
        if not isinstance(record, ImportRecord) or not record.cleaned_text.strip():
            raise _notice(ManualJobNotice.EMPTY_TEXT, "请先粘贴并预览有效的 JD 文本。")
        if record.confirmed is not None:
            raise _notice(
                ManualJobNotice.CONFIRMED,
                "该记录已确认导入，不能再次提取覆盖；请重新粘贴 JD 创建新的导入记录。",
            )
        if consented is not True:
            raise _notice(ManualJobNotice.NOT_AUTHORIZED, "尚未同意把文本发送给外部模型，未调用模型。")
        # 调用前若被篡改的超长原文不再使用；不调用外部模型。
        if len(record.cleaned_text) > self.max_chars:
            raise _notice(ManualJobNotice.TOO_LONG, "JD 超过长度上限，未调用模型。")
        try:
            model = self.model if self.model is not None else get_chat_model()
            structured = model.with_structured_output(JobExtraction)
            result = structured.invoke(build_import_messages(record.cleaned_text))
        except ImportNotice:
            raise
        except Exception as exc:
            raise _notice(ManualJobNotice.MODEL_FAILED,
                          "JD 结构化提取失败：模型调用失败或输出不符合约定格式。"
                          "原始文本已保留；请检查 CHAT 配置和模型的 Structured Output 支持。") from None
        if isinstance(result, JobExtraction):
            extraction = result
        elif isinstance(result, dict):
            try:
                extraction = JobExtraction.model_validate(result)
            except ValidationError:
                raise _notice(ManualJobNotice.INVALID_OUTPUT,
                              "模型未返回有效的结构化 JD 结果，原草稿没有改变。") from None
        else:
            raise _notice(ManualJobNotice.INVALID_OUTPUT,
                          "模型未返回有效的结构化 JD 结果，原草稿没有改变。")
        try:
            draft, issues = validate_job_extraction(extraction, record.cleaned_text)
        except Exception:
            raise _notice(ManualJobNotice.INVALID_OUTPUT, "模型结果校验失败，原草稿没有改变。") from None
        # 用户在粘贴前明确填写的名称/公司/来源/原始链接是人工输入，优先
        # 带入待确认草稿并标记为用户提供，不冒充模型原文证据。未填写时才
        # 保留模型有证据的输出；用户可在下一步继续修改并最终确认。
        prefills = {"title": record.user_title, "company": record.user_company,
                    "origin": record.user_source, "source_url": record.user_url}
        for field, value in prefills.items():
            if value:
                setattr(draft, field, value)
                draft.evidence_fields.discard(field)
                draft.evidence.pop(field, None)
        return record.model_copy(deep=True, update={
            "draft": draft, "issues": issues, "extracted": True,
            "revision": record.revision + 1, "version": record.version + 1,
        })

    @staticmethod
    def _normalized_lists(draft: JobDraft) -> JobDraft:
        draft = draft.model_copy(deep=True)
        draft.cities = list(dict.fromkeys(city.strip() for city in draft.cities if city.strip()))
        draft.recruit_labels = list(dict.fromkeys(label.strip() for label in draft.recruit_labels if label.strip()))
        draft.recruit_types = list(dict.fromkeys(draft.recruit_types))
        return draft

    def update_draft(self, record: ImportRecord, draft: JobDraft, *, source_url: str | None = None) -> ImportRecord:
        """保存用户修订；任何内容变化清除确认，未变字段保留模型证据，变更字段为新用户提供。"""
        if not isinstance(record, ImportRecord) or not record.extracted:
            raise _notice(ManualJobNotice.NOT_EXTRACTED, "请先完成结构化提取，再编辑待确认草稿。")
        if not isinstance(draft, JobDraft):
            raise _notice(ManualJobNotice.INVALID_DRAFT, "草稿格式无效，无法保存。")
        old = record.draft
        incoming = self._normalized_lists(draft)
        try:
            # Pydantic models are mutable; re-run cross-field validators on user edits.
            incoming = JobDraft.model_validate(incoming.model_dump())
        except ValidationError as exc:
            reason = exc.errors()[0].get("msg", "字段格式无效") if exc.errors() else "字段格式无效"
            raise _notice(ManualJobNotice.INVALID_DRAFT, "待确认草稿无效：" + str(reason)) from None
        # 用户界面的字段就是修改来源；不信任调用方传入的子对象证据或 model_fields。
        incoming.evidence = dict(old.evidence)
        incoming.evidence_fields = set()
        for field in JOB_FIELDS:
            old_value, new_value = getattr(old, field), getattr(incoming, field)
            if old_value == new_value:
                if field in old.evidence_fields:
                    incoming.evidence_fields.add(field)
                continue
            incoming.evidence.pop(field, None)
        # 未修改的字段保留证据；列表字段只要有一项变动就全部清除模型证据。
        for field in ("cities", "recruit_labels"):
            if getattr(old, field) != getattr(incoming, field):
                incoming.evidence.pop(field, None)
                incoming.evidence_fields.discard(field)
        incoming.evidence = {key: value for key, value in incoming.evidence.items()
                             if key in incoming.evidence_fields}
        if incoming.recruit_labels != old.recruit_labels and incoming.recruit_types == old.recruit_types:
            # If the user changed only the explicit labels, do not leave a stale
            # normalized type from the old label; infer only from explicit known labels.
            incoming.recruit_types = list(dict.fromkeys(
                LABEL_MAP[label.lower()] for label in incoming.recruit_labels
                if label.lower() in LABEL_MAP
            ))
        old_url = old.source_url
        candidate_url = source_url if source_url is not None else incoming.source_url
        normalized_url = normalize_source_url(candidate_url or "")
        incoming.source_url = normalized_url
        if normalized_url != old_url:
            incoming.evidence_fields.discard("source_url")
        changed = incoming != old
        if not changed:
            return record.model_copy(deep=True)
        return record.model_copy(deep=True, update={
            "draft": incoming, "confirmed": None, "revision": record.revision + 1, "version": record.version + 1,
        })

    def confirm(self, record: ImportRecord, *, draft: JobDraft, source_url: str | None = None,
                title: str = "", company: str = "", origin: str = "", acknowledged: bool = False) -> ImportRecord:
        """先合并草稿，再要求明确勾选；两次确认同一 UUID 对应一个会话岗位。"""
        if not isinstance(record, ImportRecord) or not record.extracted:
            raise _notice(ManualJobNotice.NOT_EXTRACTED, "请先完成结构化提取并核对，再确认导入。")
        updated = self.update_draft(record, draft, source_url=source_url)
        if acknowledged is not True:
            raise _notice(ManualJobNotice.CONFIRMATION_REQUIRED, "请勾选确认，已核对 JD 原文、字段和未解决的提示。")
        # 最终必填字段只采用显式核对后的表单值或已保存草稿；初始可选输入
        # 由界面预填进最终表单，不能在未呈现给用户核对时静默回退为必填项。
        chosen_title = (title.strip() or updated.draft.title).strip()
        chosen_company = (company.strip() or updated.draft.company).strip()
        chosen_origin = (origin.strip() or updated.draft.origin or "").strip()
        if not chosen_title or not chosen_company:
            raise _notice(ManualJobNotice.NEEDS_TITLE_COMPANY, "生成统一 Job 前请补全岗位名称和公司。")
        if len(chosen_title) > 200 or len(chosen_company) > 200 or len(chosen_origin) > 200:
            raise _notice(ManualJobNotice.INVALID_DRAFT, "岗位名称、公司或来源名称过长，请精简。")
        pending = updated.draft.model_copy(deep=True)
        pending.title, pending.company, pending.origin = chosen_title, chosen_company, chosen_origin or None
        # update_draft 内部会把用户补齐的标题/公司视为用户字段，不再声称来自模型。
        for field in ("title", "company", "origin"):
            original = getattr(updated.draft, field)
            if original != getattr(pending, field):
                pending.evidence_fields.discard(field)
                pending.evidence.pop(field, None)
        try:
            job = job_from_draft(pending, source_job_id=record.record_id)
        except (ValueError, ValidationError) as exc:
            raise _notice(ManualJobNotice.INVALID_DRAFT, "无法生成统一岗位：" + str(exc)) from None
        snapshot = ConfirmedImportJob(
            job=job, jd_text=updated.cleaned_text, draft=pending.model_copy(deep=True),
            confirmed_at=datetime.now(timezone.utc),
        )
        return updated.model_copy(deep=True, update={
            "draft": pending, "confirmed": snapshot, "revision": updated.revision + 1,
            "version": updated.version + 1,
        })


JOB_FIELDS = (
    "title", "company", "cities", "recruit_types", "recruit_labels", "description",
    "requirements", "degree_min", "grad_year", "published_at", "deadline",
    "validity_note", "origin", "source_url",
)


def job_from_draft(draft: JobDraft, *, source_job_id: str) -> Job:
    """仅由已确认的 JobDraft 映射；不把原始链接填为详情/投递入口。"""
    if not isinstance(draft, JobDraft):
        raise ValueError("缺少已确认草稿")
    try:
        normalized = JobDraft.model_validate(draft.model_dump()).model_copy(deep=True)
    except ValidationError as exc:
        raise ValueError(str(exc.errors()[0].get("msg", "草稿字段无效"))) from None
    normalized.cities = list(dict.fromkeys(city.strip() for city in normalized.cities if city.strip()))
    normalized.recruit_labels = list(dict.fromkeys(label.strip() for label in normalized.recruit_labels if label.strip()))
    if not normalized.title.strip() or not normalized.company.strip():
        raise ValueError("岗位名称和公司不能为空")
    # 身份由内部会话记录 UUID 给出；而不是任何 URL 或内容哈希。
    source_url = normalize_source_url(normalized.source_url)
    return Job(
        source=SOURCE, source_job_id=str(UUID(source_job_id)), title=normalized.title,
        company=normalized.company, cities=normalized.cities,
        recruit_types=list(dict.fromkeys(normalized.recruit_types or [
            LABEL_MAP[label.lower()] for label in normalized.recruit_labels
            if LABEL_MAP.get(label.lower()) is not None
        ])), recruit_labels=normalized.recruit_labels,
        description=normalized.description, requirements=normalized.requirements,
        degree_min=normalized.degree_min, grad_year=normalized.grad_year,
        published_at=normalized.published_at, deadline=normalized.deadline,
        observed_at=None, freshness=JobFreshness.UNKNOWN, status=JobStatus.UNKNOWN,
        validity_note=normalized.validity_note, source_url=source_url,
        detail_url=None, apply_url=None,
    )

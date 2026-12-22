"""简历清洗、结构化提取、证据校验，以及修正和确认流程。

本模块不保存文件或会话状态。调用方持有 ResumeRecord，服务每次返回新的记录。
"""
from datetime import datetime, timezone
from pathlib import Path

from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate

from career.parsers import ParserFactory, ResumeParseError, UnsupportedResumeTypeError
from career.schemas import (
    ConfirmedResume,
    ConflictStatement,
    EvidenceFact,
    JobPreferences,
    ProjectExperience,
    ResumeConflict,
    ResumeExtraction,
    ResumeIssue,
    ResumeProfile,
    ResumeRecord,
    Skill,
)
from config import ROOT
from model.factory import get_chat_model

MAX_RESUME_BYTES = 5 * 1024 * 1024
MAX_RESUME_CHARS = 80_000
RESUME_PROMPT_PATH = ROOT / "prompts" / "resume.txt"
SCALAR_FIELDS = ("name", "school", "major", "grade", "work_experience_years")
PREFERENCE_FIELDS = ("target_roles", "target_cities", "availability")

# 删除异常控制字符，但保留换行和制表符，稍后按行处理空白。
_CONTROL_CHARS = {code: None for code in range(32) if code not in (9, 10)}
_CONTROL_CHARS.update({code: None for code in range(127, 160)})
_ZERO_WIDTH_CHARS = {ord(char): None for char in "\ufeff\u200b\u200c\u200d"}


class ResumeError(ValueError):
    """简历流程中可向用户说明的错误基类。"""


class ResumeFileError(ResumeError):
    """文件为空、过大或提取结果不可用。"""


class ResumeExtractionError(ResumeError):
    """模型配置、调用或结构化输出失败。"""


class ResumeWorkflowError(ResumeError):
    """修正或确认操作的输入不符合当前流程。"""


class ResumeConsentRequiredError(ResumeError):
    """尚未明确同意把简历文本发送给外部模型。"""


class ResumeConflictError(ResumeError):
    """草稿版本已变化，不能覆盖或重复执行当前操作。"""


class ResumeNotFoundError(ResumeError):
    """简历草稿、页面或确认版本不存在。"""


class ResumePersistenceError(ResumeError):
    """本地简历存储不可用。"""


def clean_resume_text(text: str) -> str:
    """清理空白、控制字符和换行，同时保留段落、标点和技术名称。"""
    if not isinstance(text, str):
        raise TypeError("待清洗的简历文本必须是字符串")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.translate(_CONTROL_CHARS).translate(_ZERO_WIDTH_CHARS)

    lines = []
    for raw_line in normalized.split("\n"):
        # split 只折叠空白；Python、C++、C#、.NET、Vue.js 等名称原样保留。
        line = " ".join(raw_line.split())
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            # 多个连续空行只保留一个，用来分隔段落。
            lines.append("")
    return "\n".join(lines).strip()


def build_extraction_messages(cleaned_text: str) -> list[BaseMessage]:
    """把提示词作为系统消息，简历正文单独作为用户数据消息。"""
    prompt_text = RESUME_PROMPT_PATH.read_text(encoding="utf-8")
    prompt = ChatPromptTemplate.from_messages(
        [
            SystemMessage(content=prompt_text),
            ("human", "{resume_text}"),
        ]
    )
    return prompt.invoke({"resume_text": cleaned_text}).to_messages()


def _has_valid_evidence(evidence: str, cleaned_text: str) -> bool:
    """只检查去掉首尾空白后的证据是否逐字存在，不判断事实本身是否正确。"""
    return bool(evidence) and evidence in cleaned_text


def validate_extraction(
    extraction: ResumeExtraction,
    cleaned_text: str,
) -> tuple[ResumeProfile, JobPreferences, list[ResumeIssue]]:
    """校验原文证据并隔离无效字段，返回可编辑草稿和明确的校验问题。

    无效技能、项目不会进入画像；无效字段被清空，其原值保留在 issue 中供核对。
    证据存在并不等于事实正确，最终仍需要用户查看并确认。
    """
    if not isinstance(extraction, ResumeExtraction):
        raise TypeError("待校验的结果必须是 ResumeExtraction")

    profile = extraction.profile.model_copy(deep=True)
    preferences = extraction.preferences.model_copy(deep=True)
    issues: list[ResumeIssue] = []

    # 先校验模型报告的矛盾。矛盾的证据也必须真实存在，且确实是不同说法。
    valid_conflicts: list[ResumeConflict] = []
    conflict_fields = set()
    for index, conflict in enumerate(profile.conflicts):
        conflict_path = f"profile.conflicts[{index}]"
        field = conflict.field.strip()
        if field not in SCALAR_FIELDS:
            issues.append(
                ResumeIssue(
                    path=conflict_path,
                    message=f"无法识别的冲突字段“{field}”，已忽略该冲突记录。",
                    value=field,
                )
            )
            continue

        statements = []
        valid = True
        for statement_index, statement in enumerate(conflict.statements):
            value = statement.value.strip()
            evidence = statement.evidence.strip()
            statement_path = f"{conflict_path}.statements[{statement_index}]"
            if not value or not _has_valid_evidence(evidence, cleaned_text):
                issues.append(
                    ResumeIssue(
                        path=statement_path,
                        message="矛盾说法的证据无效或缺失，已忽略整条冲突记录。",
                        value=value,
                        evidence=evidence,
                    )
                )
                valid = False
                break
            if value not in evidence:
                issues.append(
                    ResumeIssue(
                        path=statement_path,
                        message="矛盾说法的值未逐字出现在所给证据中，已忽略整条冲突记录。",
                        value=value,
                        evidence=evidence,
                    )
                )
                valid = False
                break
            statements.append(ConflictStatement(value=value, evidence=evidence))

        if not valid:
            continue
        if len({statement.value for statement in statements}) < 2:
            issues.append(
                ResumeIssue(
                    path=conflict_path,
                    message="冲突记录少于两种不同说法，未采信该冲突记录。",
                )
            )
            continue

        valid_conflicts.append(
            ResumeConflict(field=field, statements=statements, note=conflict.note.strip())
        )
        conflict_fields.add(field)

    profile.conflicts = valid_conflicts

    for field in SCALAR_FIELDS:
        fact = getattr(profile, field)
        value = fact.value.strip()
        evidence = fact.evidence.strip()
        path = f"profile.{field}"

        if field in conflict_fields:
            if value or evidence:
                issues.append(
                    ResumeIssue(
                        path=path,
                        message="该字段存在矛盾说法，模型给出的确定值未被采信，已清空，请核对后填写。",
                        value=value,
                        evidence=evidence,
                    )
                )
            setattr(profile, field, EvidenceFact())
            continue

        if not value:
            if evidence:
                issues.append(
                    ResumeIssue(
                        path=path,
                        message="模型只给出了证据却没有字段值，已忽略该证据。",
                        evidence=evidence,
                    )
                )
            setattr(profile, field, EvidenceFact())
            continue

        if not _has_valid_evidence(evidence, cleaned_text):
            issues.append(
                ResumeIssue(
                    path=path,
                    message="字段缺少有效原文证据，已清空该字段。",
                    value=value,
                    evidence=evidence,
                )
            )
            setattr(profile, field, EvidenceFact())
            continue

        if value not in evidence:
            issues.append(
                ResumeIssue(
                    path=path,
                    message="字段值未逐字出现在所给证据中，已清空该字段。",
                    value=value,
                    evidence=evidence,
                )
            )
            setattr(profile, field, EvidenceFact())
            continue

        setattr(profile, field, EvidenceFact(value=value, evidence=evidence))

    valid_skills = []
    for index, skill in enumerate(profile.skills):
        name = skill.name.strip()
        evidence = skill.evidence.strip()
        if not name:
            if evidence:
                issues.append(
                    ResumeIssue(
                        path=f"profile.skills[{index}]",
                        message="技能没有名称，已忽略该条技能。",
                        evidence=evidence,
                    )
                )
            continue
        if not _has_valid_evidence(evidence, cleaned_text) or name not in evidence:
            issues.append(
                ResumeIssue(
                    path=f"profile.skills[{index}]",
                    message="技能缺少有效原文证据，或名称未逐字出现在证据中，已从画像中移除。",
                    value=name,
                    evidence=evidence,
                )
            )
            continue
        valid_skills.append(Skill(name=name, evidence=evidence))
    profile.skills = valid_skills

    valid_projects = []
    for index, project in enumerate(profile.projects):
        path = f"profile.projects[{index}]"
        name = project.name.strip()
        description = project.description.strip()
        evidence = project.evidence.strip()
        tech_stack = [item.strip() for item in project.tech_stack if item.strip()]

        if not name:
            if description or tech_stack or evidence:
                issues.append(
                    ResumeIssue(
                        path=path,
                        message="项目缺少名称，已从画像中移除。",
                        value=description,
                        evidence=evidence,
                    )
                )
            continue

        problem = ""
        if not _has_valid_evidence(evidence, cleaned_text):
            problem = "项目缺少有效的原文证据。"
        elif name not in evidence:
            problem = "项目名称未逐字出现在证据中。"
        elif description and description not in evidence:
            problem = "项目描述未逐字出现在证据中。"
        else:
            for item in tech_stack:
                if item not in evidence:
                    problem = f"技术栈“{item}”未逐字出现在项目证据中。"
                    break

        if problem:
            issues.append(
                ResumeIssue(
                    path=path,
                    message=problem + "已从画像中移除该项目。",
                    value=name,
                    evidence=evidence,
                )
            )
            continue

        valid_projects.append(
            ProjectExperience(
                name=name,
                description=description,
                tech_stack=tech_stack,
                evidence=evidence,
            )
        )
    profile.projects = valid_projects

    valid_preference_evidence = {}
    for field in PREFERENCE_FIELDS:
        field_value = getattr(preferences, field)
        evidence = preferences.evidence.get(field, "").strip()
        path = f"preferences.{field}"

        if field in ("target_roles", "target_cities"):
            values = [item.strip() for item in field_value if item.strip()]
            setattr(preferences, field, values)
            if not values:
                if evidence:
                    issues.append(
                        ResumeIssue(
                            path=path,
                            message="求职意向为空却附带了证据，已忽略该证据。",
                            evidence=evidence,
                        )
                    )
                continue
            value_text = "、".join(values)
            if not _has_valid_evidence(evidence, cleaned_text) or any(
                item not in evidence for item in values
            ):
                issues.append(
                    ResumeIssue(
                        path=path,
                        message="求职意向缺少有效原文证据，或内容未逐字出现在证据中，已清空，可由用户补充。",
                        value=value_text,
                        evidence=evidence,
                    )
                )
                setattr(preferences, field, [])
                continue
            valid_preference_evidence[field] = evidence
        else:
            value = field_value.strip()
            setattr(preferences, field, value)
            if not value:
                if evidence:
                    issues.append(
                        ResumeIssue(
                            path=path,
                            message="到岗时间为空却附带了证据，已忽略该证据。",
                            evidence=evidence,
                        )
                    )
                continue
            if not _has_valid_evidence(evidence, cleaned_text) or value not in evidence:
                issues.append(
                    ResumeIssue(
                        path=path,
                        message="到岗时间缺少有效原文证据，或内容未逐字出现在证据中，已清空，可由用户补充。",
                        value=value,
                        evidence=evidence,
                    )
                )
                setattr(preferences, field, "")
                continue
            valid_preference_evidence[field] = evidence

    for key in preferences.evidence:
        if key not in PREFERENCE_FIELDS:
            issues.append(
                ResumeIssue(
                    path=f"preferences.evidence.{key}",
                    message="无法识别的求职意向证据键，已忽略。",
                )
            )
    preferences.evidence = valid_preference_evidence
    return profile, preferences, issues


class ResumeService:
    """协调解析、清洗、模型提取、校验和确认，不直接访问 Streamlit 或磁盘会话。"""

    def __init__(
        self,
        *,
        model=None,
        max_file_bytes: int = MAX_RESUME_BYTES,
        max_text_chars: int = MAX_RESUME_CHARS,
    ):
        self.model = model
        self.max_file_bytes = max_file_bytes
        self.max_text_chars = max_text_chars

    def _file_size_label(self) -> str:
        if self.max_file_bytes % (1024 * 1024) == 0:
            return f"{self.max_file_bytes // (1024 * 1024)} MB"
        if self.max_file_bytes % 1024 == 0:
            return f"{self.max_file_bytes // 1024} KB"
        return f"{self.max_file_bytes} 字节"

    def _check_text(self, raw_text: str, cleaned_text: str) -> None:
        if not cleaned_text:
            raise ResumeFileError("未提取到可用的简历文本，未生成画像。")
        if len(cleaned_text) > self.max_text_chars:
            raise ResumeFileError(
                f"提取文本超过 {self.max_text_chars} 字符上限，请精简简历后重试。"
            )

    def load_file(self, filename: str, data: bytes) -> ResumeRecord:
        """校验文件，按后缀选解析器，保留原始文本和清洗后文本。"""
        if not isinstance(filename, str) or not filename.strip():
            raise ResumeFileError("文件名不能为空。")
        if not isinstance(data, (bytes, bytearray)):
            raise ResumeFileError("文件内容必须是二进制数据。")

        safe_name = Path(filename).name
        binary = bytes(data)
        if not binary:
            raise ResumeFileError("文件为空，请重新选择。")
        if len(binary) > self.max_file_bytes:
            raise ResumeFileError(
                f"文件不能超过 {self._file_size_label()}，请压缩后重新上传。"
            )

        # 按后缀选择策略；新增解析器注册到工厂后，这里不需要修改。
        parser = ParserFactory.create(safe_name)
        parse_pages = getattr(parser, "parse_pages", None)
        if callable(parse_pages):
            raw_pages = parse_pages(binary)
            raw_text = "\n".join(raw_pages)
            page_texts = [clean_resume_text(page_text) for page_text in raw_pages]
            page_count = len(raw_pages)
        else:
            raw_text = parser.parse(binary)
            page_texts = []
            page_count = 0
        cleaned_text = clean_resume_text(raw_text)
        self._check_text(raw_text, cleaned_text)
        return ResumeRecord(
            filename=safe_name,
            raw_text=raw_text,
            cleaned_text=cleaned_text,
            page_count=page_count,
            page_texts=page_texts,
        )

    def import_text(self, text: str) -> ResumeRecord:
        """直接导入纯文本，不经过文件解析器。"""
        if not isinstance(text, str):
            raise ResumeFileError("纯文本内容必须是字符串。")
        cleaned_text = clean_resume_text(text)
        self._check_text(text, cleaned_text)
        return ResumeRecord(
            filename="粘贴的纯文本",
            raw_text=text,
            cleaned_text=cleaned_text,
        )

    def extract(self, record: ResumeRecord) -> ResumeRecord:
        """调用配置的聊天模型做 Structured Output，再逐项校验原文证据。"""
        if not isinstance(record, ResumeRecord):
            raise ResumeWorkflowError("简历状态无效，请重新读取文件。")
        if not record.cleaned_text.strip():
            raise ResumeExtractionError("没有可解析的简历文本，请重新读取文件。")

        try:
            model = self.model if self.model is not None else get_chat_model()
            structured_model = model.with_structured_output(ResumeExtraction)
            messages = build_extraction_messages(record.cleaned_text)
            result = structured_model.invoke(messages)
        except Exception as exc:
            raise ResumeExtractionError(
                "简历结构化提取失败：模型调用失败或输出不符合约定格式。"
                "请检查模型是否支持 Structured Output 以及 CHAT 配置。"
            ) from exc

        if not isinstance(result, ResumeExtraction):
            raise ResumeExtractionError(
                "简历结构化提取失败：模型未返回有效的 ResumeExtraction 结构化结果。"
            )

        profile, preferences, issues = validate_extraction(result, record.cleaned_text)
        return record.model_copy(
            deep=True,
            update={
                "draft_profile": profile,
                "draft_preferences": preferences,
                "issues": issues,
                "user_fields": set(),
                "extracted": True,
                "confirmed": None,
                "revision": record.revision + 1,
            },
        )

    @staticmethod
    def _merge_skills(
        old_skills: list[Skill],
        incoming_skills: list[Skill],
    ) -> tuple[list[Skill], bool]:
        """只按内容匹配旧技能；不接受界面传入的证据，修改过的技能证据为空。"""
        used_indexes = set()
        result = []
        changed = False
        for incoming in incoming_skills:
            name = incoming.name.strip()
            if not name:
                continue
            evidence = ""
            matched = False
            for index, old in enumerate(old_skills):
                if index not in used_indexes and old.name == name:
                    evidence = old.evidence
                    used_indexes.add(index)
                    matched = True
                    break
            # 旧技能可能本来就是用户新增、没有证据；匹配到旧项就不算新改动。
            if not matched:
                changed = True
            result.append(Skill(name=name, evidence=evidence))
        if result != old_skills:
            changed = True
        return result, changed

    @staticmethod
    def _merge_projects(
        old_projects: list[ProjectExperience],
        incoming_projects: list[ProjectExperience],
    ) -> tuple[list[ProjectExperience], bool]:
        """内容完全未变时保留旧证据，否则视为用户提供并清空该项目证据。"""
        used_indexes = set()
        result = []
        changed = False
        for incoming in incoming_projects:
            name = incoming.name.strip()
            description = incoming.description.strip()
            tech_stack = [item.strip() for item in incoming.tech_stack if item.strip()]
            if not name:
                if description or tech_stack:
                    raise ResumeWorkflowError(
                        "项目名称不能为空，请补全名称或删除该项目行。"
                    )
                continue

            evidence = ""
            matched = False
            for index, old in enumerate(old_projects):
                unchanged = (
                    old.name == name
                    and old.description == description
                    and old.tech_stack == tech_stack
                )
                if index not in used_indexes and unchanged:
                    evidence = old.evidence
                    used_indexes.add(index)
                    matched = True
                    break
            if not matched:
                changed = True
            result.append(
                ProjectExperience(
                    name=name,
                    description=description,
                    tech_stack=tech_stack,
                    evidence=evidence,
                )
            )
        if result != old_projects:
            changed = True
        return result, changed

    def update_draft(
        self,
        record: ResumeRecord,
        profile: ResumeProfile,
        preferences: JobPreferences,
    ) -> ResumeRecord:
        """保存用户修正；变更字段标记为用户提供，证据只从旧草稿保留，不接受伪造。"""
        if not isinstance(record, ResumeRecord):
            raise ResumeWorkflowError("简历状态无效，请重新读取文件。")
        if not isinstance(profile, ResumeProfile) or not isinstance(
            preferences, JobPreferences
        ):
            raise ResumeWorkflowError("画像草稿格式无效，无法保存。")

        old_profile = record.draft_profile
        old_preferences = record.draft_preferences
        new_profile = old_profile.model_copy(deep=True)
        new_preferences = old_preferences.model_copy(deep=True)
        user_fields = set(record.user_fields)
        changed = False
        changed_scalar_fields = set()

        for field in SCALAR_FIELDS:
            old_fact = getattr(old_profile, field)
            value = getattr(profile, field).value.strip()
            if value == old_fact.value:
                setattr(new_profile, field, old_fact.model_copy(deep=True))
                continue
            setattr(new_profile, field, EvidenceFact(value=value))
            user_fields.add(f"profile.{field}")
            changed_scalar_fields.add(field)
            changed = True

        # 冲突只能由解析阶段产生；用户填写对应字段后，移除该字段的旧冲突标记。
        new_profile.conflicts = [
            conflict.model_copy(deep=True)
            for conflict in old_profile.conflicts
            if conflict.field not in changed_scalar_fields
        ]

        new_skills, skills_changed = self._merge_skills(old_profile.skills, profile.skills)
        new_profile.skills = new_skills
        if skills_changed:
            user_fields.add("profile.skills")
            changed = True

        new_projects, projects_changed = self._merge_projects(
            old_profile.projects, profile.projects
        )
        new_profile.projects = new_projects
        if projects_changed:
            user_fields.add("profile.projects")
            changed = True

        new_evidence = {}
        for field in PREFERENCE_FIELDS:
            old_value = getattr(old_preferences, field)
            incoming_value = getattr(preferences, field)
            if field in ("target_roles", "target_cities"):
                value = [item.strip() for item in incoming_value if item.strip()]
            else:
                value = incoming_value.strip()

            if value == old_value:
                setattr(new_preferences, field, old_value)
                if field in old_preferences.evidence:
                    new_evidence[field] = old_preferences.evidence[field]
                continue
            setattr(new_preferences, field, value)
            user_fields.add(f"preferences.{field}")
            changed = True
        new_preferences.evidence = new_evidence

        if not changed:
            return record.model_copy(deep=True)
        return record.model_copy(
            deep=True,
            update={
                "draft_profile": new_profile,
                "draft_preferences": new_preferences,
                "user_fields": user_fields,
                "confirmed": None,
                "revision": record.revision + 1,
            },
        )

    def confirm(self, record: ResumeRecord, *, acknowledged: bool = False) -> ResumeRecord:
        """用户明确确认后保存独立快照；待确认草稿仍可继续编辑。"""
        if not isinstance(record, ResumeRecord):
            raise ResumeWorkflowError("简历状态无效，请重新读取文件。")
        if not record.extracted:
            raise ResumeWorkflowError("请先完成简历结构化提取，再确认求职画像。")
        if acknowledged is not True:
            raise ResumeWorkflowError("请先核对画像和校验提示，并勾选确认。")

        snapshot = ConfirmedResume(
            profile=record.draft_profile.model_copy(deep=True),
            preferences=record.draft_preferences.model_copy(deep=True),
            user_fields=set(record.user_fields),
            confirmed_at=datetime.now(timezone.utc),
        )
        return record.model_copy(deep=True, update={"confirmed": snapshot})

    def reopen(self, record: ResumeRecord) -> ResumeRecord:
        """取消当前确认，回到可编辑的待确认状态。"""
        if not isinstance(record, ResumeRecord):
            raise ResumeWorkflowError("简历状态无效，请重新读取文件。")
        return record.model_copy(
            deep=True,
            update={"confirmed": None, "revision": record.revision + 1},
        )

"""MaterialService：生成、修改、确认求职材料。

业务规则集中在此：授权在模型工厂之前检查、模型只调用一次、事实校验由
facts.py 重建、修改使旧确认失效、确认需显式 acknowledged。
"""
from __future__ import annotations

from datetime import datetime, timezone

from pydantic import ValidationError

from career.jobs.models import Job
from career.materials import facts as fact_rules
from career.materials.models import (
    ConfirmedMaterial,
    MaterialConfirmationRequired,
    MaterialConsentRequired,
    MaterialDraft,
    MaterialFact,
    MaterialGenerationError,
    MaterialGenerationOutput,
    MaterialInputError,
    MaterialRecord,
    MaterialType,
    MaterialUnresolvedClaims,
    MaterialValidationError,
)
from career.materials.prompts import (
    MAX_MATERIAL_CONTENT_CHARS,
    MAX_MATERIAL_INPUT_CHARS,
    build_material_messages,
)
from career.schemas import ConfirmedResume
from model.factory import get_chat_model


def _ensure_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _unresolved_claims(record: MaterialRecord) -> list[dict]:
    """确认前的防线：草稿仍声称的无依据断言。

    这里只基于当前内存中的 MaterialRecord 做防御性复查，不是可信边界：
    调用方仍可构造或篡改记录。持久化、服务端可信记录与访问控制由 A2/A3 阶段解决。
    """
    if record.draft is None:
        return []
    content = record.draft.content
    unresolved: list[dict] = []
    seen: set[str] = set()

    # 1. 草稿上仍存在的无依据断言。
    for claim in record.draft.unsupported_claims:
        if claim.statement and claim.statement in content and claim.statement not in seen:
            seen.add(claim.statement)
            unresolved.append(claim.model_dump())

    # 2. 服务在生成/修改时根据完整简历核验出的无依据断言：即使调用方清空
    #    draft.unsupported_claims，只要对应断言仍在正文中，就重新暴露为未解决。
    for statement in record.unsupported_statements:
        if statement and statement in content and statement not in seen:
            seen.add(statement)
            unresolved.append(
                MaterialFact(statement=statement, resume_field="", evidence="").model_dump()
            )

    # 3. facts 中无原文证据且未标记用户补充的断言不可确认。
    for fact in record.draft.facts:
        if fact.is_placeholder or fact.statement in seen:
            continue
        if fact.statement not in content:
            continue
        if fact.evidence or fact.user_supplied:
            continue
        if fact_rules.CLAIM_SIGNAL_PATTERN.search(fact.statement):
            seen.add(fact.statement)
            unresolved.append(fact.model_dump())

    return unresolved


class MaterialService:
    """求职材料业务服务；不直接依赖 Streamlit、数据库或网络。"""

    def __init__(self, *, model=None):
        self.model = model

    @staticmethod
    def _validate_resume(resume: ConfirmedResume) -> None:
        if not isinstance(resume, ConfirmedResume):
            raise MaterialInputError("只能使用已确认的简历（ConfirmedResume）。")
        if not _ensure_aware(resume.confirmed_at):
            raise MaterialInputError("已确认简历缺少带时区的确认时间。")

    @staticmethod
    def _validate_job(job: Job) -> None:
        if not isinstance(job, Job):
            raise MaterialInputError("岗位必须是统一的 Job。")
        if not job.title.strip() or not job.company.strip():
            raise MaterialInputError("岗位缺少名称或公司，无法生成材料。")

    @staticmethod
    def _validate_type(material_type: MaterialType) -> None:
        if not isinstance(material_type, MaterialType):
            raise MaterialInputError("未知的材料类型。")

    def _validate_inputs(
        self,
        resume: ConfirmedResume,
        job: Job,
        material_type: MaterialType,
    ) -> None:
        self._validate_resume(resume)
        self._validate_job(job)
        self._validate_type(material_type)
        input_chars = len(resume.model_dump_json()) + len(job.model_dump_json())
        if input_chars > MAX_MATERIAL_INPUT_CHARS:
            raise MaterialInputError(
                f"简历与岗位内容合计超过 {MAX_MATERIAL_INPUT_CHARS} 字符上限，请精简后重试。"
            )

    @staticmethod
    def _validate_output(content: str) -> None:
        if not isinstance(content, str) or not content.strip():
            raise MaterialGenerationError("模型未返回有效的材料正文，未生成草稿。")
        if len(content) > MAX_MATERIAL_CONTENT_CHARS:
            raise MaterialGenerationError(
                f"材料正文超过 {MAX_MATERIAL_CONTENT_CHARS} 字符上限，未生成草稿。"
            )

    @staticmethod
    def _raw_blocks(output: MaterialGenerationOutput) -> list[dict]:
        blocks: list[dict] = []
        for block in output.blocks:
            if block.text is not None and block.text.strip():
                blocks.append({"text": block.text})
            elif block.fact is not None:
                blocks.append(
                    {
                        "fact": {
                            "statement": block.fact.statement,
                            "resume_field": block.fact.resume_field,
                            "evidence": block.fact.evidence,
                            "is_placeholder": block.fact.is_placeholder,
                        }
                    }
                )
        return blocks

    def generate(
        self,
        resume: ConfirmedResume,
        job: Job,
        material_type: MaterialType,
        *,
        consented: bool = False,
    ) -> MaterialRecord:
        """生成一次草稿。模型只调用一次；未授权时不创建模型客户端。"""
        self._validate_inputs(resume, job, material_type)
        if consented is not True:
            raise MaterialConsentRequired("请先确认允许将简历内容发送至外部模型。")

        # 本次生成只使用一份简历深拷贝，提示词与事实验证读取同一版本。
        resume_snapshot = resume.model_copy(deep=True)
        job_snapshot = job.model_copy(deep=True)
        messages = build_material_messages(resume_snapshot, job_snapshot, material_type)

        try:
            model = self.model if self.model is not None else get_chat_model()
            structured_model = model.with_structured_output(MaterialGenerationOutput)
            result = structured_model.invoke(messages)
        except Exception as exc:
            raise MaterialGenerationError(
                "材料生成失败：模型调用失败或输出不符合约定格式，请检查模型配置后重试。"
            ) from exc

        if isinstance(result, MaterialGenerationOutput):
            output = result
        elif isinstance(result, dict):
            try:
                output = MaterialGenerationOutput.model_validate(result)
            except ValidationError as exc:
                raise MaterialGenerationError(
                    "材料生成失败：模型未返回有效的结构化结果。"
                ) from exc
        else:
            raise MaterialGenerationError("材料生成失败：模型未返回有效的结构化结果。")

        raw_blocks = self._raw_blocks(output)
        content = fact_rules.render_generation_content(raw_blocks)
        self._validate_output(content)

        facts, unsupported = fact_rules.validate_generated_facts(
            raw_blocks,
            resume_snapshot,
            material_type,
            content,
        )
        draft = MaterialDraft(
            material_type=material_type,
            content=content,
            facts=facts,
            unsupported_claims=unsupported,
            resume_confirmed_at=resume_snapshot.confirmed_at,
            revision=0,
        )
        return MaterialRecord(
            material_type=material_type,
            job_identity=job_snapshot.identity,
            draft=draft,
            confirmed=None,
            revision=0,
            unsupported_statements=[claim.statement for claim in unsupported],
        )

    def update_draft(
        self,
        record: MaterialRecord,
        content: str,
        *,
        resume: ConfirmedResume,
    ) -> MaterialRecord:
        """保存用户修改并重新核验受影响断言；不调用模型或模型工厂。"""
        if not isinstance(record, MaterialRecord):
            raise MaterialInputError("材料记录无效，无法保存修改。")
        if record.draft is None:
            raise MaterialInputError("请先生成材料草稿，再修改内容。")
        if not isinstance(content, str):
            raise MaterialValidationError("材料内容必须是文本。")
        if not content.strip():
            raise MaterialValidationError("材料内容不能为空。")
        if len(content) > MAX_MATERIAL_CONTENT_CHARS:
            raise MaterialValidationError(
                f"材料内容超过 {MAX_MATERIAL_CONTENT_CHARS} 字符上限。"
            )
        self._validate_resume(resume)
        if resume.confirmed_at != record.draft.resume_confirmed_at:
            raise MaterialInputError("传入的已确认简历版本与草稿生成时不一致，请重新生成材料。")

        new_content = content.strip()
        old_draft = record.draft
        if new_content == old_draft.content:
            return record.model_copy(deep=True)

        new_facts, new_unsupported, rendered = fact_rules.revalidate_after_edit(
            old_draft.content,
            new_content,
            old_draft.facts,
            old_draft.unsupported_claims,
            resume,
            record.material_type,
        )
        updated_draft = old_draft.model_copy(
            deep=True,
            update={
                "content": rendered,
                "facts": new_facts,
                "unsupported_claims": new_unsupported,
                "revision": old_draft.revision + 1,
            },
        )
        return record.model_copy(
            deep=True,
            update={
                "draft": updated_draft,
                "confirmed": None,
                "revision": record.revision + 1,
                "unsupported_statements": [claim.statement for claim in new_unsupported],
            },
        )

    def confirm(
        self,
        record: MaterialRecord,
        *,
        acknowledged: bool = False,
    ) -> MaterialRecord:
        """明确确认且无未处理无依据断言时生成独立快照。"""
        if not isinstance(record, MaterialRecord):
            raise MaterialInputError("材料记录无效，无法确认。")
        if record.draft is None:
            raise MaterialInputError("请先生成材料草稿，再确认。")
        if not isinstance(record.draft, MaterialDraft):
            raise MaterialInputError("材料草稿格式无效，无法确认。")
        if record.draft.material_type != record.material_type:
            raise MaterialInputError("材料草稿类型与记录不一致，无法确认。")
        # 确认前按当前内容重新检查：调用方可能篡改草稿并清空 unsupported_claims，
        # 这里根据仍存在的原始无依据断言记录与当前正文重新暴露未解决断言。
        unresolved = _unresolved_claims(record)
        if unresolved:
            raise MaterialUnresolvedClaims(
                f"草稿仍有 {len(unresolved)} 条无依据的断言，请修改或删除后再确认。"
            )
        if acknowledged is not True:
            raise MaterialConfirmationRequired("请先核对材料内容与事实依据，并确认后再生成快照。")

        # 同一份草稿重复确认保持幂等：已存在快照时只做深拷贝返回。
        if record.confirmed is not None:
            existing = record.confirmed
            if (
                existing.material_type == record.draft.material_type
                and existing.content == record.draft.content
                and existing.facts == record.draft.facts
                and existing.resume_confirmed_at == record.draft.resume_confirmed_at
                and existing.job_identity == record.job_identity
            ):
                return record.model_copy(deep=True)

        snapshot = ConfirmedMaterial(
            material_type=record.draft.material_type,
            content=record.draft.content,
            facts=[fact.model_copy(deep=True) for fact in record.draft.facts],
            confirmed_at=datetime.now(timezone.utc),
            resume_confirmed_at=record.draft.resume_confirmed_at,
            job_identity=record.job_identity,
        )
        return record.model_copy(deep=True, update={"confirmed": snapshot})


__all__ = [
    "MaterialService",
]

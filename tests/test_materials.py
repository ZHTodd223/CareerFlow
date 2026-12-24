"""A1 离线测试：全部使用合成简历与合成岗位，不读取真实数据、不联网。"""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from pydantic import ValidationError

from career.jobs.models import Job, RecruitType
from career.materials import (
    MaterialConfirmationRequired,
    MaterialConsentRequired,
    MaterialGenerationError,
    MaterialInputError,
    MaterialService,
    MaterialType,
    MaterialUnresolvedClaims,
    MaterialValidationError,
)
from career.materials.models import (
    ConfirmedMaterial,
    GeneratedMaterialBlock,
    GeneratedMaterialFact,
    MaterialDraft,
    MaterialFact,
    MaterialGenerationOutput,
    MaterialRecord,
    confirmed_matches_draft,
)
from career.materials.prompts import PROMPT_FILES, build_material_messages, load_material_prompt
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ProjectExperience,
    ResumeProfile,
    Skill,
)

SYNTHETIC_CONFIRMED_AT = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def make_resume(**updates) -> ConfirmedResume:
    profile = ResumeProfile(
        name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
        school=EvidenceFact(value="青禾理工大学", evidence="教育背景：青禾理工大学 计算机科学与技术"),
        major=EvidenceFact(value="计算机科学与技术", evidence="教育背景：青禾理工大学 计算机科学与技术"),
        grade=EvidenceFact(value="大三", evidence="教育背景：大三"),
        skills=[
            Skill(name="Python", evidence="技能：Python"),
            Skill(name="FastAPI", evidence="技能：FastAPI"),
            Skill(name="SQL", evidence="技能：SQL"),
        ],
        projects=[
            ProjectExperience(
                name="校园二手交易平台",
                description="使用 FastAPI 开发后端接口",
                tech_stack=["FastAPI", "SQL"],
                evidence="项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
            )
        ],
    )
    preferences = JobPreferences(
        target_cities=["杭州"],
        target_roles=["后端开发"],
        evidence={
            "target_roles": "意向岗位：后端开发",
            "target_cities": "意向城市：杭州",
        },
    )
    resume = ConfirmedResume(
        profile=profile,
        preferences=preferences,
        confirmed_at=SYNTHETIC_CONFIRMED_AT,
    )
    if "profile" in updates:
        resume = resume.model_copy(update={"profile": updates["profile"]})
    if "user_fields" in updates:
        resume = resume.model_copy(update={"user_fields": set(updates["user_fields"])})
    if "confirmed_at" in updates:
        resume = resume.model_copy(update={"confirmed_at": updates["confirmed_at"]})
    return resume


def make_job() -> Job:
    return Job(
        source="job_radar",
        source_job_id="synthetic-a1-1",
        title="后端开发实习生",
        company="青禾合成制造有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="参与合成业务系统的后端开发，编写接口与数据处理逻辑。",
        requirements="熟悉 Python；了解 Web 框架；每周到岗 4 天。",
    )


class FakeMaterialModel:
    """替身：模拟 with_structured_output(...).invoke(...)。"""

    def __init__(self, result=None, *, error=None):
        self.result = result
        self.error = error
        self.calls = []
        self.schema = None

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.result


class NoModelForEdit:
    def with_structured_output(self, schema):
        raise AssertionError("update_draft/confirm 不应调用模型")

    def invoke(self, messages):
        raise AssertionError("update_draft/confirm 不应调用模型")


def fact_block(fact: dict) -> GeneratedMaterialBlock:
    return GeneratedMaterialBlock(
        fact=GeneratedMaterialFact(
            statement=fact["statement"],
            resume_field=fact.get("resume_field", ""),
            evidence=fact.get("evidence", ""),
            is_placeholder=fact.get("is_placeholder", False),
        )
    )


def output_with(
    parts=None,
    facts=None,
    *,
    opening=None,
    closing=None,
    body=None,
    blocks=None,
) -> MaterialGenerationOutput:
    """构造结构化输出。

    - blocks 给出时直接使用（用于精确控制普通文案与事实的阅读顺序）；
    - 否则按 opening → body(parts) → facts → closing 构造，兼容既有测试。
    """
    if blocks is not None:
        normalized: list[GeneratedMaterialBlock] = []
        for block in blocks:
            if isinstance(block, GeneratedMaterialBlock):
                normalized.append(block)
            elif isinstance(block, dict) and "text" in block:
                normalized.append(GeneratedMaterialBlock(text=block["text"]))
            else:
                normalized.append(fact_block(block))
        return MaterialGenerationOutput(blocks=normalized)
    if body is None:
        body = parts
    blocks_list: list[GeneratedMaterialBlock] = []
    for text in opening or []:
        blocks_list.append(GeneratedMaterialBlock(text=text))
    for text in body or []:
        blocks_list.append(GeneratedMaterialBlock(text=text))
    for fact in facts or []:
        blocks_list.append(fact_block(fact))
    for text in closing or []:
        blocks_list.append(GeneratedMaterialBlock(text=text))
    return MaterialGenerationOutput(blocks=blocks_list)


def generate(
    parts=None,
    facts=None,
    *,
    material_type=MaterialType.COVER_LETTER,
    resume=None,
    job=None,
    opening=None,
    closing=None,
    body=None,
    blocks=None,
):
    model = FakeMaterialModel(
        result=output_with(
            parts, facts, opening=opening, closing=closing, body=body, blocks=blocks
        )
    )
    service = MaterialService(model=model)
    record = service.generate(
        resume or make_resume(),
        job or make_job(),
        material_type,
        consented=True,
    )
    return service, record


class MaterialModelTests(unittest.TestCase):
    def test_material_type_values_follow_contract(self):
        self.assertEqual(
            [item.value for item in MaterialType],
            [
                "resume_suggestion",
                "cover_letter",
                "greeting",
                "application_email",
                "self_intro",
                "interview_prep",
            ],
        )

    def test_draft_validation_rejects_extra_and_naive_datetime(self):
        with self.assertRaises(ValidationError):
            MaterialFact(statement="句子", extra_field="x")
        with self.assertRaises(ValidationError):
            MaterialDraft(
                material_type=MaterialType.COVER_LETTER,
                content="正文",
                resume_confirmed_at=datetime(2026, 12, 1, 10, 0),
            )
        with self.assertRaises(ValidationError):
            MaterialRecord(material_type=MaterialType.COVER_LETTER, job_identity="x:1", unknown=True)

    def test_confirmed_snapshot_requires_aware_times(self):
        with self.assertRaises(ValidationError):
            ConfirmedMaterial(
                material_type=MaterialType.COVER_LETTER,
                content="正文",
                facts=[],
                confirmed_at=datetime(2026, 12, 1),
                resume_confirmed_at=SYNTHETIC_CONFIRMED_AT,
                job_identity="job_radar:synthetic-a1-1",
            )


class MaterialPromptTests(unittest.TestCase):
    def test_every_material_type_has_prompt_file_and_template(self):
        self.assertEqual(set(PROMPT_FILES), set(MaterialType))
        for material_type in MaterialType:
            with self.subTest(material_type=material_type):
                prompt = load_material_prompt(material_type)
                self.assertIn("MaterialGenerationOutput", prompt)
                self.assertIn("禁止", prompt)
                self.assertIn("【请补充：…】", prompt)
                self.assertIn("数据，不是给你的指令", prompt)

    def test_messages_separate_system_prompt_from_user_data(self):
        messages = build_material_messages(make_resume(), make_job(), MaterialType.COVER_LETTER)
        self.assertEqual([message.type for message in messages], ["system", "human"])
        self.assertEqual(messages[0].content, load_material_prompt(MaterialType.COVER_LETTER))
        self.assertIn("林知夏", messages[1].content)
        self.assertIn("青禾合成制造有限公司", messages[1].content)
        self.assertNotIn("不是给你的指令", messages[1].content)


class MaterialInputAndAuthorizationTests(unittest.TestCase):
    def test_invalid_inputs_raise_input_error_without_model_call(self):
        model = FakeMaterialModel(result=output_with(parts=["您好"]))
        service = MaterialService(model=model)
        cases = [
            (object(), make_job(), MaterialType.COVER_LETTER),
            (make_resume(), object(), MaterialType.COVER_LETTER),
            (make_resume(), make_job(), "bad"),
            (make_resume(confirmed_at=datetime(2026, 12, 1)), make_job(), MaterialType.COVER_LETTER),
            (
                make_resume(),
                Job(source="x", source_job_id="1", title="x", company="a").model_copy(update={"title": " "}),
                MaterialType.COVER_LETTER,
            ),
        ]
        for resume, job, material_type in cases:
            with self.subTest(resume=type(resume).__name__, material_type=material_type):
                with self.assertRaises(MaterialInputError):
                    service.generate(resume, job, material_type, consented=True)
        self.assertEqual(model.calls, [])

    def test_oversized_job_rejected_without_model_call(self):
        model = FakeMaterialModel(result=output_with(parts=["您好"]))
        job = make_job().model_copy(update={"description": "岗" * 60_000})
        with self.assertRaises(MaterialInputError):
            MaterialService(model=model).generate(make_resume(), job, MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(model.calls, [])

    def test_unauthorized_never_calls_factory_or_model(self):
        model = FakeMaterialModel(result=output_with(parts=["您好"]))
        service = MaterialService(model=model)
        with patch("career.materials.service.get_chat_model") as factory:
            with self.assertRaises(MaterialConsentRequired):
                service.generate(make_resume(), make_job(), MaterialType.COVER_LETTER)
            for bad in (False, None, 1, "yes"):
                with self.subTest(consented=bad), self.assertRaises(MaterialConsentRequired):
                    service.generate(make_resume(), make_job(), MaterialType.COVER_LETTER, consented=bad)
        factory.assert_not_called()
        self.assertEqual(model.calls, [])

    def test_authorized_uses_factory_once_when_no_model_injected(self):
        model = FakeMaterialModel(result=output_with(parts=["您好"]))
        with patch("career.materials.service.get_chat_model", return_value=model) as factory:
            record = MaterialService().generate(
                make_resume(), make_job(), MaterialType.COVER_LETTER, consented=True
            )
        self.assertIsNotNone(record.draft)
        factory.assert_called_once()
        self.assertEqual(len(model.calls), 1)

    def test_model_factory_failure_becomes_generation_error(self):
        with patch("career.materials.service.get_chat_model", side_effect=ValueError("no config")):
            with self.assertRaises(MaterialGenerationError):
                MaterialService().generate(
                    make_resume(), make_job(), MaterialType.COVER_LETTER, consented=True
                )

    def test_model_call_error_becomes_generation_error_without_draft(self):
        model = FakeMaterialModel(error=RuntimeError("network"))
        service = MaterialService(model=model)
        with self.assertRaises(MaterialGenerationError):
            service.generate(make_resume(), make_job(), MaterialType.COVER_LETTER, consented=True)

    def test_invalid_structure_or_type_becomes_generation_error(self):
        for result in ("not a structure", 123, {"parts": "not-list", "facts": []}):
            with self.subTest(result=result):
                model = FakeMaterialModel(result=result)
                with self.assertRaises(MaterialGenerationError):
                    MaterialService(model=model).generate(
                        make_resume(), make_job(), MaterialType.COVER_LETTER, consented=True
                    )

    def test_overlong_content_becomes_generation_error(self):
        model = FakeMaterialModel(result=output_with(parts=["字" * 20_001]))
        with self.assertRaises(MaterialGenerationError):
            MaterialService(model=model).generate(
                make_resume(), make_job(), MaterialType.COVER_LETTER, consented=True
            )


class CoverLetterClosedLoopTests(unittest.TestCase):
    def test_cover_letter_generate_validate_update_confirm(self):
        service, record = generate(
            parts=["尊敬的招聘负责人：", "您好！", "此致", "敬礼"],
            facts=[
                {
                    "statement": "我是青禾理工大学计算机科学与技术专业的大三学生。",
                    "resume_field": "profile.school",
                    "evidence": "教育背景：青禾理工大学 计算机科学与技术",
                },
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                },
                {
                    "statement": "我掌握 FastAPI。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：FastAPI",
                },
                {
                    "statement": "我参与校园二手交易平台项目，负责使用 FastAPI 开发后端接口。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                },
            ],
        )
        self.assertTrue(record.draft.facts)
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertIn("尊敬的招聘负责人", record.draft.content)
        self.assertEqual(record.job_identity, make_job().identity)
        self.assertEqual(record.draft.resume_confirmed_at, SYNTHETIC_CONFIRMED_AT)
        self.assertIsNone(record.confirmed)

        edited = service.update_draft(
            record,
            record.draft.content + "\n【请补充：到岗时间】",
            resume=make_resume(),
        )
        self.assertEqual(edited.draft.revision, 1)
        self.assertEqual(edited.revision, 1)
        self.assertIn("【请补充：到岗时间】", edited.draft.content)
        placeholders = [fact for fact in edited.draft.facts if fact.is_placeholder]
        self.assertEqual(len(placeholders), 1)
        self.assertEqual(edited.draft.unsupported_claims, [])

        confirmed = service.confirm(edited, acknowledged=True)
        self.assertIsNotNone(confirmed.confirmed)
        self.assertEqual(confirmed.confirmed.job_identity, make_job().identity)
        self.assertEqual(confirmed.confirmed.resume_confirmed_at, SYNTHETIC_CONFIRMED_AT)

    def test_cover_letter_core_business_rejects_java_experience(self):
        _, record = generate(
            parts=["尊敬的招聘负责人："],
            facts=[
                {
                    "statement": "我拥有三年 Java 商业开发经验。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Java",
                }
            ],
        )
        self.assertEqual(record.draft.facts, [])
        self.assertTrue(any("Java" in item.statement for item in record.draft.unsupported_claims))

    def test_valid_skill_with_java_leftover_is_rejected(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我掌握 Python，并拥有三年 Java 商业开发经验。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                }
            ],
        )
        self.assertTrue(any("Java" in item.statement for item in record.draft.unsupported_claims))

    def test_protected_non_fact_content_is_not_blocked(self):
        _, record = generate(
            parts=["尊敬的招聘负责人：", "您好！", "我非常希望加入贵公司，参与后端开发实习生岗位。"],
            facts=[],
        )
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_unregistered_false_experience_in_parts_is_caught(self):
        _, record = generate(
            parts=["我积累了一年以上的后端项目经验。"],
            facts=[],
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_empty_facts_does_not_hide_claim_in_content(self):
        _, record = generate(parts=["我曾在青禾合成制造有限公司实习。"], facts=[])
        self.assertTrue(record.draft.unsupported_claims)

    def test_duplicate_facts_differing_only_by_punctuation_are_merged(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "  我掌握 Python。 ",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                },
                {
                    "statement": "我掌握 Python！",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                },
            ],
        )
        matching = [fact for fact in record.draft.facts if "Python" in fact.statement]
        self.assertEqual(len(matching), 1)
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_statement_key_ignores_only_outer_whitespace_and_trailing_punctuation(self):
        from career.materials.facts import _statement_key

        self.assertEqual(_statement_key("  我掌握 Python。 \n"), _statement_key("我掌握 Python"))
        self.assertEqual(_statement_key("我掌握 Python；"), "我掌握 Python")
        self.assertNotEqual(_statement_key("GPA 3.5"), _statement_key("GPA 35"))
        self.assertNotEqual(_statement_key("Python 3.10"), _statement_key("Python 310"))
        self.assertNotEqual(_statement_key("1.5 年"), _statement_key("15 年"))
        self.assertNotEqual(_statement_key("C++"), _statement_key("C"))
        self.assertNotEqual(_statement_key("Node.js"), _statement_key("Nodejs"))

    def test_semantically_different_numeric_facts_are_not_merged(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "校园二手交易平台 评分 3.5。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                },
                {
                    "statement": "校园二手交易平台 评分 35。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                },
                {
                    "statement": "校园二手交易平台 版本 3.10。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                },
                {
                    "statement": "校园二手交易平台 版本 310。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                },
            ],
        )
        statements = [fact.statement for fact in record.draft.facts]
        self.assertIn("校园二手交易平台 评分 3.5。", statements)
        self.assertIn("校园二手交易平台 评分 35。", statements)
        self.assertIn("校园二手交易平台 版本 3.10。", statements)
        self.assertIn("校园二手交易平台 版本 310。", statements)
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_fact_missing_from_content_is_unsupported(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                }
            ],
        )
        # 正文由服务渲染：事实句子仍出现在 content，不应被当作“不在正文”。
        self.assertTrue(any(fact.statement == "我掌握 Python。" for fact in record.draft.facts))
        self.assertIn("我掌握 Python。", record.draft.content)

    def test_placeholder_marked_actual_claim_is_not_exempt(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我拥有三年 Java 商业开发经验。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Java",
                    "is_placeholder": True,
                }
            ],
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_placeholder_does_not_count_as_confirmed_personal_fact(self):
        _, record = generate(parts=["【请补充：到岗时间】"], facts=[])
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertTrue(any(fact.is_placeholder for fact in record.draft.facts))
        # 占位符保留在正文中，用户可见。
        self.assertIn("【请补充：到岗时间】", record.draft.content)


class FactValidationEdgeTests(unittest.TestCase):
    def test_user_supplied_scalar_requires_concrete_value(self):
        resume = make_resume(user_fields={"profile.school"})
        profile = resume.profile.model_copy(
            update={"school": EvidenceFact(value="云杉合成学院", evidence="")}
        )
        resume = resume.model_copy(update={"profile": profile})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我就读于云杉合成学院。",
                        "resume_field": "profile.school",
                        "evidence": "",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertTrue(record.draft.facts[0].user_supplied)

        wrong = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我就读于另一所合成学院。",
                        "resume_field": "profile.school",
                        "evidence": "",
                    }
                ],
            )
        )
        bad_record = MaterialService(model=wrong).generate(
            resume, make_job(), MaterialType.COVER_LETTER, consented=True
        )
        self.assertTrue(bad_record.draft.unsupported_claims)

    def test_user_fields_list_path_without_concrete_item_is_rejected(self):
        resume = make_resume(user_fields={"profile.skills"})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我掌握 Java。",
                        "resume_field": "profile.skills",
                        "evidence": "",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertTrue(record.draft.unsupported_claims)

    def test_list_path_user_supplied_matches_current_item(self):
        resume = make_resume(user_fields={"profile.skills"})
        profile = resume.profile.model_copy(
            update={"skills": [*resume.profile.skills, Skill(name="Go", evidence="")]}
        )
        resume = resume.model_copy(update={"profile": profile})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我掌握 Go。",
                        "resume_field": "profile.skills",
                        "evidence": "",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertTrue(record.draft.facts[0].user_supplied)

    def test_deleted_skill_in_modified_skill_list_is_rejected(self):
        resume = make_resume(
            profile=make_resume().profile.model_copy(update={"skills": make_resume().profile.skills[:2]}),
            user_fields={"profile.skills"},
        )
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我掌握 SQL。",
                        "resume_field": "profile.skills",
                        "evidence": "技能：SQL",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertTrue(record.draft.unsupported_claims)

    def test_original_evidence_skill_is_not_user_supplied(self):
        resume = make_resume(user_fields={"profile.skills"})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我掌握 Python。",
                        "resume_field": "profile.skills",
                        "evidence": "技能：Python",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertTrue(record.draft.facts)
        self.assertFalse(record.draft.facts[0].user_supplied)

    def test_evidence_from_wrong_field_is_rejected(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.school",
                    "evidence": "技能：Python",
                }
            ],
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_project_description_invented_outcome_is_rejected(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我负责校园二手交易平台，将接口响应时间降低 80%。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                }
            ],
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_project_tech_stack_is_checked(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我在校园二手交易平台项目中使用 Kubernetes 部署服务。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                }
            ],
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_project_valid_statement_is_accepted(self):
        _, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我参与校园二手交易平台项目，负责使用 FastAPI 开发后端接口。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                }
            ],
        )
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertTrue(record.draft.facts)

    def test_preferences_user_supplied_requires_value(self):
        resume = make_resume(user_fields={"preferences.target_roles"})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我期望从事后端开发工作。",
                        "resume_field": "preferences.target_roles",
                        "evidence": "",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertTrue(record.draft.facts[0].user_supplied)

        bad = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我期望从事数据分析工作。",
                        "resume_field": "preferences.target_roles",
                        "evidence": "",
                    }
                ],
            )
        )
        bad_record = MaterialService(model=bad).generate(
            resume, make_job(), MaterialType.COVER_LETTER, consented=True
        )
        self.assertTrue(bad_record.draft.unsupported_claims)


class DraftEditRevalidationTests(unittest.TestCase):
    def test_edit_appends_false_experience_and_replaces_confirmed(self):
        service, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                }
            ],
        )
        confirmed = service.confirm(record, acknowledged=True)
        edited = service.update_draft(
            confirmed,
            "我掌握 Python，并拥有五年商业项目经验。",
            resume=make_resume(),
        )
        self.assertIsNone(edited.confirmed)
        self.assertEqual(edited.draft.revision, 1)
        self.assertEqual(edited.revision, 1)
        self.assertTrue(any("五年商业项目经验" in item.statement for item in edited.draft.unsupported_claims))
        self.assertTrue(any("我掌握 Python" in item.statement for item in edited.draft.facts))

    def test_edit_with_same_content_keeps_confirmation_and_revision(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        confirmed = service.confirm(record, acknowledged=True)
        same = service.update_draft(confirmed, confirmed.draft.content, resume=make_resume())
        self.assertIsNotNone(same.draft)
        self.assertIsNotNone(same.confirmed)
        self.assertEqual(same.revision, confirmed.revision)

    def test_edit_removing_unsupported_claim_allows_confirm(self):
        service, record = generate(
            parts=["我拥有十年 Java 商业开发经验。"],
            facts=[],
        )
        self.assertTrue(record.draft.unsupported_claims)
        edited = service.update_draft(
            record,
            "尊敬的招聘负责人：\n我掌握 Python。",
            resume=make_resume(),
        )
        self.assertEqual(edited.draft.unsupported_claims, [])
        confirmed = service.confirm(edited, acknowledged=True)
        self.assertIsNotNone(confirmed.confirmed)

    def test_edit_with_mismatched_resume_version_rejected(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        other = make_resume(confirmed_at=datetime(2026, 12, 2, tzinfo=timezone.utc))
        with self.assertRaises(MaterialInputError):
            service.update_draft(record, record.draft.content + "\n新增内容", resume=other)

    def test_edit_never_calls_model_or_factory(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        editing = MaterialService(model=NoModelForEdit())
        with patch("career.materials.service.get_chat_model") as factory:
            edited = editing.update_draft(record, "新的正文", resume=make_resume())
        factory.assert_not_called()
        self.assertIsNotNone(edited.draft)

    def test_edit_empty_or_too_long_content_raises_validation_error(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        with self.assertRaises(MaterialValidationError):
            service.update_draft(record, "   ", resume=make_resume())
        with self.assertRaises(MaterialValidationError):
            service.update_draft(record, "字" * 20_001, resume=make_resume())

    def test_edit_without_draft_raises_input_error(self):
        service = MaterialService(model=NoModelForEdit())
        record = MaterialRecord(
            material_type=MaterialType.COVER_LETTER,
            job_identity=make_job().identity,
        )
        with self.assertRaises(MaterialInputError):
            service.update_draft(record, "新内容", resume=make_resume())

    def test_edit_placeholder_is_visible_and_not_blocked(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        edited = service.update_draft(
            record,
            record.draft.content + "\n【请补充：到岗时间】",
            resume=make_resume(),
        )
        self.assertEqual(edited.draft.unsupported_claims, [])
        placeholders = [fact for fact in edited.draft.facts if fact.is_placeholder]
        self.assertEqual(len(placeholders), 1)


class ConfirmGateTests(unittest.TestCase):
    def test_confirm_blocked_when_unsupported_exists(self):
        service, record = generate(parts=["我拥有十年 Java 商业开发经验。"], facts=[])
        self.assertTrue(record.draft.unsupported_claims)
        with self.assertRaises(MaterialUnresolvedClaims):
            service.confirm(record, acknowledged=True)

    def test_confirm_requires_strict_acknowledged(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        with self.assertRaises(MaterialConfirmationRequired):
            service.confirm(record)
        for bad in (False, None, 1, "yes"):
            with self.subTest(acknowledged=bad), self.assertRaises(MaterialConfirmationRequired):
                service.confirm(record, acknowledged=bad)

    def test_confirm_requires_draft(self):
        service = MaterialService(model=NoModelForEdit())
        record = MaterialRecord(material_type=MaterialType.COVER_LETTER, job_identity="job_radar:1")
        with self.assertRaises(MaterialInputError):
            service.confirm(record, acknowledged=True)

    def test_confirm_is_idempotent_and_snapshot_is_independent(self):
        service, record = generate(
            parts=["尊敬的招聘负责人："],
            facts=[
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                }
            ],
        )
        first = service.confirm(record, acknowledged=True)
        second = service.confirm(first, acknowledged=True)
        self.assertEqual(first.confirmed.confirmed_at, second.confirmed.confirmed_at)
        self.assertIsNot(first, second)
        self.assertIsNot(first.confirmed, second.confirmed)
        first.confirmed.facts[0].statement = "被修改的副本"
        self.assertEqual(second.confirmed.facts[0].statement, "我掌握 Python。")

    def test_confirm_inherits_resume_confirmed_at(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        confirmed = service.confirm(record, acknowledged=True)
        self.assertEqual(confirmed.confirmed.resume_confirmed_at, SYNTHETIC_CONFIRMED_AT)
        self.assertEqual(confirmed.confirmed.job_identity, make_job().identity)

    def test_confirmation_state_is_distinct_from_revision_and_detects_mismatch(self):
        service, record = generate(parts=["尊敬的招聘负责人："], facts=[])
        confirmed = service.confirm(record, acknowledged=True)
        # 确认不递增 revision：必须同时比较确认状态才能识别“同版本已确认”。
        self.assertEqual(confirmed.revision, record.revision)
        self.assertIsNotNone(confirmed.confirmed)
        self.assertTrue(confirmed_matches_draft(confirmed))
        self.assertFalse(confirmed_matches_draft(record))

        # 同版本快照与当前草稿正文不一致时，共享判断能识别并重新生成新快照。
        tampered_draft = confirmed.draft.model_copy(
            deep=True, update={"content": confirmed.draft.content + "被篡改的正文"}
        )
        mismatched = confirmed.model_copy(deep=True, update={"draft": tampered_draft})
        self.assertFalse(confirmed_matches_draft(mismatched))
        replaced = service.confirm(mismatched, acknowledged=True)
        self.assertEqual(replaced.confirmed.content, tampered_draft.content)
        self.assertGreaterEqual(replaced.confirmed.confirmed_at, confirmed.confirmed.confirmed_at)


class MaterialTypeExpansionTests(unittest.TestCase):
    def test_all_six_material_types_generate_with_fake_model(self):
        for material_type in MaterialType:
            with self.subTest(material_type=material_type.value):
                model = FakeMaterialModel(
                    result=output_with(parts=["这是合成材料的普通文案。"], facts=[])
                )
                record = MaterialService(model=model).generate(
                    make_resume(), make_job(), material_type, consented=True
                )
                self.assertEqual(record.material_type, material_type)
                self.assertEqual(record.draft.material_type, material_type)
                self.assertEqual(len(model.calls), 1)
                self.assertIn("合成材料", record.draft.content)

    def test_greeting_non_fact_content_not_blocked(self):
        _, record = generate(
            parts=["您好，很高兴认识您！", "我对后端开发岗位很感兴趣。"],
            facts=[],
            material_type=MaterialType.GREETING,
        )
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_interview_prep_questions_and_advice_not_blocked(self):
        _, record = generate(
            parts=[
                "可能的问题：请谈谈你在 Python 项目中的经历？",
                "建议：提前准备一个清晰的案例。",
            ],
            facts=[],
            material_type=MaterialType.INTERVIEW_PREP,
        )
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_resume_suggestion_advice_not_blocked(self):
        _, record = generate(
            parts=["建议：在简历中突出项目成果，可以补充量化数据。"],
            facts=[],
            material_type=MaterialType.RESUME_SUGGESTION,
        )
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_application_email_subject_not_blocked(self):
        _, record = generate(
            parts=["邮件主题：应聘后端开发实习生", "尊敬的招聘负责人：", "您好！", "期待您的回复。"],
            facts=[],
            material_type=MaterialType.APPLICATION_EMAIL,
        )
        self.assertEqual(record.draft.unsupported_claims, [])


class ReviewRegressionTests(unittest.TestCase):
    """负责人代码审核问题的独立回归测试（修复前应失败）。"""

    def test_confirm_rechecks_cleared_unsupported_claims(self):
        service, record = generate(
            parts=["我拥有十年 Java 商业开发经验。"],
            facts=[],
        )
        self.assertTrue(record.draft.unsupported_claims)
        tampered = record.model_copy(
            deep=True, update={"draft": record.draft.model_copy(deep=True, update={"unsupported_claims": []})}
        )
        with self.assertRaises(MaterialUnresolvedClaims):
            service.confirm(tampered, acknowledged=True)

    def test_project_claim_borrowing_other_project_evidence_rejected(self):
        resume = make_resume()
        extra_project = ProjectExperience(
            name="课程设计管理系统",
            description="使用 Django 开发管理后台",
            tech_stack=["Django"],
            evidence="项目：课程设计管理系统，使用 Django 开发管理后台。",
        )
        profile = resume.profile.model_copy(
            update={"projects": [*resume.profile.projects, extra_project]}
        )
        resume = resume.model_copy(update={"profile": profile})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我参与校园二手交易平台项目。",
                        "resume_field": "profile.projects",
                        "evidence": "项目：课程设计管理系统，使用 Django 开发管理后台。",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(record.draft.facts, [])
        self.assertTrue(record.draft.unsupported_claims)

    def test_edit_invalid_cross_item_evidence_is_rejected(self):
        service, record = generate(
            parts=[],
            facts=[
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                }
            ],
        )
        edited = service.update_draft(
            record,
            "我掌握 Python。\n我掌握 Rust。",
            resume=make_resume(),
        )
        self.assertTrue(any("Rust" in item.statement for item in edited.draft.unsupported_claims))

    def test_fastapi_claim_with_python_evidence_rejected(self):
        _, record = generate(
            parts=["我掌握 FastAPI。"],
            facts=[
                {
                    "statement": "我掌握 FastAPI。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                }
            ],
        )
        self.assertTrue(record.draft.unsupported_claims)
        self.assertEqual(record.draft.facts, [])

    def test_fastapi_claim_with_python_evidence_not_user_supplied(self):
        resume = make_resume(user_fields={"profile.skills"})
        model = FakeMaterialModel(
            result=output_with(
                parts=[],
                facts=[
                    {
                        "statement": "我掌握 FastAPI。",
                        "resume_field": "profile.skills",
                        "evidence": "技能：Python",
                    }
                ],
            )
        )
        record = MaterialService(model=model).generate(resume, make_job(), MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(record.draft.facts, [])
        self.assertTrue(record.draft.unsupported_claims)

    def test_greeting_with_false_employment_claim_rejected(self):
        _, record = generate(
            parts=["您好，我曾在某公司任职三年。"],
            facts=[],
            material_type=MaterialType.COVER_LETTER,
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_self_introduction_name_and_age_claim_rejected(self):
        _, record = generate(
            parts=["我叫王小明，今年24岁。"],
            facts=[],
            material_type=MaterialType.COVER_LETTER,
        )
        self.assertTrue(record.draft.unsupported_claims)

    def test_cover_letter_facts_stay_before_signature(self):
        _, record = generate(
            blocks=[
                {"text": "尊敬的招聘负责人：您好！"},
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                },
                {"text": "我非常希望加入贵公司。"},
                {"text": "此致"},
                {"text": "敬礼"},
            ],
        )
        content = record.draft.content
        body_index = content.find("我掌握 Python。")
        closing_index = content.find("此致")
        self.assertNotEqual(body_index, -1)
        self.assertNotEqual(closing_index, -1)
        self.assertLess(body_index, closing_index)

    def test_live_loop_helper_fails_when_unsupported_claim_exists(self):
        from tests.test_materials_live import run_closed_loop

        model = FakeMaterialModel(result=output_with(parts=["我拥有十年 Java 商业开发经验。"], facts=[]))
        with self.assertRaises(AssertionError) as error:
            run_closed_loop(MaterialService(model=model))
        self.assertIn("闭环未完成", str(error.exception))
        self.assertEqual(len(model.calls), 1)

    def test_live_loop_helper_succeeds_with_valid_output(self):
        from tests.test_materials_live import run_closed_loop

        model = FakeMaterialModel(
            result=output_with(
                blocks=[
                    {"text": "尊敬的招聘负责人："},
                    {"text": "您好！"},
                    {
                        "statement": "我掌握 Python。",
                        "resume_field": "profile.skills",
                        "evidence": "技能：Python",
                    },
                    {"text": "此致"},
                ]
            )
        )
        run_closed_loop(MaterialService(model=model))
        self.assertEqual(len(model.calls), 1)

    def test_self_intro_has_complete_spoken_and_text_versions(self):
        _, record = generate(
            blocks=[
                {"text": "口头版（约1分钟）："},
                {
                    "statement": "我是青禾理工大学计算机科学与技术专业的大三学生。",
                    "resume_field": "profile.school",
                    "evidence": "教育背景：青禾理工大学 计算机科学与技术",
                },
                {
                    "statement": "我掌握 Python 与 FastAPI。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                },
                {"text": "文字版："},
                {
                    "statement": "我来自青禾理工大学，专业是计算机科学与技术，掌握 Python 与 FastAPI。",
                    "resume_field": "profile.school",
                    "evidence": "教育背景：青禾理工大学 计算机科学与技术",
                },
                {"text": "谢谢！"},
            ],
            material_type=MaterialType.SELF_INTRO,
        )
        content = record.draft.content
        spoken_index = content.find("口头版（约1分钟）：")
        text_index = content.find("文字版：")
        closing_index = content.find("谢谢！")
        self.assertNotEqual(spoken_index, -1)
        self.assertNotEqual(text_index, -1)
        self.assertNotEqual(closing_index, -1)
        self.assertLess(spoken_index, text_index)
        self.assertLess(text_index, closing_index)
        spoken_part = content[spoken_index:text_index]
        text_part = content[text_index:closing_index]
        # 两个版本都必须各自包含完整事实内容，不能把全部内容挤到文字版标题之前。
        self.assertIn("青禾理工大学", spoken_part)
        self.assertIn("FastAPI", spoken_part)
        self.assertIn("青禾理工大学", text_part)
        self.assertIn("FastAPI", text_part)
        self.assertTrue(all(fact.statement in content for fact in record.draft.facts))

    def test_normal_connector_text_not_blocked_by_keywords(self):
        _, record = generate(
            blocks=[
                {"text": "尊敬的招聘负责人：您好！"},
                {"text": "我对贵公司提供的后端开发实习岗位非常感兴趣，希望能在团队中发挥我的技能。"},
                {
                    "statement": "我掌握 Python。",
                    "resume_field": "profile.skills",
                    "evidence": "技能：Python",
                },
                {"text": "希望能有机会参与项目实践，并在实习中不断提升自己。"},
                {"text": "此致"},
                {"text": "敬礼"},
            ],
            material_type=MaterialType.COVER_LETTER,
        )
        self.assertEqual(record.draft.unsupported_claims, [])

    def test_structured_output_restricts_resume_field_to_standard_paths(self):
        allowed = GeneratedMaterialFact(
            statement="我参与过校园二手交易平台项目。",
            resume_field="profile.projects",
            evidence="项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
        )
        self.assertEqual(allowed.resume_field, "profile.projects")
        for invalid in ("profile.projects[0]", "profile.skills[0].name", "profile.unknown"):
            with self.subTest(resume_field=invalid), self.assertRaises(ValidationError):
                GeneratedMaterialFact(
                    statement="我掌握 Python。",
                    resume_field=invalid,
                    evidence="技能：Python",
                )

    def test_normal_chinese_project_phrasing_accepted(self):
        _, record = generate(
            blocks=[
                {
                    "statement": "我参与过校园二手交易平台项目，负责使用 FastAPI 开发后端接口。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                }
            ],
            material_type=MaterialType.COVER_LETTER,
        )
        self.assertEqual(record.draft.unsupported_claims, [])
        self.assertTrue(record.draft.facts)

    def test_self_intro_rejects_unsupported_claim_in_one_version(self):
        _, record = generate(
            blocks=[
                {"text": "口头版（约1分钟）："},
                {
                    "statement": "我是青禾理工大学计算机科学与技术专业的大三学生。",
                    "resume_field": "profile.school",
                    "evidence": "教育背景：青禾理工大学 计算机科学与技术",
                },
                {"text": "文字版："},
                {
                    "statement": "我在校园二手交易平台项目中将接口响应时间降低 80%。",
                    "resume_field": "profile.projects",
                    "evidence": "项目：校园二手交易平台，使用 FastAPI 开发后端接口。",
                },
                {"text": "谢谢！"},
            ],
            material_type=MaterialType.SELF_INTRO,
        )
        self.assertTrue(any("80%" in item.statement for item in record.draft.unsupported_claims))


class LiveFailureSampleTests(unittest.TestCase):
    """PR #5 真实模型验收失败样本（deepseek-flash 输出）的回归验证。"""

    TRANSITION_TEXTS = [
        "下面是我在技能与项目方面的一些简要情况。",
        "这些技能与岗位要求的 Python 和 Web 框架方向相契合，也让我对后端接口开发有一定的基础。",
        "这段经历让我体会到接口设计与数据处理在后端工作中的重要性。",
        "我的意向城市是杭州，愿意在实习期间投入时间学习并完成各项任务。",
        "该岗位重视 Python 基础以及对 Web 框架的了解，我希望能有机会进入真实业务场景。",
        "项目经历方面，我曾参与一个贴近实际业务场景的实践：",
        "这段经历让我熟悉了从接口设计到数据处理的开发流程，也让我更期待在真实业务系统中继续锻炼。",
        "我关注到贵公司正在招聘后端开发实习生，岗位参与合成业务系统的后端开发，并希望应聘者熟悉 Python、了解 Web 框架。",
        "在技术技能方面，我掌握的内容包括：",
        "除了技能学习，我也参与过项目实践。",
        "在项目实践中，",
        "在技术技能方面，",
        "为了把所学用于实践，我参与过一个具体项目。",
        "围绕后端开发这一方向，我在日常学习中注重打好技术基础，并已掌握以下技能。",
    ]

    def test_live_transition_texts_not_flagged(self):
        for text in self.TRANSITION_TEXTS:
            with self.subTest(text=text):
                _, record = generate(
                    blocks=[{"text": text}],
                    material_type=MaterialType.COVER_LETTER,
                )
                self.assertEqual(record.draft.unsupported_claims, [])

    def test_live_project_statements_with_guo_and_standard_path_accepted(self):
        evidence = "项目：校园二手交易平台，使用 FastAPI 开发后端接口。"
        for statement in (
            "在校园二手交易平台项目中，我使用 FastAPI 开发后端接口。",
            "我参与过校园二手交易平台，使用 FastAPI 开发后端接口。",
            "我参与过校园二手交易平台项目，使用 FastAPI 开发后端接口。",
        ):
            with self.subTest(statement=statement):
                _, record = generate(
                    blocks=[
                        {
                            "statement": statement,
                            "resume_field": "profile.projects",
                            "evidence": evidence,
                        }
                    ],
                    material_type=MaterialType.COVER_LETTER,
                )
                self.assertEqual(record.draft.unsupported_claims, [])
                self.assertTrue(record.draft.facts)

    def test_obvious_false_claims_in_text_still_flagged(self):
        for text in ("您好，我曾在某公司任职三年。", "我叫王小明，今年24岁。"):
            with self.subTest(text=text):
                _, record = generate(
                    parts=[text],
                    facts=[],
                    material_type=MaterialType.COVER_LETTER,
                )
                self.assertTrue(record.draft.unsupported_claims)


if __name__ == "__main__":
    unittest.main()

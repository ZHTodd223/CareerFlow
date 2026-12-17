"""生成后的事实依据校验与草稿修改后的重新核验。

设计原则：
- 不调用模型，不信任调用方传入的 facts / unsupported_claims，全部由本模块重建；
- 只使用简单、可解释的规则，判定从严：无法确定来源的句子进入无依据断言；
- 程序校验不能识别所有语义偷换（如把“了解 Java”改写成“精通 Java”），
  最终仍需用户核对。
"""
from __future__ import annotations

import re

from career.materials.models import MaterialFact, MaterialType
from career.schemas import ConfirmedResume, EvidenceFact

MAX_MATERIAL_CONTENT_CHARS = 20_000

PLACEHOLDER_PATTERN = re.compile(r"^【请补充：[^】]+】$")
SENTENCE_PATTERN = re.compile(r"[^\n。！？!?；;]+[。！？!?；;]*")
BULLET_PREFIX_PATTERN = re.compile(r"^\s*(?:[-*•]|\d+[.、)]|#+|>+)\s*")

SCALAR_PATHS: dict[str, str] = {
    "profile.name": "name",
    "profile.school": "school",
    "profile.major": "major",
    "profile.grade": "grade",
    "profile.work_experience_years": "work_experience_years",
}
LIST_PATHS: tuple[str, ...] = (
    "profile.skills",
    "profile.projects",
    "preferences.target_roles",
    "preferences.target_cities",
)
PREFERENCE_SCALAR_PATH = "preferences.availability"
VALID_PATHS: frozenset[str] = frozenset({*SCALAR_PATHS, *LIST_PATHS, PREFERENCE_SCALAR_PATH})

NUMERALS = "零一二两三四五六七八九十百千万"
WORK_EXPERIENCE_PATTERN = re.compile(
    rf"(?:\d+|[{NUMERALS}])\s*(?:年|个月)(?:以上|多)?(?:的)?[^，,。！？!?；;]{{0,12}}"
    r"(?:工作|开发|从业|实习|项目|经验|商业|实战|研究)"
    r"|(?:工作|开发|从业|实习|项目|商业|实战)(?:经验|经历)"
)
QUANTIFY_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|倍|万|千|百|人|次|个|项|套|台|行|小时|天|周|月|年)"
    r"|(?:提升|降低|减少|增长|节省|优化|覆盖|服务|处理|累计|达到|贡献)[^，,。！？!?；;]{0,8}\d"
    r"|\b\d+\s*\+"
)
AWARD_SIGNAL_PATTERN = re.compile(r"获奖|奖项|荣誉|证书|认证|专利|论文|资格")
CLAIM_SIGNAL_PATTERN = re.compile(
    r"实习|工作|任职|就职|曾经|曾负责|参与|带队|负责|主导|开发|项目|公司|企业|团队|经验|经历|"
    r"掌握|熟悉|精通|了解|擅长|熟练|具备|技能|能力|"
    r"提升|降低|减少|增长|节省|优化|覆盖|服务|处理|累计|达到|贡献|获奖|奖项|荣誉|证书|认证|专利|论文|"
    r"就读|毕业|学历|本科|硕士|博士|大学|学院|专业|年级"
)
COMPOUND_CLAUSE_SPLITTER = re.compile(r"[，,；;]|(?:并且|而且|同时|以及|并|且)")
PROJECT_CONNECTOR_PATTERN = re.compile(
    r"我曾|我们|我|参与|负责|使用|开发|完成|加入|项目|曾经|通过|进行|作为|以及|并且|该"
)
PUNCTUATION_CHARS = set("，,。．.!？!?;；:：、\"'“”‘’()（）[]【】\n\t ")


def _strip_bullet(line: str) -> str:
    return BULLET_PREFIX_PATTERN.sub("", line.strip()).strip()


def _all_evidence_texts(resume: ConfirmedResume) -> list[str]:
    texts: list[str] = []
    profile = resume.profile
    for field in SCALAR_PATHS.values():
        value = getattr(profile, field).evidence.strip()
        if value:
            texts.append(value)
    for skill in profile.skills:
        if skill.evidence.strip():
            texts.append(skill.evidence.strip())
    for project in profile.projects:
        if project.evidence.strip():
            texts.append(project.evidence.strip())
    for value in resume.preferences.evidence.values():
        if isinstance(value, str) and value.strip():
            texts.append(value.strip())
    return texts


def _all_resume_values(resume: ConfirmedResume) -> list[str]:
    values: list[str] = []
    profile = resume.profile
    for field in SCALAR_PATHS.values():
        value = str(getattr(profile, field).value).strip()
        if value:
            values.append(value)
    for skill in profile.skills:
        if skill.name.strip():
            values.append(skill.name.strip())
    for project in profile.projects:
        if project.name.strip():
            values.append(project.name.strip())
        if project.description.strip():
            values.append(project.description.strip())
        for tech in project.tech_stack:
            if tech.strip():
                values.append(tech.strip())
    for value in resume.preferences.target_roles:
        if value.strip():
            values.append(value.strip())
    for value in resume.preferences.target_cities:
        if value.strip():
            values.append(value.strip())
    if resume.preferences.availability.strip():
        values.append(resume.preferences.availability.strip())
    return values


def _field_evidence_values(resume: ConfirmedResume, resume_field: str) -> list[str]:
    if resume_field in SCALAR_PATHS:
        fact: EvidenceFact = getattr(resume.profile, SCALAR_PATHS[resume_field])
        evidence = fact.evidence.strip()
        return [evidence] if evidence else []
    if resume_field == "profile.skills":
        return [skill.evidence.strip() for skill in resume.profile.skills if skill.evidence.strip()]
    if resume_field == "profile.projects":
        return [project.evidence.strip() for project in resume.profile.projects if project.evidence.strip()]
    if resume_field in ("preferences.target_roles", "preferences.target_cities"):
        evidence = resume.preferences.evidence.get(resume_field.split(".")[1], "").strip()
        return [evidence] if evidence else []
    if resume_field == PREFERENCE_SCALAR_PATH:
        evidence = resume.preferences.evidence.get("availability", "").strip()
        return [evidence] if evidence else []
    return []


def _field_values(resume: ConfirmedResume, resume_field: str) -> list[str]:
    if resume_field in SCALAR_PATHS:
        value = str(getattr(resume.profile, SCALAR_PATHS[resume_field]).value).strip()
        return [value] if value else []
    if resume_field == "profile.skills":
        return [skill.name.strip() for skill in resume.profile.skills if skill.name.strip()]
    if resume_field == "profile.projects":
        return [project.name.strip() for project in resume.profile.projects if project.name.strip()]
    if resume_field == "preferences.target_roles":
        return [value.strip() for value in resume.preferences.target_roles if value.strip()]
    if resume_field == "preferences.target_cities":
        return [value.strip() for value in resume.preferences.target_cities if value.strip()]
    if resume_field == PREFERENCE_SCALAR_PATH:
        value = resume.preferences.availability.strip()
        return [value] if value else []
    return []


def _project_fragments(statement: str) -> list[str]:
    parts = re.split(r"[，,；;。.!！？?]|并且|而且|同时", statement)
    return [part.strip() for part in parts if part.strip()]


def _project_sentence_matches(statement: str, resume: ConfirmedResume, evidence: str) -> bool:
    projects = list(resume.profile.projects)
    if not projects:
        return False
    project_texts: list[str] = []
    for project in projects:
        project_texts.extend(
            item.strip()
            for item in [project.name, project.description, project.evidence, *project.tech_stack]
            if item.strip()
        )
    known_text = " ".join(project_texts) + " " + evidence
    residual = statement
    found_known = False
    for item in sorted(project_texts, key=len, reverse=True):
        if item and item in residual:
            residual = residual.replace(item, " ")
            found_known = True
            break
    if not found_known:
        return False
    if WORK_EXPERIENCE_PATTERN.search(residual) and not WORK_EXPERIENCE_PATTERN.search(known_text):
        return False
    if QUANTIFY_PATTERN.search(residual) and not QUANTIFY_PATTERN.search(known_text):
        return False
    if AWARD_SIGNAL_PATTERN.search(residual) and not AWARD_SIGNAL_PATTERN.search(known_text):
        return False
    residual = PROJECT_CONNECTOR_PATTERN.sub(" ", residual)
    residual = "".join(ch for ch in residual if ch not in PUNCTUATION_CHARS and not ch.isspace())
    residual = re.sub(r"[的了在有与和为是中对于等]", "", residual)
    return residual == ""


def _statement_matches_path(
    statement: str,
    resume_field: str,
    resume: ConfirmedResume,
    evidence: str,
) -> bool:
    """判断 statement 是否只声明了该字段/列表项能够支持的内容。"""
    if resume_field in SCALAR_PATHS or resume_field == PREFERENCE_SCALAR_PATH:
        return any(value in statement for value in _field_values(resume, resume_field))

    if resume_field == "profile.skills":
        skill_names = [skill.name.strip() for skill in resume.profile.skills if skill.name.strip()]
        mentioned_skills = [name for name in skill_names if name in statement]
        if not mentioned_skills:
            return False
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.]+", statement):
            if not any(token in name or name in token for name in mentioned_skills):
                return False
        joined = evidence + " " + " ".join(_all_evidence_texts(resume))
        if WORK_EXPERIENCE_PATTERN.search(statement) and not WORK_EXPERIENCE_PATTERN.search(joined):
            return False
        if QUANTIFY_PATTERN.search(statement) and not QUANTIFY_PATTERN.search(joined):
            return False
        if AWARD_SIGNAL_PATTERN.search(statement) and not AWARD_SIGNAL_PATTERN.search(joined):
            return False
        return True

    if resume_field == "profile.projects":
        if any(char in statement for char in "，,；;"):
            fragments = _project_fragments(statement)
            if len(fragments) > 1:
                return all(_project_sentence_matches(part, resume, evidence) for part in fragments)
        return _project_sentence_matches(statement, resume, evidence)

    if resume_field in ("preferences.target_roles", "preferences.target_cities"):
        return any(value in statement for value in _field_values(resume, resume_field))

    return False


def _is_protected_non_fact_sentence(statement: str, material_type: MaterialType) -> bool:
    stripped = statement.strip()
    if not stripped:
        return True
    if PLACEHOLDER_PATTERN.match(stripped):
        return True
    if material_type is MaterialType.RESUME_SUGGESTION:
        if re.search(r"建议|可以|应当|应该|请|改进|优化|补充|突出|删除|避免|改为|尝试", stripped):
            return True
    if material_type is MaterialType.INTERVIEW_PREP:
        if re.search(r"建议|可以|如何|为什么|谈谈|介绍|准备|面试官|可能|考察|回答|思路|注意|请", stripped):
            return True
    if re.match(r"^(?:尊敬的|您好|你好|亲爱的|此致|敬礼|顺祝|祝好|谢谢|感谢|期待|邮件主题|主题)", stripped):
        return True
    if re.match(r"^(?:口头版|文字版)", stripped):
        return True
    if re.search(r"对.{0,20}岗位(?:很|非常)?感兴趣|希望(?:能)?加入|期待(?:能)?加入|愿意", stripped):
        return True
    return False


def _validate_statement_for_field(
    statement: str,
    resume_field: str,
    resume: ConfirmedResume,
    evidence: str,
) -> tuple[bool, bool]:
    if resume_field not in VALID_PATHS:
        return True, False
    if evidence:
        field_evidences = _field_evidence_values(resume, resume_field)
        if not any(evidence in item for item in field_evidences):
            return True, False
        if not _statement_matches_path(statement, resume_field, resume, evidence):
            return True, False
        return False, False
    if resume_field not in resume.user_fields:
        return True, False
    if not _statement_matches_path(statement, resume_field, resume, ""):
        return True, False
    return False, True


def _contains_claim_signal(statement: str) -> bool:
    return bool(CLAIM_SIGNAL_PATTERN.search(statement))


def _split_sentences(text: str) -> list[str]:
    return [match.group(0).strip() for match in SENTENCE_PATTERN.finditer(text) if match.group(0).strip()]


def _split_clauses(statement: str) -> list[str]:
    parts = [part.strip() for part in COMPOUND_CLAUSE_SPLITTER.split(statement) if part.strip()]
    return parts if parts else [statement.strip()]


def _has_unsupported_claim_patterns(statement: str, resume: ConfirmedResume) -> bool:
    resume_text = " ".join(_all_evidence_texts(resume) + _all_resume_values(resume))
    for pattern in (WORK_EXPERIENCE_PATTERN, QUANTIFY_PATTERN, AWARD_SIGNAL_PATTERN):
        if pattern.search(statement) and not pattern.search(resume_text):
            return True
    return False


def _placeholder_statements(parts: list[str]) -> list[str]:
    found: list[str] = []
    for part in parts:
        for sentence in _split_sentences(part):
            clean = _strip_bullet(sentence)
            if PLACEHOLDER_PATTERN.match(clean) and clean not in found:
                found.append(clean)
    return found


def render_generation_content(parts: list[str], raw_facts: list[dict]) -> str:
    blocks = [part.strip() for part in parts if isinstance(part, str) and part.strip()]
    existing = "\n".join(blocks)
    for fact in raw_facts:
        statement = str(fact.get("statement", "")).strip()
        if not statement:
            continue
        if statement not in existing:
            blocks.append(statement)
            existing = "\n".join(blocks)
    return "\n".join(blocks)


def validate_generated_facts(
    parts: list[str],
    raw_facts: list[dict],
    resume: ConfirmedResume,
    material_type: MaterialType,
    content: str | None = None,
) -> tuple[list[MaterialFact], list[MaterialFact]]:
    """校验模型提供的事实候选，同时检查正文与列表一致性。"""
    if content is None:
        content = render_generation_content(parts, raw_facts)
    facts: list[MaterialFact] = []
    unsupported: list[MaterialFact] = []

    # 普通文案中出现个人事实断言、但没有在 facts 中申报 → 作为无依据断言处理。
    declared_statements = [str(item.get("statement", "")).strip() for item in raw_facts]
    declared_text = "\n".join(declared_statements)
    for part in parts:
        for sentence in _split_sentences(part):
            clean = _strip_bullet(sentence)
            if not clean or PLACEHOLDER_PATTERN.match(clean) or clean in declared_text:
                continue
            if _is_protected_non_fact_sentence(clean, material_type):
                continue
            if _contains_claim_signal(clean):
                unsupported.append(MaterialFact(statement=clean, resume_field="", evidence=""))

    # 正文中的占位符始终登记为占位符（即使模型把它放在 parts 中）。
    for placeholder in _placeholder_statements(parts):
        facts.append(MaterialFact(statement=placeholder, is_placeholder=True))

    seen_signatures: set[tuple[str, str, str, bool]] = set()
    for item in raw_facts:
        statement = str(item.get("statement", "")).strip()
        resume_field = str(item.get("resume_field", "")).strip()
        evidence = str(item.get("evidence", "")).strip()
        is_placeholder = bool(item.get("is_placeholder", False))
        if not statement:
            continue
        signature = (statement, resume_field, evidence, is_placeholder)
        if signature in seen_signatures:
            continue
        seen_signatures.add(signature)

        if statement not in content:
            unsupported.append(MaterialFact(statement=statement, resume_field=resume_field, evidence=evidence))
            continue

        if is_placeholder or PLACEHOLDER_PATTERN.match(statement):
            if PLACEHOLDER_PATTERN.match(statement):
                if not any(fact.is_placeholder and fact.statement == statement for fact in facts):
                    facts.append(
                        MaterialFact(
                            statement=statement,
                            resume_field="",
                            evidence="",
                            user_supplied=False,
                            is_placeholder=True,
                        )
                    )
                continue

        clauses = _split_clauses(statement)
        if len(clauses) <= 1:
            bad, user_supplied = _validate_statement_for_field(statement, resume_field, resume, evidence)
            if bad or _has_unsupported_claim_patterns(statement, resume):
                unsupported.append(MaterialFact(statement=statement, resume_field=resume_field, evidence=evidence))
            else:
                facts.append(
                    MaterialFact(
                        statement=statement,
                        resume_field=resume_field,
                        evidence="" if user_supplied else evidence,
                        user_supplied=user_supplied,
                    )
                )
            continue

        all_clauses_supported = True
        clause_results: list[tuple[str, bool]] = []
        for clause in clauses:
            bad, user_supplied = _validate_statement_for_field(clause, resume_field, resume, evidence)
            if bad or _has_unsupported_claim_patterns(clause, resume):
                all_clauses_supported = False
                break
            clause_results.append((clause, user_supplied))
        if not all_clauses_supported:
            unsupported.append(MaterialFact(statement=statement, resume_field=resume_field, evidence=evidence))
        else:
            for clause, user_supplied in clause_results:
                facts.append(
                    MaterialFact(
                        statement=clause,
                        resume_field=resume_field,
                        evidence="" if user_supplied else evidence,
                        user_supplied=user_supplied,
                    )
                )

    unsupported_statements = {fact.statement for fact in unsupported}
    facts = [fact for fact in facts if fact.statement not in unsupported_statements or fact.is_placeholder]

    deduped_facts: list[MaterialFact] = []
    seen_facts: set[tuple[str, str, str, bool, bool]] = set()
    for fact in facts:
        key = (fact.statement, fact.resume_field, fact.evidence, fact.user_supplied, fact.is_placeholder)
        if key in seen_facts:
            continue
        seen_facts.add(key)
        deduped_facts.append(fact)

    deduped_unsupported: list[MaterialFact] = []
    seen_unsupported: set[str] = set()
    for fact in unsupported:
        if fact.statement in seen_unsupported:
            continue
        seen_unsupported.add(fact.statement)
        deduped_unsupported.append(fact)

    return deduped_facts, deduped_unsupported


def _changed_fragment_is_supported(fragment: str, resume: ConfirmedResume) -> list[MaterialFact]:
    fragment = _strip_bullet(fragment).strip()
    if not fragment:
        return []
    if PLACEHOLDER_PATTERN.match(fragment):
        return [MaterialFact(statement=fragment, is_placeholder=True)]
    if _is_protected_non_fact_sentence(fragment, MaterialType.COVER_LETTER):
        return []
    if _has_unsupported_claim_patterns(fragment, resume):
        return []
    bound: list[MaterialFact] = []
    for path in VALID_PATHS:
        for value in _field_values(resume, path):
            if value not in fragment:
                continue
            evidences = _field_evidence_values(resume, path)
            matching_evidence = next((ev for ev in evidences if value in ev), "")
            if matching_evidence and _statement_matches_path(fragment, path, resume, matching_evidence):
                bound.append(
                    MaterialFact(
                        statement=fragment,
                        resume_field=path,
                        evidence=matching_evidence,
                        user_supplied=False,
                    )
                )
                break
            if path in resume.user_fields and _statement_matches_path(fragment, path, resume, ""):
                bound.append(
                    MaterialFact(
                        statement=fragment,
                        resume_field=path,
                        evidence="",
                        user_supplied=True,
                    )
                )
                break
    return bound


def revalidate_after_edit(
    record_content_old: str,
    record_content_new: str,
    old_facts: list[MaterialFact],
    old_unsupported: list[MaterialFact],
    resume: ConfirmedResume,
    material_type: MaterialType = MaterialType.COVER_LETTER,
) -> tuple[list[MaterialFact], list[MaterialFact], str]:
    """对比新旧正文，保留完整未变化的断言判定，对新增/修改片段重新核验。"""
    new_content = record_content_new.strip()
    old_content = record_content_old.strip()

    new_facts: list[MaterialFact] = []
    new_unsupported: list[MaterialFact] = []
    seen_old_fact_ids: set[int] = set()

    for old_fact in old_facts:
        if old_fact.statement in old_content and old_fact.statement in new_content:
            new_facts.append(old_fact.model_copy(deep=True))
            seen_old_fact_ids.add(id(old_fact))
    for old_claim in old_unsupported:
        if old_claim.statement in old_content and old_claim.statement in new_content:
            new_unsupported.append(old_claim.model_copy(deep=True))

    removed_statements = {fact.statement for fact in old_facts if fact.statement in old_content and fact.statement not in new_content}
    removed_statements.update(
        claim.statement for claim in old_unsupported if claim.statement in old_content and claim.statement not in new_content
    )
    kept_old = {
        fact.statement
        for fact in old_facts
        if fact.statement in old_content and fact.statement in new_content
    }
    kept_old.update(
        claim.statement
        for claim in old_unsupported
        if claim.statement in old_content and claim.statement in new_content
    )

    old_segments = _segments(old_content)
    new_segments = _segments(new_content)
    for segment in new_segments:
        if segment in old_segments:
            continue
        if segment in kept_old or segment in removed_statements:
            continue
        if PLACEHOLDER_PATTERN.match(segment):
            if not any(fact.is_placeholder and fact.statement == segment for fact in new_facts):
                new_facts.append(MaterialFact(statement=segment, is_placeholder=True))
            continue
        if _is_protected_non_fact_sentence(segment, material_type):
            continue
        bound = _changed_fragment_is_supported(segment, resume)
        if bound:
            for fact in bound:
                if fact.statement not in {item.statement for item in new_facts}:
                    new_facts.append(fact)
        else:
            if segment not in {item.statement for item in new_unsupported}:
                new_unsupported.append(MaterialFact(statement=segment, resume_field="", evidence=""))

    # 处理在旧断言上追加/扩写的情况：拆分后的新片段若包含旧完整断言之外的剩余部分，
    # 其剩余片段必须单独核验。
    changed_fragments = find_modified_fragments(old_content, new_content)
    for fragment in changed_fragments:
        if fragment in kept_old or PLACEHOLDER_PATTERN.match(fragment):
            continue
        # 如果新片段本身就是旧完整断言（未改动），跳过。
        if fragment in old_segments:
            continue
        parts = _split_clauses(fragment) if len(_split_clauses(fragment)) > 1 else [fragment]
        for part in parts:
            part = part.strip().strip("，,；;。.!！？? ")
            if not part or part in kept_old:
                continue
            if part in {item.statement for item in new_facts} or part in {item.statement for item in new_unsupported}:
                continue
            if PLACEHOLDER_PATTERN.match(part):
                if not any(fact.is_placeholder and fact.statement == part for fact in new_facts):
                    new_facts.append(MaterialFact(statement=part, is_placeholder=True))
                continue
            if _is_protected_non_fact_sentence(part, material_type):
                continue
            bound = _changed_fragment_is_supported(part, resume)
            if bound:
                for fact in bound:
                    if fact.statement not in {item.statement for item in new_facts}:
                        new_facts.append(fact)
            else:
                if part not in {item.statement for item in new_unsupported}:
                    new_unsupported.append(MaterialFact(statement=part, resume_field="", evidence=""))

    unsupported_statements = {fact.statement for fact in new_unsupported}
    new_facts = [fact for fact in new_facts if fact.statement not in unsupported_statements or fact.is_placeholder]

    def dedupe_facts(items: list[MaterialFact]) -> list[MaterialFact]:
        result: list[MaterialFact] = []
        seen: set[tuple[str, str, str, bool, bool]] = set()
        for fact in items:
            key = (fact.statement, fact.resume_field, fact.evidence, fact.user_supplied, fact.is_placeholder)
            if key in seen:
                continue
            seen.add(key)
            result.append(fact)
        return result

    def dedupe_claims(items: list[MaterialFact]) -> list[MaterialFact]:
        result: list[MaterialFact] = []
        seen: set[str] = set()
        for claim in items:
            if claim.statement in seen:
                continue
            if claim.statement not in new_content:
                continue
            seen.add(claim.statement)
            result.append(claim)
        return result

    return dedupe_facts(new_facts), dedupe_claims(new_unsupported), new_content


def _segments(text: str) -> list[str]:
    return [_strip_bullet(line) for line in text.splitlines() if line.strip()]


def find_modified_fragments(old_content: str, new_content: str) -> list[str]:
    """对比新旧行，找出新增或修改的行中不是完整旧断言的剩余片段。"""
    old_units = _segments(old_content)
    new_units = _segments(new_content)
    fragments: list[str] = []
    for unit in new_units:
        if unit in old_units:
            continue
        remaining = unit
        for old in sorted(old_units, key=len, reverse=True):
            if old and old in remaining:
                index = remaining.find(old)
                before = remaining[:index].strip(" ，,；;\n\t")
                after = remaining[index + len(old):].strip(" ，,；;\n\t")
                if before:
                    fragments.append(before)
                if after:
                    fragments.append(after)
                remaining = ""
                break
        if remaining:
            fragments.append(remaining.strip(" ，,；;\n\t"))
    unique: list[str] = []
    for fragment in fragments:
        if not fragment or fragment in "\n".join(unique):
            continue
        unique.append(fragment)
    return unique


__all__ = [
    "MAX_MATERIAL_CONTENT_CHARS",
    "PLACEHOLDER_PATTERN",
    "find_modified_fragments",
    "render_generation_content",
    "revalidate_after_edit",
    "validate_generated_facts",
]

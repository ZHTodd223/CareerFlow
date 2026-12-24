"""生成后的事实依据校验与草稿修改后的重新核验。

设计原则：
- 不调用模型，不信任调用方传入的 facts / unsupported_claims，全部由本模块重建；
- 只使用简单、可解释的规则：有证据时核对证据、字段/列表项是否对应；
  普通文案只拦截明显的个人事实断言（虚假经历、年限、姓名年龄等）；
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

# 合法索引路径，例如 profile.projects[0]、profile.skills[1]；索引必须落在当前列表范围内。
INDEXED_PATH_PATTERN = re.compile(r"^([A-Za-z0-9_.]+)\[(\d+)\]$")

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
# 明显的个人事实断言信号：普通文案（text 块）中出现这些信号时，必须核验或提示；
# 不含这些信号的过渡语、问候语、求职意向、岗位要求转述直接放行。
PERSONAL_CLAIM_PATTERN = re.compile(
    r"我叫|我的?名字|本人|今年\s*\d+\s*岁|\d+\s*岁|年龄"
    r"|曾在|曾任职|曾任|曾担任|曾负责|曾参与|曾获得|获得过|曾获|荣获"
    r"|工作\s*\d+\s*(?:年|个月)|任职\s*\d+\s*(?:年|个月)|实习\s*\d+"
    r"|工作经历|实习经历|项目经历|项目经验|开发经验|商业经验|工作经验"
    r"|毕业于|就读于|主修"
    r"|掌握|熟悉|精通|擅长|熟练|参与过"
)
# 过渡/转折句开头：用于“下面是我…”“这段经历…”“在…方面…”“除了…”“为了…”等
# 引出下文的文案；若句中含具体数字（年限、年龄等）则不再按过渡语放行。
TRANSITION_PREFIX_PATTERN = re.compile(
    r"^(?:在|关于|围绕|为了|除了|下面|接下来|以下|此外|同时|另外|首先|其次|最后|这段|这些|该|"
    r"我的意向|我关注|我了解|我注意|[^，,。；;]{0,6}方面)"
)

CLAIM_SIGNAL_PATTERN = re.compile(
    r"实习|工作|任职|就职|曾经|曾负责|参与|带队|负责|主导|开发|项目|公司|企业|团队|经验|经历|"
    r"掌握|熟悉|精通|了解|擅长|熟练|具备|技能|能力|"
    r"提升|降低|减少|增长|节省|优化|覆盖|服务|处理|累计|达到|贡献|获奖|奖项|荣誉|证书|认证|专利|论文|"
    r"就读|毕业|学历|本科|硕士|博士|大学|学院|专业|年级|"
    r"我叫|名字|本人|岁|年龄|曾"
)
COMPOUND_CLAUSE_SPLITTER = re.compile(r"[，,；;]|(?:并且|而且|同时|以及|并|且)")
STATEMENT_KEY_TRAILING_PUNCTUATION = re.compile(r"(?:[。．.!！?？;；…]+\s*)+$")


def _statement_key(text: str) -> str:
    """去重比较键：仅忽略首尾空白与句末标点。

    保留数字小数点、版本号、技术名称及内部标点，避免把 GPA 3.5 与 GPA 35、
    Python 3.10 与 Python 310 等语义不同的事实误合并。
    """
    return STATEMENT_KEY_TRAILING_PUNCTUATION.sub("", text.strip()).strip()


def _strip_bullet(line: str) -> str:
    return BULLET_PREFIX_PATTERN.sub("", line.strip()).strip()


def _parse_indexed_path(resume: ConfirmedResume, resume_field: str) -> tuple[str, int] | None:
    """解析列表索引路径；返回 (列表字段路径, 索引)，越界或非法返回 None。"""
    match = INDEXED_PATH_PATTERN.match(resume_field)
    if not match:
        return None
    base = match.group(1)
    if base not in LIST_PATHS:
        return None
    index = int(match.group(2))
    if base == "profile.skills":
        length = len(resume.profile.skills)
    elif base == "profile.projects":
        length = len(resume.profile.projects)
    elif base == "preferences.target_roles":
        length = len(resume.preferences.target_roles)
    elif base == "preferences.target_cities":
        length = len(resume.preferences.target_cities)
    else:
        return None
    if index < 0 or index >= length:
        return None
    return base, index


def _resolve_path(resume: ConfirmedResume, resume_field: str) -> tuple[str, int | None] | None:
    """归一化路径：普通路径返回 (路径, None)，合法索引路径返回 (列表路径, 索引)。"""
    if resume_field in VALID_PATHS:
        return resume_field, None
    parsed = _parse_indexed_path(resume, resume_field)
    if parsed is None:
        return None
    return parsed


def _list_item_evidence_at(resume: ConfirmedResume, list_path: str, index: int) -> list[str]:
    if list_path == "profile.skills":
        items = resume.profile.skills
    elif list_path == "profile.projects":
        items = resume.profile.projects
    else:
        return []
    if index < 0 or index >= len(items):
        return []
    evidence = items[index].evidence.strip()
    return [evidence] if evidence else []


def _list_item_value_at(resume: ConfirmedResume, list_path: str, index: int) -> list[str]:
    if list_path == "profile.skills":
        name = resume.profile.skills[index].name.strip()
        return [name] if name else []
    if list_path == "profile.projects":
        name = resume.profile.projects[index].name.strip()
        return [name] if name else []
    if list_path == "preferences.target_roles":
        value = resume.preferences.target_roles[index].strip()
        return [value] if value else []
    if list_path == "preferences.target_cities":
        value = resume.preferences.target_cities[index].strip()
        return [value] if value else []
    return []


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
    resolved = _resolve_path(resume, resume_field)
    if resolved is None:
        return []
    field, index = resolved
    if index is not None:
        return _list_item_evidence_at(resume, field, index)
    if field in SCALAR_PATHS:
        fact: EvidenceFact = getattr(resume.profile, SCALAR_PATHS[field])
        evidence = fact.evidence.strip()
        return [evidence] if evidence else []
    if field == "profile.skills":
        return [skill.evidence.strip() for skill in resume.profile.skills if skill.evidence.strip()]
    if field == "profile.projects":
        return [project.evidence.strip() for project in resume.profile.projects if project.evidence.strip()]
    if field in ("preferences.target_roles", "preferences.target_cities"):
        evidence = resume.preferences.evidence.get(field.split(".")[1], "").strip()
        return [evidence] if evidence else []
    if field == PREFERENCE_SCALAR_PATH:
        evidence = resume.preferences.evidence.get("availability", "").strip()
        return [evidence] if evidence else []
    return []


def _field_values(resume: ConfirmedResume, resume_field: str) -> list[str]:
    resolved = _resolve_path(resume, resume_field)
    if resolved is None:
        return []
    field, index = resolved
    if index is not None:
        return _list_item_value_at(resume, field, index)
    if field in SCALAR_PATHS:
        value = str(getattr(resume.profile, SCALAR_PATHS[field]).value).strip()
        return [value] if value else []
    if field == "profile.skills":
        return [skill.name.strip() for skill in resume.profile.skills if skill.name.strip()]
    if field == "profile.projects":
        return [project.name.strip() for project in resume.profile.projects if project.name.strip()]
    if field == "preferences.target_roles":
        return [value.strip() for value in resume.preferences.target_roles if value.strip()]
    if field == "preferences.target_cities":
        return [value.strip() for value in resume.preferences.target_cities if value.strip()]
    if field == PREFERENCE_SCALAR_PATH:
        value = resume.preferences.availability.strip()
        return [value] if value else []
    return []


def _list_item_evidence_matches(resume: ConfirmedResume, resume_field: str, statement: str, evidence: str) -> bool:
    """技能/项目证据必须绑定到断言中提到的具体列表项，禁止跨项引用。"""
    resolved = _resolve_path(resume, resume_field)
    if resolved is None:
        return False
    field, index = resolved
    if index is not None:
        return any(evidence in item for item in _field_evidence_values(resume, resume_field))
    if field == "profile.skills":
        mentioned = [
            skill for skill in resume.profile.skills if skill.name.strip() and skill.name.strip() in statement
        ]
        return any(skill.evidence.strip() and evidence in skill.evidence.strip() for skill in mentioned)
    if field == "profile.projects":
        mentioned = [
            project
            for project in resume.profile.projects
            if project.name.strip() and project.name.strip() in statement
        ]
        if mentioned:
            return any(
                project.evidence.strip() and evidence in project.evidence.strip() for project in mentioned
            )
        return any(
            project.evidence.strip() and evidence in project.evidence.strip()
            for project in resume.profile.projects
        )
    return any(evidence in item for item in _field_evidence_values(resume, resume_field))


def _project_sentence_matches(
    statement: str,
    resume: ConfirmedResume,
    evidence: str,
    project=None,
) -> bool:
    """项目断言：必须命中当前项目（或索引指定项目），证据须属于该项目原文。

    允许正常中文表述（如“参与过”“负责过”）；只拦截项目原文中不存在的新增技术、
    量化成果或经历断言。
    """
    projects = [project] if project is not None else list(resume.profile.projects)
    if not projects:
        return False
    mentioned = [item for item in projects if item.name.strip() and item.name.strip() in statement]
    if not mentioned:
        return False
    project_texts: list[str] = []
    for item in mentioned:
        project_texts.extend(
            text.strip()
            for text in [item.name, item.description, item.evidence, *item.tech_stack]
            if text.strip()
        )
    known_text = " ".join(project_texts)
    if evidence and not any(evidence in text for text in project_texts):
        return False
    for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.]+", statement):
        if token not in known_text:
            return False
    if WORK_EXPERIENCE_PATTERN.search(statement) and not WORK_EXPERIENCE_PATTERN.search(known_text):
        return False
    if QUANTIFY_PATTERN.search(statement) and not QUANTIFY_PATTERN.search(known_text):
        return False
    if AWARD_SIGNAL_PATTERN.search(statement) and not AWARD_SIGNAL_PATTERN.search(known_text):
        return False
    return True


def _statement_matches_path(
    statement: str,
    resume_field: str,
    resume: ConfirmedResume,
    evidence: str,
) -> bool:
    resolved = _resolve_path(resume, resume_field)
    if resolved is None:
        return False
    field, index = resolved

    if field in SCALAR_PATHS or field == PREFERENCE_SCALAR_PATH:
        return any(value in statement for value in _field_values(resume, resume_field))

    if field == "profile.skills":
        skill_names = [skill.name.strip() for skill in resume.profile.skills if skill.name.strip()]
        mentioned = [name for name in skill_names if name in statement]
        if index is not None:
            item_values = _field_values(resume, resume_field)
            if not any(value in statement for value in item_values):
                return False
            mentioned = item_values
        if not mentioned:
            return False
        joined = evidence + " " + " ".join(_all_evidence_texts(resume))
        if WORK_EXPERIENCE_PATTERN.search(statement) and not WORK_EXPERIENCE_PATTERN.search(joined):
            return False
        if QUANTIFY_PATTERN.search(statement) and not QUANTIFY_PATTERN.search(joined):
            return False
        if AWARD_SIGNAL_PATTERN.search(statement) and not AWARD_SIGNAL_PATTERN.search(joined):
            return False
        return True

    if field == "profile.projects":
        if index is not None:
            item_values = _field_values(resume, resume_field)
            if not any(value in statement for value in item_values):
                return False
            return _project_sentence_matches(statement, resume, evidence, resume.profile.projects[index])
        return _project_sentence_matches(statement, resume, evidence)

    if field in ("preferences.target_roles", "preferences.target_cities"):
        return any(value in statement for value in _field_values(resume, resume_field))

    return False


def _is_protected_non_fact_sentence(statement: str, material_type: MaterialType) -> bool:
    """普通文案（text 块）是否可不作为个人事实断言处理。

    简化规则：
    1. 以冒号结尾的引出句（如“在技术技能方面，我掌握的内容包括：”）放行；
    2. 以过渡/转折词开头且不含具体数字的文案（如“下面是我在…方面的情况”
       “这段经历让我熟悉了…”“除了技能学习，我也参与过项目实践”）放行；
    3. 其余文案只在含有明显个人事实断言（我叫/年龄/曾在某公司任职/工作 N 年/
       掌握某技能/参与过某项目等，见 PERSONAL_CLAIM_PATTERN）时拦截。

    该豁免只用于 text 块；fact 块仍按证据与路径校验。
    """
    stripped = statement.strip()
    if not stripped:
        return True
    if stripped.endswith(("：", ":")):
        return True
    if TRANSITION_PREFIX_PATTERN.match(stripped) and not re.search(r"\d", stripped):
        return True
    return PERSONAL_CLAIM_PATTERN.search(stripped) is None


def _validate_statement_for_field(
    statement: str,
    resume_field: str,
    resume: ConfirmedResume,
    evidence: str,
) -> tuple[bool, bool]:
    resolved = _resolve_path(resume, resume_field)
    if resolved is None:
        return True, False
    field, _index = resolved
    if evidence:
        if field in ("profile.skills", "profile.projects"):
            if not _list_item_evidence_matches(resume, resume_field, statement, evidence):
                return True, False
        else:
            if not any(evidence in item for item in _field_evidence_values(resume, resume_field)):
                return True, False
        if not _statement_matches_path(statement, resume_field, resume, evidence):
            return True, False
        return False, False
    if field not in resume.user_fields:
        return True, False
    if not _statement_matches_path(statement, resume_field, resume, ""):
        return True, False
    return False, True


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


def _placeholder_statements(sections: list[str]) -> list[str]:
    found: list[str] = []
    for part in sections:
        for sentence in _split_sentences(part):
            clean = _strip_bullet(sentence)
            if PLACEHOLDER_PATTERN.match(clean) and clean not in found:
                found.append(clean)
    return found


def render_generation_content(raw_blocks: list[dict]) -> str:
    """按模型给出的阅读顺序拼接正文：每个块是普通文案或一条事实断言。"""
    lines: list[str] = []
    for block in raw_blocks:
        text = str(block.get("text", "") or "").strip()
        fact = block.get("fact")
        if text:
            lines.append(text)
        elif isinstance(fact, dict):
            statement = str(fact.get("statement", "")).strip()
            if statement:
                lines.append(statement)
    return "\n".join(lines)


def validate_generated_facts(
    raw_blocks: list[dict],
    resume: ConfirmedResume,
    material_type: MaterialType,
    content: str | None = None,
) -> tuple[list[MaterialFact], list[MaterialFact]]:
    """按模型给出的块顺序核对正文文案与每个事实候选。"""
    if content is None:
        content = render_generation_content(raw_blocks)
    facts: list[MaterialFact] = []
    unsupported: list[MaterialFact] = []
    declared_statements = [
        str(block["fact"].get("statement", "")).strip()
        for block in raw_blocks
        if isinstance(block.get("fact"), dict)
    ]
    declared_text = "\n".join(declared_statements)

    # 普通文案中出现未声明到 fact 块的明显个人事实断言 → 无依据；
    # 连接语、岗位兴趣、求职意向、转述岗位要求等过渡文案直接放行。
    for block in raw_blocks:
        text = str(block.get("text", "") or "")
        for part in _split_sentences(text):
            clean = _strip_bullet(part)
            if not clean or PLACEHOLDER_PATTERN.match(clean) or clean in declared_text:
                continue
            if _is_protected_non_fact_sentence(clean, material_type):
                continue
            unsupported.append(MaterialFact(statement=clean, resume_field="", evidence=""))

    for block in raw_blocks:
        text = str(block.get("text", "") or "")
        for placeholder in _placeholder_statements([text]):
            facts.append(MaterialFact(statement=placeholder, is_placeholder=True))

    seen_signatures: set[tuple[str, str, str, bool]] = set()
    for block in raw_blocks:
        item = block.get("fact")
        if not isinstance(item, dict):
            continue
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

        whole_bad, whole_user_supplied = _validate_statement_for_field(
            statement, resume_field, resume, evidence
        )
        if not whole_bad and not _has_unsupported_claim_patterns(statement, resume):
            facts.append(
                MaterialFact(
                    statement=statement,
                    resume_field=resume_field,
                    evidence="" if whole_user_supplied else evidence,
                    user_supplied=whole_user_supplied,
                )
            )
            continue

        clauses = _split_clauses(statement)
        clause_results: list[tuple[str, bool]] = []
        for clause in clauses:
            bad, user_supplied = _validate_statement_for_field(clause, resume_field, resume, evidence)
            if bad or _has_unsupported_claim_patterns(clause, resume):
                clause_results = []
                break
            clause_results.append((clause, user_supplied))
        if not clause_results:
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
        key = (
            _statement_key(fact.statement),
            fact.resume_field,
            _statement_key(fact.evidence),
            fact.user_supplied,
            fact.is_placeholder,
        )
        if key in seen_facts:
            continue
        seen_facts.add(key)
        deduped_facts.append(fact)

    deduped_unsupported: list[MaterialFact] = []
    seen_unsupported: set[str] = set()
    for fact in unsupported:
        key = _statement_key(fact.statement)
        if key in seen_unsupported:
            continue
        seen_unsupported.add(key)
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
            if matching_evidence and _list_item_evidence_matches(resume, path, fragment, matching_evidence):
                if _statement_matches_path(fragment, path, resume, matching_evidence):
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


def _segments(text: str) -> list[str]:
    return [_strip_bullet(line) for line in text.splitlines() if line.strip()]


def find_modified_fragments(old_content: str, new_content: str) -> list[str]:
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


def revalidate_after_edit(
    record_content_old: str,
    record_content_new: str,
    old_facts: list[MaterialFact],
    old_unsupported: list[MaterialFact],
    resume: ConfirmedResume,
    material_type: MaterialType = MaterialType.COVER_LETTER,
) -> tuple[list[MaterialFact], list[MaterialFact], str]:
    new_content = record_content_new.strip()
    old_content = record_content_old.strip()

    new_facts: list[MaterialFact] = []
    new_unsupported: list[MaterialFact] = []

    for old_fact in old_facts:
        if old_fact.statement in old_content and old_fact.statement in new_content:
            new_facts.append(old_fact.model_copy(deep=True))
    for old_claim in old_unsupported:
        if old_claim.statement in old_content and old_claim.statement in new_content:
            new_unsupported.append(old_claim.model_copy(deep=True))

    kept_old = {item.statement for item in new_facts} | {item.statement for item in new_unsupported}

    for segment in _segments(new_content):
        if segment in _segments(old_content):
            continue
        if segment in kept_old:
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

    for fragment in find_modified_fragments(old_content, new_content):
        if fragment in kept_old or PLACEHOLDER_PATTERN.match(fragment):
            continue
        if fragment in _segments(old_content):
            continue
        parts = _split_clauses(fragment) if len(_split_clauses(fragment)) > 1 else [fragment]
        for part in parts:
            part = part.strip().strip("，,；;。.!！？? ")
            if not part or part in kept_old:
                continue
            if part in {item.statement for item in new_facts} or part in {
                item.statement for item in new_unsupported
            }:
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
            key = (
                _statement_key(fact.statement),
                fact.resume_field,
                _statement_key(fact.evidence),
                fact.user_supplied,
                fact.is_placeholder,
            )
            if key in seen:
                continue
            seen.add(key)
            result.append(fact)
        return result

    def dedupe_claims(items: list[MaterialFact]) -> list[MaterialFact]:
        result: list[MaterialFact] = []
        seen: set[str] = set()
        for claim in items:
            if claim.statement not in new_content:
                continue
            key = _statement_key(claim.statement)
            if key in seen:
                continue
            seen.add(key)
            result.append(claim)
        return result

    return dedupe_facts(new_facts), dedupe_claims(new_unsupported), new_content


__all__ = [
    "MAX_MATERIAL_CONTENT_CHARS",
    "PLACEHOLDER_PATTERN",
    "find_modified_fragments",
    "render_generation_content",
    "revalidate_after_edit",
    "validate_generated_facts",
]

"""模型输出的事实依据校验。

能力边界（必须与界面文案一致）：逐字校验只能证明"这段文字在给定字段里出现过"，
**不能**证明结论正确，也**不能**消除曲解、遗漏或把"了解"说成"精通"。
因此这里只做两件事：剔除没有依据的条目，把无法证实的内容标记出来。
不宣称能消除模型幻觉。

剔除是连带删除：某条差距被剔除后，挂在它上面的建议一并删除；只要发生剔除，
模型原始总结就不再采用，由程序按校验通过的数量重建，避免总结继续引用已剔除的
虚构结论。
"""
import re

from career.matching.explanation_input import (
    EVIDENCE_FIELDS,
    RESUME_PROJECTS,
    RESUME_SKILLS,
    project_texts,
)
from career.matching.explanation_models import (
    EvidenceRef,
    EvidenceSource,
    GapKind,
    MatchAnalysis,
    MatchPoint,
    MatchPointKind,
    PreparationAdvice,
    SkillGap,
)
from career.schemas import ConfirmedResume

_ASCII_TOKEN = re.compile(r"[A-Za-z0-9]")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def normalize_name(value: str) -> str:
    """名称比对口径：去掉全部空白并统一大小写。"""
    return "".join(value.split()).casefold()


def _shorten(text: str, limit: int = 40) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def resume_corpus(resume: ConfirmedResume) -> str:
    """简历中与技能/项目相关的全部文本，用于判断"简历是否提到过某项技能"。"""
    parts: list[str] = []
    for skill in resume.profile.skills:
        parts.append(skill.name)
    for project in resume.profile.projects:
        parts.append(project.name)
        parts.append(project.description)
        parts.extend(project.tech_stack)
    parts.append(resume.profile.work_experience_years.value)
    return "\n".join(part for part in parts if part.strip())


def _corpus_mentions(corpus: str, needle: str) -> bool:
    """简历文本是否提到某项技能。

    纯 ASCII 词按词边界匹配，避免 "Java" 命中 "JavaScript"；含中文时按去空白子串
    匹配。这只是尽力而为的核对，不是语义判断，也不能证明候选人掌握该技能。
    """
    text = needle.strip()
    if not text:
        return False
    if _ASCII_TOKEN.search(text) and not _CJK.search(text):
        pattern = r"(?<![A-Za-z0-9+#.])" + re.escape(text) + r"(?![A-Za-z0-9+#])"
        return re.search(pattern, corpus, re.IGNORECASE) is not None
    return normalize_name(text) in normalize_name(corpus)


def _validate_refs(
    refs: list[EvidenceRef], evidence_fields: dict[str, str]
) -> tuple[list[EvidenceRef], list[str]]:
    """逐条核对来源与字段是否同源、证据是否非空且逐字存在。"""
    kept: list[EvidenceRef] = []
    problems: list[str] = []
    for ref in refs:
        field = ref.field.strip()
        # 先判字段是否在允许集合内：只按前缀判断会让 resume.name 这类字段
        # 落到"没有可引用原文"的分支，掩盖了"该字段不允许外发"的真实原因。
        if field not in EVIDENCE_FIELDS:
            problems.append(f"证据字段 {field or '(空)'} 不在允许范围内")
            continue
        if field.startswith("resume."):
            expected = EvidenceSource.RESUME
        elif field.startswith("job."):
            expected = EvidenceSource.JOB
        else:
            problems.append(f"证据字段 {field or '(空)'} 不在允许范围内")
            continue
        if ref.source is not expected:
            problems.append(
                f"证据字段 {field} 与来源 {ref.source.value} 不一致"
            )
            continue
        text = evidence_fields.get(field)
        if text is None:
            problems.append(f"证据字段 {field} 没有可引用的原文")
            continue
        quote = ref.quote.strip()
        if not quote:
            problems.append(f"证据字段 {field} 的证据为空")
            continue
        if quote not in text:
            problems.append(
                f"证据字段 {field} 的证据不是原文逐字片段：{_shorten(quote)}"
            )
            continue
        kept.append(ref)
    return kept, problems


def _validate_points(
    analysis: MatchAnalysis,
    resume: ConfirmedResume,
    evidence_fields: dict[str, str],
    issues: list[str],
) -> list[MatchPoint]:
    skills = {normalize_name(skill.name) for skill in resume.profile.skills if skill.name.strip()}
    projects = {
        normalize_name(project.name)
        for project in resume.profile.projects
        if project.name.strip()
    }
    project_blocks = project_texts(resume)

    kept: list[MatchPoint] = []
    for index, point in enumerate(analysis.match_points, start=1):
        label = f"匹配点 {index}"
        if not point.claim.strip():
            issues.append(f"{label}缺少说明文字，已剔除")
            continue
        subject = normalize_name(point.subject)
        if not subject:
            issues.append(f"{label}未给出技能或项目名称，已剔除")
            continue

        refs, problems = _validate_refs(point.evidence, evidence_fields)
        issues.extend(f"{label}：{problem}" for problem in problems)
        has_resume = any(ref.source is EvidenceSource.RESUME for ref in refs)
        has_job = any(ref.source is EvidenceSource.JOB for ref in refs)
        if not has_resume or not has_job:
            issues.append(f"{label}缺少简历侧或岗位侧依据，已剔除")
            continue

        resume_refs = [ref for ref in refs if ref.source is EvidenceSource.RESUME]
        if point.kind is MatchPointKind.SKILL:
            if subject not in skills:
                issues.append(
                    f"{label}声称的技能「{point.subject}」不在已确认简历技能列表中，已剔除"
                )
                continue
            # 技能匹配点的简历证据必须真的提到这项技能：只引用任意一段简历原文
            # 不能说明与该技能有关，否则真实但无关的证据也能通过。
            if not any(
                ref.field == RESUME_SKILLS and _corpus_mentions(ref.quote, point.subject)
                for ref in resume_refs
            ):
                issues.append(
                    f"{label}的简历证据未提及技能「{point.subject}」，已剔除"
                )
                continue
        else:
            if subject not in projects:
                issues.append(
                    f"{label}声称的项目「{point.subject}」不在已确认简历项目列表中，已剔除"
                )
                continue
            block = project_blocks.get(subject, "")
            # 项目匹配点的简历证据必须落在所声明项目自己的文本块内：
            # 引用别的项目里同样出现过的原文，不足以说明与该项目的关联。
            if not any(
                ref.field == RESUME_PROJECTS and ref.quote.strip() in block
                for ref in resume_refs
            ):
                issues.append(
                    f"{label}的简历证据不属于项目「{point.subject}」，已剔除"
                )
                continue
        kept.append(point.model_copy(update={"evidence": refs}))
    return kept


def _validate_gaps(
    analysis: MatchAnalysis,
    resume: ConfirmedResume,
    evidence_fields: dict[str, str],
    issues: list[str],
) -> list[SkillGap]:
    corpus = resume_corpus(resume)

    kept: list[SkillGap] = []
    for index, gap in enumerate(analysis.gaps, start=1):
        label = f"技能差距 {index}"
        skill = gap.skill.strip()
        if not skill or not gap.note.strip():
            issues.append(f"{label}缺少技能名或说明，已剔除")
            continue
        refs, problems = _validate_refs(gap.evidence, evidence_fields)
        issues.extend(f"{label}：{problem}" for problem in problems)
        has_resume = any(ref.source is EvidenceSource.RESUME for ref in refs)
        has_job = any(ref.source is EvidenceSource.JOB for ref in refs)
        if not has_job:
            issues.append(f"{label}缺少岗位侧依据，已剔除")
            continue
        # 岗位证据必须真的提到这项技能。逐字校验只保证"这段原文存在"，
        # 一条真实但与技能无关的岗位要求同样能通过，那会让差距失去依据。
        if not any(
            ref.source is EvidenceSource.JOB and _corpus_mentions(ref.quote, skill)
            for ref in refs
        ):
            issues.append(
                f"{label}的岗位证据未提及技能「{skill}」，无法确认关联，已剔除"
            )
            continue
        mentioned = _corpus_mentions(corpus, skill)
        if gap.kind is GapKind.NO_EVIDENCE:
            if has_resume:
                issues.append(f"{label}声明简历未体现「{skill}」，却引用了简历证据，已剔除")
                continue
            if mentioned:
                issues.append(f"{label}声明简历未体现「{skill}」，但简历中能检索到该技能，已剔除")
                continue
        else:
            if not has_resume:
                issues.append(f"{label}声明「{skill}」需核实，却缺少简历侧依据，已剔除")
                continue
            if not mentioned:
                issues.append(f"{label}声明简历提到「{skill}」，但简历中检索不到该技能，已剔除")
                continue
        kept.append(gap.model_copy(update={"evidence": refs}))
    return kept


def _validate_advice(
    analysis: MatchAnalysis, gaps: list[SkillGap], issues: list[str]
) -> list[PreparationAdvice]:
    """建议必须挂在一条校验通过的技能差距上。

    只清空 ``related_gap`` 会留下一条没有依据的建议，因此指向不存在的差距时
    整条建议删除。
    """
    allowed = {normalize_name(gap.skill) for gap in gaps}
    kept: list[PreparationAdvice] = []
    for index, advice in enumerate(analysis.advice, start=1):
        label = f"建议 {index}"
        if not advice.action.strip():
            issues.append(f"{label}缺少内容，已剔除")
            continue
        related = normalize_name(advice.related_gap)
        if not related:
            issues.append(f"{label}未指向任何技能差距，已剔除")
            continue
        if related not in allowed:
            issues.append(f"{label}指向未通过校验的技能差距，已剔除")
            continue
        kept.append(advice)
    return kept


def _rebuilt_summary(
    points: list[MatchPoint],
    gaps: list[SkillGap],
    advice: list[PreparationAdvice],
    issues: list[str],
) -> str:
    """有内容被剔除时改用程序总结：模型原文可能继续引用已剔除的虚构结论。"""
    return (
        f"本次分析通过校验的匹配点 {len(points)} 条、技能差距 {len(gaps)} 条、"
        f"准备建议 {len(advice)} 条；共 {len(issues)} 条校验或核对提示（详见 issues，"
        "包括已剔除内容与总结重建说明）。总结由程序按校验结果生成，未采用模型原始总结。"
    )


def validate_analysis(
    analysis: MatchAnalysis,
    *,
    resume: ConfirmedResume,
    evidence_fields: dict[str, str],
) -> tuple[MatchAnalysis | None, list[str]]:
    """校验一次模型分析。

    返回 ``(校验后的分析, 问题列表)``；全部条目被剔除时返回 ``None``，调用方据此
    判为失败，而不是把空分析当作成功。

    """
    issues: list[str] = []
    points = _validate_points(analysis, resume, evidence_fields, issues)
    gaps = _validate_gaps(analysis, resume, evidence_fields, issues)
    advice = _validate_advice(analysis, gaps, issues)

    # 一条可核对条目都没有时判失败：此时只剩无法校验的自由文本总结，
    # 把它当作"成功分析"等于让无依据内容直接呈现给用户。
    if not points and not gaps and not advice:
        if not issues:
            issues.append("模型未给出任何可核对的分析条目")
        return None, issues

    summary = analysis.summary
    if issues:
        issues.append("模型总结可能引用被剔除的内容，已由程序重建")
        # 先追加总结重建说明再生成摘要，保证摘要与返回的 issues 总条数一致。
        summary = _rebuilt_summary(points, gaps, advice, issues)

    checked = analysis.model_copy(
        update={
            "summary": summary,
            "match_points": points,
            "gaps": gaps,
            "advice": advice,
        }
    )
    return checked, issues

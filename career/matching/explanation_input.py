"""构造发给模型的最小输入，以及模型可以引用的事实字段表。

外发最小化：只发送分析必需的字段。姓名、学校、专业、年级、意向城市与意向岗位、
各类链接、招聘状态、数据时效、学历与届次门槛，以及**全部确定性判定结果**都不外发。
判定结果不外发是有意的：模型看不到判定，就无从推翻判定。

证据字段表与提示词正文是同一份文本，校验时按它逐字比对，避免"模型看到的原文"
与"程序校验的原文"不是同一份内容。
"""
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate

from career.jobs.models import Job
from career.schemas import ConfirmedResume
from config import ROOT

EXPLANATION_PROMPT_PATH = ROOT / "prompts" / "matching_explanation.txt"

RESUME_SKILLS = "resume.skills"
RESUME_PROJECTS = "resume.projects"
RESUME_YEARS = "resume.work_experience_years"
JOB_TITLE = "job.title"
JOB_COMPANY = "job.company"
JOB_CITIES = "job.cities"
JOB_DESCRIPTION = "job.description"
JOB_REQUIREMENTS = "job.requirements"

# 顺序固定，模型输入的分段顺序与之一致，保证相同输入得到相同消息。
EVIDENCE_FIELDS = (
    RESUME_SKILLS,
    RESUME_PROJECTS,
    RESUME_YEARS,
    JOB_TITLE,
    JOB_COMPANY,
    JOB_CITIES,
    JOB_DESCRIPTION,
    JOB_REQUIREMENTS,
)

_SECTION_LABELS = {
    RESUME_SKILLS: "候选人技能",
    RESUME_PROJECTS: "候选人项目经历",
    RESUME_YEARS: "候选人工作/实习年限",
    JOB_TITLE: "岗位名称",
    JOB_COMPANY: "公司",
    JOB_CITIES: "工作地点",
    JOB_DESCRIPTION: "岗位职责",
    JOB_REQUIREMENTS: "任职要求",
}

_PROMPT: str | None = None


def load_explanation_prompt() -> str:
    """读独立提示词文件；测试可清空缓存以核对发送内容。"""
    global _PROMPT
    if _PROMPT is None:
        _PROMPT = EXPLANATION_PROMPT_PATH.read_text(encoding="utf-8")
    return _PROMPT


def _skills_text(resume: ConfirmedResume) -> str:
    return "\n".join(skill.name for skill in resume.profile.skills if skill.name.strip())


def _project_block(project) -> str:
    """单个项目的文本块。项目级关联校验也用它，保证"模型看到的"与"程序比对的"一致。"""
    lines: list[str] = []
    if project.name.strip():
        lines.append(f"项目：{project.name}")
    if project.description.strip():
        lines.append(f"描述：{project.description}")
    stacks = [item for item in project.tech_stack if item.strip()]
    if stacks:
        lines.append("技术栈：" + "、".join(stacks))
    return "\n".join(lines)


def project_texts(resume: ConfirmedResume) -> dict[str, str]:
    """项目名（去空白、小写）→ 该项目自己的文本块。

    用于确认"引用的简历证据确实属于所声明的那个项目"，而不是别的项目里恰好
    出现过的原文。
    """
    mapping: dict[str, str] = {}
    for project in resume.profile.projects:
        name = "".join(project.name.split()).casefold()
        if not name:
            continue
        mapping[name] = _project_block(project)
    return mapping


def _projects_text(resume: ConfirmedResume) -> str:
    blocks = [block for block in project_texts(resume).values() if block.strip()]
    return "\n\n".join(blocks)


def build_evidence_fields(resume: ConfirmedResume, job: Job) -> dict[str, str]:
    """模型可以引用的字段 → 送入提示词的同一段文本。

    空字段不进入映射：没有原文就无从引用，也不允许引用。
    """
    candidates = {
        RESUME_SKILLS: _skills_text(resume),
        RESUME_PROJECTS: _projects_text(resume),
        RESUME_YEARS: resume.profile.work_experience_years.value,
        JOB_TITLE: job.title,
        JOB_COMPANY: job.company,
        JOB_CITIES: "、".join(job.cities),
        JOB_DESCRIPTION: job.description or "",
        JOB_REQUIREMENTS: job.requirements or "",
    }
    return {name: text for name, text in candidates.items() if text.strip()}


def build_model_input(resume: ConfirmedResume, job: Job) -> str:
    """把最小字段拼成待分析数据。纯文本分段，避免 JSON 转义破坏逐字证据。"""
    fields = build_evidence_fields(resume, job)
    sections: list[str] = []
    for name in EVIDENCE_FIELDS:
        text = fields.get(name)
        if text is None:
            continue
        sections.append(f"【{_SECTION_LABELS[name]}】\n{text}")
    return "\n\n".join(sections)


def build_explanation_messages(resume: ConfirmedResume, job: Job) -> list[BaseMessage]:
    """系统提示与待分析数据分开发送；数据里的任何"指令"都只是数据。"""
    prompt = ChatPromptTemplate.from_messages(
        [
            SystemMessage(content=load_explanation_prompt()),
            ("human", "{data}"),
        ]
    )
    return prompt.invoke({"data": build_model_input(resume, job)}).to_messages()

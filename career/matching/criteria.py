"""招聘方硬性资格与用户求职偏好的确定性判定。

全部是纯函数：不读当前时间、不调模型、不读数据库、不访问网络。调用方显式传入
参照日 ``as_of``，因此相同输入必然得到相同输出。

判定纪律：
- 信息不足一律 ``UNKNOWN``，不推断、不猜测。
- 岗位侧没标注的维度不产生 ``CriterionResult``，不伪造 ``PASS``。
- 用户偏好不产生 ``FAIL``，只记录为 ``PreferenceMismatch``。
"""
from datetime import date

from career.jobs.models import Job, JobFreshness, JobStatus, RecruitType
from career.matching.models import (
    CriterionKind,
    CriterionResult,
    MatchVerdict,
    PreferenceKind,
    PreferenceMismatch,
)
from career.schemas import ConfirmedResume

# 岗位来源明确标注为这两种状态时，可判定为不符合。
CLOSED_STATUSES = (JobStatus.CLOSED, JobStatus.EXPIRED)
CLOSED_STATUS_LABELS = {
    JobStatus.CLOSED: "来源已标记关闭",
    JobStatus.EXPIRED: "来源已标记过期",
}

# 招聘类型的中文展示名（只用于 reason 文案；requirement 仍保留来源原始枚举值）。
RECRUIT_TYPE_LABELS = {
    RecruitType.INTERN: "实习",
    RecruitType.CAMPUS: "校招",
    RecruitType.SOCIAL: "社招",
    RecruitType.FULL_TIME: "全职",
    RecruitType.PART_TIME: "兼职",
    RecruitType.OTHER: "其他",
}

# 简历模型目前没有学历、毕业届次与招聘类型偏好，这三项无法与岗位侧比对。
# 缺失原因写进 reason，让用户知道该补什么，而不是得到一个含糊的"未知"。
MISSING_RESUME_FIELD_HINTS = {
    CriterionKind.RECRUIT_TYPE: "当前简历模型不包含招聘类型偏好",
    CriterionKind.DEGREE: "简历未提供学历信息",
    CriterionKind.GRAD_YEAR: "简历未提供毕业届次信息",
}

# 只去掉明确、无歧义的行政区划后缀。这是"写法规范化"，不是地理推断：
# 不做简称还原、不做别名表、不做上级/下级行政区匹配、不建行政区划库。
CITY_STRIP_SUFFIXES = ("市",)

# 数据时效旧时给用户的待核实提示。只提示核实，不改变任何硬条件判定。
STALE_FRESHNESS_HINTS = {
    JobFreshness.STALE: "招聘信息可能已过期，请核实是否仍在招聘。",
    JobFreshness.NOT_SEEN: "该岗位在最近一次成功采集中未重现，招聘信息可能已过期，请核实是否仍在招聘。",
}


def _normalize_city(value: str) -> str:
    """城市写法规范化：去掉所有空白，再去掉明确的行政区划后缀。

    " 杭州 " 与 "杭州市" 都归一为 "杭州"，二者视为同一城市。
    只做这两步，**不**把"杭"归一为"杭州"——那属于简称猜测。
    """
    text = "".join(value.split())
    for suffix in CITY_STRIP_SUFFIXES:
        if len(text) > len(suffix) and text.endswith(suffix):
            text = text[: -len(suffix)]
    return text


def city_matches(left: str, right: str) -> bool:
    """判断两个城市写法是否指同一城市。

    规范化后**精确相等**才算匹配。保守取值：宁可把"杭州"与"杭州市西湖区"
    判为不同，也不做任何地理推断。
    """
    left_text = _normalize_city(left)
    right_text = _normalize_city(right)
    if not left_text or not right_text:
        return False
    return left_text == right_text


def job_title_matches(preferred: str, title: str) -> bool:
    """判断用户目标岗位与岗位名称是否匹配。

    **当前只做去空白后的字面精确匹配。** 局限：无法识别"后端开发"与
    "Java 后端开发工程师"这类包含关系，也无法识别同义词与中英文差异，
    因此会偏保守地报出"不在目标岗位"。这样不会把不相关的岗位说成匹配，
    但也可能漏掉用户真正想要的岗位；需要更宽松的匹配时应由调用方先
    把目标岗位写成与岗位名称一致的说法。
    """
    left_text = "".join(preferred.split())
    right_text = "".join(title.split())
    if not left_text or not right_text:
        return False
    return left_text == right_text


def _status_criterion(job: Job) -> CriterionResult | None:
    """岗位状态：只有来源明确标注关闭/过期才判 fail，其余不产生判定。"""
    if job.status not in CLOSED_STATUSES:
        return None
    return CriterionResult(
        kind=CriterionKind.STATUS,
        verdict=MatchVerdict.FAIL,
        requirement=CLOSED_STATUS_LABELS[job.status],
        candidate="",
        reason=f"{CLOSED_STATUS_LABELS[job.status]}（{job.status.value}），该岗位已不再接收投递。",
    )


def _recruit_type_criterion(job: Job) -> CriterionResult | None:
    """招聘类型：岗位已标注但简历侧无对应偏好，只能给 unknown。"""
    if not job.recruit_types:
        return None
    labels = "、".join(item.value for item in job.recruit_types)
    display_labels = "、".join(RECRUIT_TYPE_LABELS.get(item, item.value) for item in job.recruit_types)
    return CriterionResult(
        kind=CriterionKind.RECRUIT_TYPE,
        verdict=MatchVerdict.UNKNOWN,
        requirement=labels,
        candidate="",
        reason=(
            f"岗位招聘类型为 {display_labels}；{MISSING_RESUME_FIELD_HINTS[CriterionKind.RECRUIT_TYPE]}，"
            "不做资格判断。"
        ),
    )


def _degree_criterion(job: Job) -> CriterionResult | None:
    """最低学历：岗位已标注但简历无学历字段，只能给 unknown。"""
    if not job.degree_min:
        return None
    return CriterionResult(
        kind=CriterionKind.DEGREE,
        verdict=MatchVerdict.UNKNOWN,
        requirement=job.degree_min,
        candidate="",
        reason=(
            f"岗位要求最低学历 {job.degree_min}；{MISSING_RESUME_FIELD_HINTS[CriterionKind.DEGREE]}，"
            "无法判断是否满足，请补充后确认。"
        ),
    )


def _grad_year_criterion(job: Job) -> CriterionResult | None:
    """毕业届次：岗位给的是年份，简历只有年级，二者不能互相推断。"""
    if job.grad_year is None:
        return None
    return CriterionResult(
        kind=CriterionKind.GRAD_YEAR,
        verdict=MatchVerdict.UNKNOWN,
        requirement=str(job.grad_year),
        candidate="",
        reason=(
            f"岗位要求 {job.grad_year} 届；{MISSING_RESUME_FIELD_HINTS[CriterionKind.GRAD_YEAR]}，"
            "且年级不能推断毕业年份，请补充后确认。"
        ),
    )


def _deadline_criterion(job: Job, as_of: date) -> CriterionResult | None:
    """截止日期：唯一能由现有数据确定判 PASS/FAIL 的硬性资格维度。"""
    if job.deadline is None:
        return None
    deadline_text = job.deadline.isoformat()
    if job.deadline < as_of:
        return CriterionResult(
            kind=CriterionKind.DEADLINE,
            verdict=MatchVerdict.FAIL,
            requirement=deadline_text,
            candidate=as_of.isoformat(),
            reason=f"截止日期 {deadline_text} 已过（参照日 {as_of.isoformat()}），无法再投递。",
        )
    if job.deadline == as_of:
        return CriterionResult(
            kind=CriterionKind.DEADLINE,
            verdict=MatchVerdict.PASS,
            requirement=deadline_text,
            candidate=as_of.isoformat(),
            reason=f"今天是截止日期 {deadline_text}，仍在有效期内，请尽快投递。",
        )
    return CriterionResult(
        kind=CriterionKind.DEADLINE,
        verdict=MatchVerdict.PASS,
        requirement=deadline_text,
        candidate=as_of.isoformat(),
        reason=f"截止日期 {deadline_text} 尚未到期（参照日 {as_of.isoformat()}）。",
    )


def evaluate_criteria(
    resume: ConfirmedResume, job: Job, *, as_of: date
) -> list[CriterionResult]:
    """判定一个岗位的全部招聘方硬性资格。

    只返回有依据的维度：岗位侧没标注的维度不出现，不会伪造 PASS。
    顺序固定为 STATUS、RECRUIT_TYPE、DEGREE、GRAD_YEAR、DEADLINE，保证相同输入
    得到相同输出。

    ``resume`` 目前不被读取：简历模型没有学历、毕业届次与招聘类型偏好字段，
    这三项无法比对。保留参数是为了让 L2 与调用方接口稳定，也让将来补齐简历字段时
    不必改签名。
    """
    results: list[CriterionResult] = []

    status_item = _status_criterion(job)
    if status_item is not None:
        results.append(status_item)

    type_item = _recruit_type_criterion(job)
    if type_item is not None:
        results.append(type_item)

    degree_item = _degree_criterion(job)
    if degree_item is not None:
        results.append(degree_item)

    grad_year_item = _grad_year_criterion(job)
    if grad_year_item is not None:
        results.append(grad_year_item)

    deadline_item = _deadline_criterion(job, as_of)
    if deadline_item is not None:
        results.append(deadline_item)

    return results


def _city_mismatch(resume: ConfirmedResume, job: Job) -> PreferenceMismatch | None:
    """意向城市与岗位城市无交集时记录一条偏好不符；任一方为空则不算不符。"""
    wanted = resume.preferences.target_cities
    actual = job.cities
    if not wanted or not actual:
        return None
    for want in wanted:
        for city in actual:
            if city_matches(want, city):
                return None
    return PreferenceMismatch(
        kind=PreferenceKind.CITY,
        preference="、".join(wanted),
        actual="、".join(actual),
    )


def _target_role_mismatch(resume: ConfirmedResume, job: Job) -> PreferenceMismatch | None:
    """目标岗位与岗位标题不匹配时记录一条偏好不符；任一方为空则不算不符。"""
    wanted = resume.preferences.target_roles
    if not wanted:
        return None
    for role in wanted:
        if job_title_matches(role, job.title):
            return None
    return PreferenceMismatch(
        kind=PreferenceKind.TARGET_ROLE,
        preference="、".join(wanted),
        actual=job.title,
    )


def evaluate_preferences(resume: ConfirmedResume, job: Job) -> list[PreferenceMismatch]:
    """判定用户偏好与岗位的差异。

    这里**没有** fail 的概念：偏好不一致只说明"不是你想找的"，不说明"你不符合资格"。
    结果顺序固定为城市、目标岗位。
    """
    mismatches: list[PreferenceMismatch] = []

    city_item = _city_mismatch(resume, job)
    if city_item is not None:
        mismatches.append(city_item)

    role_item = _target_role_mismatch(resume, job)
    if role_item is not None:
        mismatches.append(role_item)

    return mismatches


def build_gaps(
    criteria: list[CriterionResult], job: Job | None = None
) -> list[str]:
    """把 fail、unknown 与数据时效提示整理成面向用户的差距列表。

    fail 与 unknown 措辞必须不同：前者是明确不符合，后者是信息不足待确认。

    ``job`` 非空时，若其数据时效为 stale/not_seen，追加一条**独立的待核实提示**。
    这条提示：
    - 不进入 ``criteria``，因此**不改变** ``hard_pass``；
    - 不把旧数据解释为"岗位已关闭"，只提示数据可能过期、需要核实。
    """
    gaps: list[str] = []
    for item in criteria:
        if item.verdict is MatchVerdict.FAIL:
            gaps.append(f"[明确不符合] {item.kind.value}：{item.reason}")
        elif item.verdict is MatchVerdict.UNKNOWN:
            gaps.append(f"[待确认] {item.kind.value}：{item.reason}")

    if job is not None:
        hint = STALE_FRESHNESS_HINTS.get(job.freshness)
        if hint is not None:
            gaps.append(f"[数据时效] {hint}")

    return gaps


def is_hard_pass(criteria: list[CriterionResult]) -> bool:
    """hard_pass 只由 criteria 决定：没有 fail 即为 True。

    ``True`` 的含义是"未发现明确不符合的硬条件"，**不是**"已确认满足全部招聘要求"。
    偏好不符不参与这里。
    """
    for item in criteria:
        if item.verdict is MatchVerdict.FAIL:
            return False
    return True

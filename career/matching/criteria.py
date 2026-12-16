"""招聘方硬性资格与用户求职偏好的确定性判定。

全部是纯函数：不读当前时间、不调模型、不读数据库、不访问网络。调用方显式传入
参照日 ``as_of``，因此相同输入必然得到相同输出。

判定纪律：
- 信息不足一律 ``UNKNOWN``，不推断、不猜测。
- 岗位侧没标注的维度不产生 ``CriterionResult``，不伪造 ``PASS``。
- 用户偏好不产生 ``FAIL``，只记录为 ``PreferenceMismatch``。
"""
from datetime import date

from career.jobs.models import Job, JobStatus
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

# 简历模型目前没有学历、毕业届次与招聘类型偏好，这三项无法与岗位侧比对。
# 缺失原因写进 reason，让用户知道该补什么，而不是得到一个含糊的"未知"。
MISSING_RESUME_FIELD_HINTS = {
    CriterionKind.RECRUIT_TYPE: "当前简历模型不包含招聘类型偏好",
    CriterionKind.DEGREE: "简历未提供学历信息",
    CriterionKind.GRAD_YEAR: "简历未提供毕业届次信息",
}


def _text_equal(left: str, right: str) -> bool:
    """去掉首尾空白后精确相等，或一方完整包含另一方。

    用于"杭州"与"杭州市"这类写法差异，不做简称或别名归并（"杭"不等于"杭州"）。
    """
    left_text = left.strip()
    right_text = right.strip()
    if not left_text or not right_text:
        return False
    if left_text == right_text:
        return True
    return left_text in right_text or right_text in left_text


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
    return CriterionResult(
        kind=CriterionKind.RECRUIT_TYPE,
        verdict=MatchVerdict.UNKNOWN,
        requirement=labels,
        candidate="",
        reason=(
            f"岗位招聘类型为 {labels}；{MISSING_RESUME_FIELD_HINTS[CriterionKind.RECRUIT_TYPE]}，"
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
            if _text_equal(want, city):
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
        if _text_equal(role, job.title):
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


def build_gaps(criteria: list[CriterionResult]) -> list[str]:
    """把 fail 与 unknown 的判定整理成面向用户的差距列表。

    fail 与 unknown 措辞必须不同：前者是明确不符合，后者是信息不足待确认。
    """
    gaps: list[str] = []
    for item in criteria:
        if item.verdict is MatchVerdict.FAIL:
            gaps.append(f"[明确不符合] {item.kind.value}：{item.reason}")
        elif item.verdict is MatchVerdict.UNKNOWN:
            gaps.append(f"[待确认] {item.kind.value}：{item.reason}")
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

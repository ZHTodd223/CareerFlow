"""单岗位深度解释的编排：授权 → 一次模型调用 → 事实依据校验 → 四态结果。

职责边界：

- 确定性判定永远由 ``MatchingService`` 负责。本服务不修改 ``criteria``、
  ``hard_pass``、``preference_mismatches`` 或 L1 的 ``gaps``，模型输出也没有
  可以覆盖它们的字段。
- 每次解释都用**当前**画像、**当前**岗位与**显式** ``as_of`` 重新执行一次
  ``match_one``：旧匹配结果可能对应旧画像或已改写的岗位正文，不能直接混用。
- 本服务是 ``career/matching/`` 下唯一允许访问 ``model.factory`` 的模块。
- 业务层只调用模型一次，不重试、不二次审查、不遍历候选列表。
"""
from datetime import date, datetime, timezone

from pydantic import ValidationError

from career.jobs.models import Job
from career.matching.errors import MatchingConsentRequired, MatchingInputError
from career.matching.explanation_input import (
    build_evidence_fields,
    build_explanation_messages,
)
from career.matching.explanation_models import (
    ExplanationStatus,
    JobMatchExplanation,
    MatchAnalysis,
    job_fingerprint,
)
from career.matching.explanation_validation import validate_analysis
from career.matching.models import MatchVerdict
from career.matching.service import MatchingService
from career.schemas import ConfirmedResume
from model.factory import get_chat_model

FAILED_MESSAGE = (
    "AI 分析失败：模型调用失败。岗位的确定性匹配结果未改变，可稍后重试。"
)
INVALID_MESSAGE = (
    "AI 分析失败：模型返回的结构不符合约定（可能包含判定字段或缺少必需字段）。"
    "确定性匹配结果未改变。"
)
NO_EVIDENCE_MESSAGE = (
    "AI 分析未通过事实依据校验，未展示任何结论。确定性匹配结果未改变。"
)
OK_MESSAGE = (
    "AI 分析已通过结构校验与事实依据校验。这不代表岗位完全匹配，"
    "也不代表简历事实全部真实，请核对。"
)


class MatchExplanationService:
    """单岗位匹配解释服务。显式入口，单岗位，一次调用。"""

    def __init__(self, *, model=None) -> None:
        self.model = model

    def explain(
        self,
        resume: ConfirmedResume,
        job: Job,
        *,
        as_of: date,
        consented: bool = False,
    ) -> JobMatchExplanation:
        """解释一个岗位的匹配情况。

        ``as_of`` 必须显式传入：本次会重新执行截止日期等确定性判定，参照日不能
        隐含取当天，否则同一输入跨日会给出不同结果。
        ``consented`` 必须是严格 True，判定发生在 ``get_chat_model()`` 之前。
        """
        if not isinstance(resume, ConfirmedResume):
            raise MatchingInputError("解释需要已确认的求职画像（ConfirmedResume）。")
        if not isinstance(job, Job):
            raise MatchingInputError("解释需要统一岗位模型（Job）。")
        if isinstance(as_of, datetime) or not isinstance(as_of, date):
            raise MatchingInputError("解释需要显式的参照日 as_of（date）。")

        # 用当前输入重新判定，而不是信任外部传入的旧 JobMatch。
        match = MatchingService().match_one(resume, job, as_of=as_of)
        context = {
            "match": match,
            "resume_confirmed_at": resume.confirmed_at,
            "job_identity": job.identity,
            "job_fingerprint": job_fingerprint(job),
            "as_of": as_of,
        }

        failed_kinds = [
            item.kind.value for item in match.criteria if item.verdict is MatchVerdict.FAIL
        ]
        if failed_kinds:
            return JobMatchExplanation(
                status=ExplanationStatus.NOT_REQUESTED,
                message=(
                    "该岗位存在明确不符合的硬条件（"
                    + "、".join(failed_kinds)
                    + "），默认不进行 AI 分析；硬条件判定未被修改。"
                ),
                **context,
            )

        if consented is not True:
            raise MatchingConsentRequired(
                "尚未确认允许把简历画像与岗位数据发送给外部模型，未调用模型。"
            )

        try:
            model = self.model if self.model is not None else get_chat_model()
            structured = model.with_structured_output(MatchAnalysis)
            raw = structured.invoke(build_explanation_messages(resume, job))
        except Exception as exc:
            # 模型失败用状态表达，不抛给调用方：抛异常会丢掉未受影响的 L1 结果。
            return JobMatchExplanation(
                status=ExplanationStatus.FAILED,
                message=FAILED_MESSAGE,
                issues=[f"模型调用异常：{type(exc).__name__}"],
                **context,
            )

        if isinstance(raw, MatchAnalysis):
            parsed = raw
        elif isinstance(raw, dict):
            try:
                parsed = MatchAnalysis.model_validate(raw)
            except ValidationError:
                return JobMatchExplanation(
                    status=ExplanationStatus.FAILED,
                    message=INVALID_MESSAGE,
                    issues=["模型输出未通过结构化校验"],
                    **context,
                )
        else:
            return JobMatchExplanation(
                status=ExplanationStatus.FAILED,
                message=INVALID_MESSAGE,
                issues=["模型未返回结构化分析结果"],
                **context,
            )

        checked, issues = validate_analysis(
            parsed, resume=resume, evidence_fields=build_evidence_fields(resume, job)
        )
        if checked is None:
            return JobMatchExplanation(
                status=ExplanationStatus.FAILED,
                message=NO_EVIDENCE_MESSAGE,
                issues=issues,
                **context,
            )

        status = ExplanationStatus.NEEDS_REVIEW if issues else ExplanationStatus.OK
        message = (
            OK_MESSAGE
            if status is ExplanationStatus.OK
            else f"AI 分析有 {len(issues)} 处内容未通过校验或需人工核对，已在 issues 中列出。"
        )
        return JobMatchExplanation(
            status=status,
            analysis=checked,
            issues=issues,
            message=message,
            analyzed_at=datetime.now(timezone.utc),
            **context,
        )

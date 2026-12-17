"""岗位匹配模块的公共入口。"""
from career.matching.criteria import (
    build_gaps,
    city_matches,
    evaluate_criteria,
    evaluate_preferences,
    is_hard_pass,
    job_title_matches,
)
from career.matching.errors import (
    MatchingConsentRequired,
    MatchingError,
    MatchingInputError,
)
from career.matching.explanation_models import (
    EvidenceRef,
    EvidenceSource,
    ExplanationStatus,
    GapKind,
    JobMatchExplanation,
    MatchAnalysis,
    MatchPoint,
    MatchPointKind,
    PreparationAdvice,
    SkillGap,
    is_explanation_current,
    job_fingerprint,
)
from career.matching.explanation_service import MatchExplanationService
from career.matching.models import (
    CriterionKind,
    CriterionResult,
    JobMatch,
    MatchBatch,
    MatchVerdict,
    PreferenceKind,
    PreferenceMismatch,
)
from career.matching.service import MatchingService, deduplicate_jobs

__all__ = [
    "CriterionKind",
    "CriterionResult",
    "EvidenceRef",
    "EvidenceSource",
    "ExplanationStatus",
    "GapKind",
    "JobMatch",
    "JobMatchExplanation",
    "MatchAnalysis",
    "MatchBatch",
    "MatchExplanationService",
    "MatchPoint",
    "MatchPointKind",
    "MatchVerdict",
    "MatchingConsentRequired",
    "MatchingError",
    "MatchingInputError",
    "MatchingService",
    "PreparationAdvice",
    "PreferenceKind",
    "PreferenceMismatch",
    "SkillGap",
    "build_gaps",
    "city_matches",
    "deduplicate_jobs",
    "evaluate_criteria",
    "evaluate_preferences",
    "is_explanation_current",
    "is_hard_pass",
    "job_fingerprint",
    "job_title_matches",
]

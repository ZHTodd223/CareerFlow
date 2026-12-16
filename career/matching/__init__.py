"""岗位匹配模块的公共入口。"""
from career.matching.criteria import (
    build_gaps,
    city_matches,
    evaluate_criteria,
    evaluate_preferences,
    is_hard_pass,
    job_title_matches,
)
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
    "JobMatch",
    "MatchBatch",
    "MatchVerdict",
    "MatchingService",
    "PreferenceKind",
    "PreferenceMismatch",
    "build_gaps",
    "city_matches",
    "deduplicate_jobs",
    "evaluate_criteria",
    "evaluate_preferences",
    "is_hard_pass",
    "job_title_matches",
]

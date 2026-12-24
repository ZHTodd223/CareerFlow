"""P6-B3 把复盘里的搜索建议转成岗位搜索表单的预填参数。

设计要点：

- **只使用现有 JobQuery 字段**：keyword / cities / recruit_types。不新增查询条件，
  不另建搜索系统。转换结果会先用 ``JobQuery` 校验一次，非法值直接拒绝。
- **不自动搜索**：这里只产出"待填入表单的参数"，是否查询由用户在岗位搜索页
  手动点击。本模块不 import 任何 Provider，也不消耗 OfferDao 额度。
- **不写长期偏好、不写向量记忆、不改简历**：产出的是一个一次性字典。
- **只做正向条件**：没有"排除城市/排除方向"字段，因此一次拒绝无法变成永久排除。
"""
from __future__ import annotations

from dataclasses import dataclass

from career.jobs.models import JobQuery, RecruitType
from career.review.models import SearchSuggestion

# 跨页面传递待应用参数时使用的会话键。岗位搜索页读取后立即删除。
JOB_SEARCH_PREFILL_KEY = "p6b_job_search_prefill"

# 岗位搜索页表单里对应的 widget key（与 career/pages/job_search.py 保持一致）。
PREFILL_WIDGET_KEYS = {
    "keyword": "job_keyword_input",
    "cities": "job_cities_input",
    "recruit_types": "job_types_input",
}


class SearchPrefillError(ValueError):
    """搜索建议无法转换成合法的表单参数。"""


@dataclass(frozen=True)
class SearchPrefill:
    """一次待填入岗位搜索表单的参数。只包含 JobQuery 支持的三个字段。"""

    keyword: str
    cities_text: str
    recruit_types: tuple[str, ...]
    suggestion_id: str = ""
    rationale: str = ""

    def as_query(self, *, limit: int = 20) -> JobQuery:
        """转换成 JobQuery，用于校验参数合法（不用于自动查询）。"""
        return JobQuery(
            keyword=self.keyword or None,
            cities=[city for city in self.cities_text.split("、") if city],
            recruit_types=list(self.recruit_types),
            limit=limit,
        )


def _clean_cities(cities: list[str]) -> list[str]:
    cleaned: list[str] = []
    for city in cities:
        value = (city or "").strip()
        if value and value not in cleaned:
            cleaned.append(value)
    return cleaned


def build_prefill(
    suggestion: SearchSuggestion,
    *,
    adopt_keyword: bool = True,
    adopt_cities: bool = True,
    adopt_recruit_types: bool = True,
    keyword_override: str | None = None,
    cities_override: list[str] | None = None,
    recruit_types_override: list[RecruitType] | None = None,
) -> SearchPrefill:
    """把建议（或用户在页面上改过的版本）转成表单参数。

    用户可以选择只采纳其中一部分：未采纳的字段留空，不会"顺手"带上。
    """
    if not isinstance(suggestion, SearchSuggestion):
        raise SearchPrefillError("搜索建议格式无效。")

    keyword = ""
    if adopt_keyword:
        raw_keyword = (
            keyword_override if keyword_override is not None else suggestion.keyword
        )
        keyword = (raw_keyword or "").strip()

    cities: list[str] = []
    if adopt_cities:
        raw_cities = cities_override if cities_override is not None else suggestion.cities
        cities = _clean_cities(list(raw_cities))

    recruit_types: list[RecruitType] = []
    if adopt_recruit_types:
        raw_types = (
            recruit_types_override
            if recruit_types_override is not None
            else suggestion.recruit_types
        )
        for item in raw_types:
            if not isinstance(item, RecruitType):
                raise SearchPrefillError("招聘类型必须是 RecruitType。")
            if item not in recruit_types:
                recruit_types.append(item)

    if not keyword and not cities and not recruit_types:
        raise SearchPrefillError(
            "没有可填入的搜索参数：请至少采纳关键词、城市或招聘类型中的一项。"
        )

    prefill = SearchPrefill(
        keyword=keyword,
        cities_text="、".join(cities),
        recruit_types=tuple(item.value for item in recruit_types),
        suggestion_id=suggestion.suggestion_id,
        rationale=suggestion.rationale,
    )
    # 用真实 JobQuery 校验一次：字段长度、城市去空白、类型取值都在这里定案。
    prefill.as_query()
    return prefill


def prefill_payload(prefill: SearchPrefill) -> dict:
    """跨页面传递的纯数据（可安全放进 st.session_state）。"""
    return {
        "keyword": prefill.keyword,
        "cities_text": prefill.cities_text,
        "recruit_types": list(prefill.recruit_types),
        "suggestion_id": prefill.suggestion_id,
        "rationale": prefill.rationale,
    }


__all__ = [
    "JOB_SEARCH_PREFILL_KEY",
    "PREFILL_WIDGET_KEYS",
    "SearchPrefill",
    "SearchPrefillError",
    "build_prefill",
    "prefill_payload",
]

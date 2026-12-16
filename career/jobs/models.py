"""统一岗位模型、查询条件与查询结果。

这里只定义数据结构和取值约束，不访问网络、不读快照，也不连接现有 Agent。
来源没有提供的字段保持 None 或空列表，不用岗位名称、更新时间或城市去推测。
"""
from datetime import date
from enum import StrEnum

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class RecruitType(StrEnum):
    """归一后的招聘类型；原始标签另存在 Job.recruit_labels。"""

    INTERN = "intern"
    CAMPUS = "campus"
    SOCIAL = "social"
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    OTHER = "other"


class JobStatus(StrEnum):
    """来源能支持的岗位状态。

    listed 只表示来源记录未被标记关闭或过期，不代表仍在招聘。
    """

    LISTED = "listed"
    CLOSED = "closed"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


class JobFreshness(StrEnum):
    """单条岗位最近一次观测的时效；与是否仍在招聘是两件事。"""

    RECENT = "recent"
    STALE = "stale"
    NOT_SEEN = "not_seen"
    UNKNOWN = "unknown"


class Job(BaseModel):
    """各数据源共用的岗位。

    岗位身份只由 (source, source_job_id) 确定，不能用公司、标题或城市去重。
    例如 OfferDao 一张多岗位卡片的子岗位使用 ``<posting_id>#<positions 下标>``
    作为 source_job_id；下标从 0 开始，适配器负责生成，其他代码把它当普通标识。
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    source: str = Field(
        min_length=1,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="数据源代码，如 job_radar、offerdao；新适配器使用自己的稳定代码",
    )
    source_job_id: str = Field(
        min_length=1,
        description="在 source 内唯一的岗位记录标识；OfferDao 子岗位含 #下标",
    )
    title: str = Field(min_length=1, description="岗位名称")
    company: str = Field(min_length=1, description="公司、学校或其他招聘机构")
    cities: list[str] = Field(
        default_factory=list,
        description="工作地点标签；支持多个，可能包含远程等非城市标签，未知时为空",
    )
    recruit_types: list[RecruitType] = Field(
        default_factory=list,
        description="归一招聘类型；混合标签保留多个，未知时为空",
    )
    recruit_labels: list[str] = Field(
        default_factory=list,
        description="来源原始招聘标签，按来源原样保留，供核对和后续重新映射",
    )
    description: str | None = Field(
        default=None,
        description="岗位职责原文或来源简介；缺失、空正文时为 None，不由适配器补写",
    )
    requirements: str | None = Field(
        default=None,
        description="任职要求原文；缺失时为 None，不由岗位名称推测",
    )
    degree_min: str | None = Field(
        default=None,
        description="来源标注的最低学历原值，例如 Job Radar 的 degree_min；未知为 None",
    )
    grad_year: int | None = Field(
        default=None,
        ge=1900,
        le=2200,
        description="来源标注的毕业届次年份；OfferDao 的正文届次不在此推断",
    )
    published_at: date | None = Field(
        default=None,
        description="来源标注的发布日期；与观测时间、审核时间分开",
    )
    deadline: date | None = Field(
        default=None,
        description="来源给出的明确截止日期；文本有效期不解析成日期",
    )
    observed_at: AwareDatetime | None = Field(
        default=None,
        description=(
            "来源最近一次观测到岗位列表中出现该记录的时间（带时区）；"
            "不是本地查询时间，也不是 OfferDao 的审核或续期时间"
        ),
    )
    freshness: JobFreshness = Field(
        default=JobFreshness.UNKNOWN,
        description="最近观测的时效；recent 也不等于仍在招聘",
    )
    status: JobStatus = Field(
        default=JobStatus.UNKNOWN,
        description="来源支持的状态；未确认时用 unknown/listed，不推断可投",
    )
    validity_note: str | None = Field(
        default=None,
        description="来源给出的非日期时效标签，例如 OfferDao 的 valid_period",
    )
    source_url: str | None = Field(
        default=None,
        description="来源提供的原始岗位或原帖链接；可能不是岗位直达页或投递入口",
    )
    detail_url: str | None = Field(
        default=None,
        description="平台的岗位详情页；OfferDao 为 https://offerdao.ai/j/<posting_id>",
    )
    apply_url: str | None = Field(
        default=None,
        description="已明确为实际投递入口的链接；无法确认时留 None，不用详情页冒充",
    )

    @field_validator(
        "description",
        "requirements",
        "degree_min",
        "validity_note",
        "source_url",
        "detail_url",
        "apply_url",
    )
    @classmethod
    def _blank_optional_to_none(cls, value: str | None) -> str | None:
        """真实接口有 None 也有空串；统一把没有内容的可选字段存为 None。"""
        if value is None or not value.strip():
            return None
        return value

    @field_validator("cities", "recruit_labels")
    @classmethod
    def _no_blank_text_items(cls, values: list[str]) -> list[str]:
        """空串通常代表适配器拆分或清洗有误，明确拒绝。"""
        if any(not value.strip() for value in values):
            raise ValueError("列表不能包含空字符串；缺失请用空列表")
        return values

    @field_validator("recruit_types")
    @classmethod
    def _unique_recruit_types(cls, values: list[RecruitType]) -> list[RecruitType]:
        return list(dict.fromkeys(values))

    @property
    def identity(self) -> str:
        """跨来源仍可区分的身份：``<source>:<source_job_id>``。"""
        return f"{self.source}:{self.source_job_id}"


class JobQuery(BaseModel):
    """统一的岗位查询条件。

    上层只使用这些字段，不接触平台的 q、role、employment_type、limit/offset 上限等。
    城市列表内是“任一城市”，招聘类型列表内是“任一类型”；空列表表示不按该维度筛选。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    keyword: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="岗位关键词；各来源按自身字段做字面初筛，不能当精准匹配或资格判断",
    )
    cities: list[str] = Field(
        default_factory=list,
        description="城市列表，任一匹配即可；空列表表示不限城市",
    )
    recruit_types: list[RecruitType] = Field(
        default_factory=list,
        description="归一招聘类型列表，任一匹配即可；空列表表示不限类型",
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=100,
        description="本次最多返回的岗位数量，适配器内部可以按来源分页读取",
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="跳过前多少条统一结果；来源不支持的服务端偏移由适配器转换",
    )

    @field_validator("cities")
    @classmethod
    def _clean_cities(cls, cities: list[str]) -> list[str]:
        cleaned: list[str] = []
        for city in cities:
            city = city.strip()
            if not city:
                raise ValueError("城市列表不能包含空字符串；不限城市请用空列表")
            if city not in cleaned:
                cleaned.append(city)
        return cleaned

    @field_validator("recruit_types")
    @classmethod
    def _unique_recruit_types(cls, values: list[RecruitType]) -> list[RecruitType]:
        return list(dict.fromkeys(values))

    @field_validator("limit", "offset", mode="before")
    @classmethod
    def _reject_bool(cls, value: object) -> object:
        """Pydantic 默认把 True 当作整数 1，分页参数不接受这种输入。"""
        if isinstance(value, bool):
            raise ValueError("分页参数必须是整数，不能是布尔值")
        return value


class JobSearchStatus(StrEnum):
    """一次数据源查询的四种互斥结果。"""

    OK = "ok"
    EMPTY = "empty"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


class JobSearchResult(BaseModel):
    """统一查询结果。失败和不可用不是空结果，上层先看 status 再处理。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: str = Field(
        min_length=1,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="本次查询的数据源代码，与 jobs 中岗位的 source 一致",
    )
    status: JobSearchStatus = Field(description="ok、empty、failed 或 unavailable")
    jobs: list[Job] = Field(
        default_factory=list,
        description="仅 status=ok 时有岗位；其余状态为空列表",
    )
    message: str = Field(
        default="",
        description="面向用户的说明；failed/unavailable 时必须写明可读原因且不要包含密钥",
    )

    @model_validator(mode="after")
    def _check_status_and_jobs(self) -> "JobSearchResult":
        if self.status == JobSearchStatus.OK and not self.jobs:
            raise ValueError("status=ok 时必须返回岗位；查询成功但无岗位请用 status=empty")
        if self.status != JobSearchStatus.OK and self.jobs:
            raise ValueError("只有 status=ok 可以携带岗位；空、失败和不可用不应有岗位")
        if self.status in (JobSearchStatus.FAILED, JobSearchStatus.UNAVAILABLE) and not self.message.strip():
            raise ValueError("status=failed 或 unavailable 时必须提供非空的可读错误说明")
        for job in self.jobs:
            if job.source != self.source:
                raise ValueError("查询结果中的岗位 source 必须与结果 source 一致")
        return self

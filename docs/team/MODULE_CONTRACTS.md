# CareerFlow 模块接口与数据模型契约

本文定义三人并行开发时**跨模块传递的数据**和**服务方法签名**。它是 A、B、负责人之间唯一的接口约定。

> **本文只写契约，不写实现。** 契约中标记为「已实现」的，源码里真实存在；标记为「待实现」的，是本轮之后要写的代码，目前不存在。

## 目录

1. [契约的效力与变更](#1-契约的效力与变更)
2. [已实现模型清单（事实核对）](#2-已实现模型清单事实核对)
3. [契约一：岗位匹配结果](#3-契约一岗位匹配结果)
4. [契约二：个性化求职材料](#4-契约二个性化求职材料)
5. [契约三：投递记录及业务状态](#5-契约三投递记录及业务状态)
6. [契约四：招聘邮件事件](#6-契约四招聘邮件事件)
7. [契约五：日程对象与冲突检测结果](#7-契约五日程对象与冲突检测结果)
8. [契约六：Agent 工具调用结果](#8-契约六agent-工具调用结果)
9. [契约七：错误与状态语义总表](#9-契约七错误与状态语义总表)
10. [Mock 与测试替身替换表](#10-mock-与测试替身替换表)
11. [合成数据规范](#11-合成数据规范)

---

## 1. 契约的效力与变更

### 1.1 效力

- **已实现模型**：字段名、类型、约束以源码为准，本文只做索引与使用说明。**任何人不得修改**。
- **待实现契约**：字段名、方法名、返回类型是 A/B 与负责人之间的约定。**实现时不得擅自改名或改语义**。
- 实现过程中发现契约不够用 → 提变更方案（[DEVELOPMENT_GUIDE.md 第 4.6 节](DEVELOPMENT_GUIDE.md#46-公共文件变更流程)），获批后**先改本文，再改代码**。

### 1.2 变更流程

1. 在 PR 描述里写：要改哪个契约、哪个字段/方法、为什么现有不够用、影响谁。
2. 负责人确认后，由负责人修改本文（`docs/team/MODULE_CONTRACTS.md` 属公共层）。
3. 相关各方同步更新自己的代码与测试。
4. 变更提交与代码提交分开，便于回溯。

### 1.3 归属与维护

| 契约 | 维护人 | 实现人 | 状态 |
|---|---|---|---|
| `Job` / `JobQuery` / `JobSearchResult` / `JobProvider` | 负责人 | 负责人 | 已实现（冻结） |
| `ResumeProfile` / `JobPreferences` / `ConfirmedResume` | 负责人 | 负责人 | 已实现（冻结） |
| `ConfirmedImportJob` / `ManualJobStore` | 负责人 | 负责人 | 已实现（冻结） |
| 岗位匹配结果 `MatchResult` | 负责人 | 负责人 | 待实现 |
| 个性化材料 `MaterialRecord` 等 | 负责人定契约，组员 A 实现 | 组员 A | 待实现 |
| 投递记录 `Application` | 负责人定契约，组员 A 实现 | 组员 A | 待实现 |
| 招聘邮件事件 `JobMailEvent` | 负责人定契约，组员 B 实现 | 组员 B | 待实现 |
| 日程 `ScheduleItem` / `ConflictResult` | 负责人定契约，组员 B 实现 | 组员 B | 待实现 |
| Agent 工具结果 `ToolResult` | 负责人 | 负责人 | 待实现 |

---

## 2. 已实现模型清单（事实核对）

以下内容**已在 `main @ ed1b430` 中真实存在**，字段与约束以源码为准。本文不复述全部字段，只指出复用要点与禁止事项。

### 2.1 统一岗位 `Job`

**位置**：`career/jobs/models.py:51`，从 `career.jobs` 导入。

| 要点 | 说明 |
|---|---|
| 身份 | `(source, source_job_id)` 唯一，用 `job.identity` 得到 `"<source>:<source_job_id>"` |
| `source` 取值 | 已有 `job_radar`、`offerdao`、`manual`；新来源用自己的稳定小写代码 |
| 必填 | `source`、`source_job_id`、`title`、`company` |
| 可为空 | `cities`、`recruit_types`、`recruit_labels` 默认空列表；`description`、`requirements`、`degree_min`、`grad_year`、`published_at`、`deadline`、`observed_at`、`validity_note`、`source_url`、`detail_url`、`apply_url` 默认 `None` |
| 枚举 | `RecruitType`（intern/campus/social/full_time/part_time/other）、`JobStatus`（listed/closed/expired/unknown）、`JobFreshness`（recent/stale/not_seen/unknown） |
| 不可变约定 | 模型本身可变（Pydantic），但**跨模块传递时应视为只读**；需要修改时用 `model_copy(deep=True)` |
| 禁止 | 不得给 `Job` 加字段来表达匹配分、材料、投递状态。这些属于各自契约的模型 |

### 2.2 查询条件与结果 `JobQuery` / `JobSearchResult`

**位置**：`career/jobs/models.py:177`、`career/jobs/models.py:247`。

- `JobQuery`：`keyword`（1–200 字符或 None）、`cities`、`recruit_types`、`limit`（1–100，默认 20）、`offset`（≥0）。`extra="forbid"`。
- `JobSearchResult`：`source`、`status`（`ok`/`empty`/`failed`/`unavailable`）、`jobs`、`message`。四态互斥由 `model_validator` 强制：`ok` 必须有岗位，非 `ok` 必须无岗位，`failed`/`unavailable` 必须有非空 `message`。

**使用纪律**：先看 `status` 再处理 `jobs`，不要写 `if result.jobs:` 把失败当空结果。

### 2.3 岗位来源接口 `JobProvider`

**位置**：`career/jobs/provider.py:7`。

```python
class JobProvider(ABC):
    @abstractmethod
    def search(self, query: JobQuery) -> JobSearchResult: ...
```

只有一个方法。**不得**给这个接口加方法（会破坏两个已有实现）。

### 2.4 简历与求职画像

**位置**：`career/schemas.py`。

| 模型 | 关键字段 | 用途 |
|---|---|---|
| `EvidenceFact` | `value`、`evidence` | 一项带原文依据的事实 |
| `Skill` | `name`、`evidence` | 技能 |
| `ProjectExperience` | `name`、`description`、`tech_stack`、`evidence` | 项目经历 |
| `ResumeConflict` / `ConflictStatement` | `field`、`statements`、`note` | 矛盾信息 |
| `ResumeProfile` | `name`、`school`、`major`、`grade`、`work_experience_years`、`skills`、`projects`、`conflicts` | 简历客观事实 |
| `JobPreferences` | `target_roles`、`target_cities`、`availability`、`evidence` | 求职意向 |
| **`ConfirmedResume`** | `profile`、`preferences`、`user_fields`、`confirmed_at` | **用户确认后的画像快照** |
| `ResumeRecord` | 含 `draft_profile`、`confirmed` | 会话工作区（**含未确认草稿**） |

**关键区分（A 必须遵守）**：

- 材料生成、匹配、投递**只能使用 `ConfirmedResume`**（用户已确认）。
- **不得**使用 `ResumeRecord.draft_profile`（未确认草稿）作为业务输入。
- `ConfirmedResume` 没有 `resume_id` 字段。跨模块传递时由调用方附加身份，或在 A2 持久化时生成 `resume_id`（见契约三）。

### 2.5 手动导入岗位

**位置**：`career/jobs/manual_job_models.py`。

| 模型 | 说明 |
|---|---|
| `JobExtraction` / `JobDraft` / `ImportRecord` | 手动导入的内部流程模型，**跨模块不使用** |
| `ConfirmedImportJob` | `job: Job`、`jd_text: str`、`draft: JobDraft`、`confirmed_at` |
| `ManualJobStore` | 会话内已确认快照库；`.jobs` 返回 `list[Job]` 深拷贝，`.snapshots` 返回 `list[ConfirmedImportJob]` 深拷贝 |

**复用方式**：需要手动导入的岗位时，用 `ManualJobStore.jobs`（统一 `Job`）。需要原始 JD 文本时，用 `.snapshots` 找对应 `ConfirmedImportJob.jd_text`。**不要重新解析 JD，不要重新调模型。**

### 2.6 既有服务入口

| 服务 | 方法 | 说明 |
|---|---|---|
| `JobService` | `search(query, sources=None) -> JobServiceResult` | 双源查询，来源异常隔离 |
| `ResumeService` | `load_file` / `import_text` / `extract` / `update_draft` / `confirm` / `reopen` | 简历流程 |
| `ManualJobService` | `extract(record, consented=True)` / `update_draft` / `confirm(..., acknowledged=True)` | 手动导入流程 |
| `get_chat_model()` | `-> ChatOpenAI` | **唯一**模型客户端入口 |

---

## 3. 契约一：岗位匹配结果

**状态**：待实现。**归属**：负责人（`career/matching/`）。**实现波次**：W1–W2。

### 3.1 设计目标

把「已确认简历 + 岗位」变成「可解释的匹配结果」：哪些硬条件满足、哪些不满足、哪些无法判断，并给出可追溯的理由。**不做投递、不做材料生成。**

### 3.2 模型

```python
# career/matching/models.py（待实现）
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime
from career.jobs.models import Job
from career.schemas import ConfirmedResume


class MatchVerdict(StrEnum):
    """单条硬条件的判定结果。"""
    PASS = "pass"            # 明确满足
    FAIL = "fail"            # 明确不满足
    UNKNOWN = "unknown"      # 信息不足，无法判断（不等于不满足）


class CriterionKind(StrEnum):
    """硬条件类型。只列出当前真实存在的判断维度。"""
    RECRUIT_TYPE = "recruit_type"      # 招聘类型（实习/校招/社招）
    CITY = "city"                      # 城市
    DEGREE = "degree"                  # 学历
    GRAD_YEAR = "grad_year"            # 毕业届次
    DEADLINE = "deadline"              # 是否已过截止日期


class CriterionResult(BaseModel):
    """一条硬条件的判定，必须能回指依据。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: CriterionKind
    verdict: MatchVerdict
    requirement: str = Field(default="", description="岗位侧的要求原文或结构化值")
    candidate: str = Field(default="", description="简历侧的事实值")
    reason: str = Field(default="", description="面向用户的简短解释")


class JobMatch(BaseModel):
    """一个岗位的匹配结果。不含材料、不含投递状态。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job: Job
    criteria: list[CriterionResult] = Field(default_factory=list)
    hard_pass: bool = Field(description="所有硬条件都不是 fail")
    explanation: str = Field(default="", description="模型给出的匹配说明；仅解释，不改判定")
    gaps: list[str] = Field(default_factory=list, description="明确的差距，来自 fail 或 unknown 条件")
    matched_at: AwareDatetime


class MatchBatch(BaseModel):
    """一次匹配的完整结果。"""
    model_config = ConfigDict(extra="forbid")

    resume_confirmed_at: AwareDatetime = Field(
        description="本次匹配使用的简历确认时间；用于判断结果是否过期"
    )
    matches: list[JobMatch] = Field(default_factory=list)
    total_candidates: int = Field(ge=0, description="参与匹配的岗位数（去重后）")
```

### 3.3 服务接口

```python
# career/matching/service.py（待实现）
class MatchingService:
    def __init__(self, *, model=None): ...

    def match(
        self,
        resume: ConfirmedResume,
        jobs: list[Job],
        *,
        max_candidates: int = 50,
    ) -> MatchBatch:
        """对岗位做硬条件筛选 + 模型解释。不生成材料，不写数据库。"""

    def explain(self, resume: ConfirmedResume, job: Job) -> JobMatch:
        """单个岗位的完整匹配（含模型解释）。"""
```

**约定**：

- `criteria` 的顺序固定为 `RECRUIT_TYPE`、`CITY`、`DEGREE`、`GRAD_YEAR`、`DEADLINE`，只包含能判断的维度。
- `hard_pass` 只由 `criteria` 决定，**不受 `explanation` 影响**。模型不能说"其实可以"就翻转 `fail`。
- `explanation` 只能解释，不能引入简历/岗位中不存在的事实。
- 空岗位列表返回 `MatchBatch(matches=[], total_candidates=0)`，不抛异常。

### 3.4 与 A/B 的关系

- **不依赖 A/B**。输入是已实现的 `ConfirmedResume` 与 `Job`。
- A 的材料生成可以接收 `JobMatch` 作为可选输入（用于"针对差距写材料"），但**必须能只靠 `ConfirmedResume + Job` 工作**，不能把 `JobMatch` 变成硬依赖。

---

## 4. 契约二：个性化求职材料

**状态**：待实现。**归属**：组员 A（`career/materials/`）。**实现波次**：W1。

### 4.1 设计目标

基于**已确认简历**与**岗位**生成六类材料草稿，用户修改并确认后形成快照。**所有关于用户的事实必须能回指简历原文。**

### 4.2 材料类型

```python
# career/materials/models.py（待实现）
from enum import StrEnum


class MaterialType(StrEnum):
    RESUME_SUGGESTION = "resume_suggestion"  # 简历优化建议
    COVER_LETTER = "cover_letter"            # 求职信
    GREETING = "greeting"                    # 打招呼话术
    APPLICATION_EMAIL = "application_email"  # 投递邮件
    SELF_INTRO = "self_intro"                # 自我介绍
    INTERVIEW_PREP = "interview_prep"        # 面试准备建议
```

**只实现这六类。** 新增类型需负责人批准并更新本节。

### 4.3 模型

```python
# career/materials/models.py（待实现）
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime


class MaterialFact(BaseModel):
    """材料中的一条事实断言及其简历依据。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(description="材料中的一句话")
    evidence: str = Field(
        default="",
        description="ConfirmedResume 中逐字存在的原文片段；无法回指时为空字符串",
    )
    is_placeholder: bool = Field(
        default=False,
        description="True 表示这是让用户补充的占位提示，不是已声称的事实",
    )


class MaterialDraft(BaseModel):
    """模型生成经校验后的可编辑草稿。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    material_type: MaterialType
    content: str = Field(description="完整材料正文，Markdown 或纯文本")
    facts: list[MaterialFact] = Field(
        default_factory=list,
        description="正文中涉及用户事实的断言；每条都要能回指简历",
    )
    unsupported_claims: list[str] = Field(
        default_factory=list,
        description="校验发现的、无法回指简历的断言；保留供用户核对，不进入确认结果",
    )
    revision: int = Field(default=0, ge=0)


class ConfirmedMaterial(BaseModel):
    """用户确认后的不可变快照。"""
    model_config = ConfigDict(extra="forbid")

    material_type: MaterialType
    content: str
    facts: list[MaterialFact]
    confirmed_at: AwareDatetime
    resume_confirmed_at: AwareDatetime = Field(
        description="生成时使用的简历确认时间；简历重新确认后此材料视为过期"
    )
    job_identity: str = Field(description="对应岗位的 Job.identity，格式 <source>:<source_job_id>")


class MaterialRecord(BaseModel):
    """一次材料生成的完整工作区。"""
    model_config = ConfigDict(extra="forbid")

    material_type: MaterialType
    job_identity: str
    draft: MaterialDraft | None = None
    confirmed: ConfirmedMaterial | None = None
    revision: int = Field(default=0, ge=0)
```

### 4.4 服务接口

```python
# career/materials/service.py（待实现）
class MaterialService:
    def __init__(self, *, model=None): ...

    def generate(
        self,
        resume: ConfirmedResume,
        job: Job,
        material_type: MaterialType,
    ) -> MaterialRecord:
        """生成一次草稿。模型只调用一次。失败抛 MaterialGenerationError。"""

    def update_draft(
        self, record: MaterialRecord, content: str
    ) -> MaterialRecord:
        """保存用户修改；内容变化使 confirmed 失效并 revision+1。"""

    def confirm(
        self, record: MaterialRecord, *, acknowledged: bool = False
    ) -> MaterialRecord:
        """acknowledged is True 才生成 ConfirmedMaterial；否则抛 MaterialConfirmationRequired。"""
```

**错误类型**（定义在 `career/materials/models.py` 或 `errors.py`）：

```python
class MaterialError(ValueError):
    """材料流程可向用户说明的错误基类。"""

class MaterialInputError(MaterialError):
    """输入不足：简历未确认、岗位缺 title/company、材料类型未知。"""

class MaterialGenerationError(MaterialError):
    """模型调用失败或输出不符合约定结构。"""

class MaterialConfirmationRequired(MaterialError):
    """未显式确认。"""

class MaterialValidationError(MaterialError):
    """草稿内容不合法（例如 content 为空、超长）。"""
```

### 4.5 与既有代码的关系

| 复用 | 方式 |
|---|---|
| `get_chat_model()` | `MaterialService(model=None)` 时惰性调用 |
| `ConfirmedResume` | 唯一允许的简历输入 |
| `Job` | 唯一允许的岗位输入 |
| `prompts/` 目录约定 | 提示词放 `prompts/materials/<type>.txt` |
| 证据校验思想 | 参考 `career/resume_service.validate_extraction`，但**不复用其函数**（那是简历专用） |

**禁止**：

- 不得 import `career.resume_service` 的私有函数。
- 不得修改 `career/schemas.py`。
- 不得在 `career/materials/` 里定义新的简历模型。

### 4.6 与 A2/A3 的关系

- A2 持久化时，`MaterialRecord` 需要 `application_id` 或 `material_id` 作为主键。**这由 A2 的契约三决定**，不在本契约里加字段。
- A3 的 API 输出模型从 `MaterialRecord` 转换，不直接返回内部模型（可隐藏 `unsupported_claims`）。

---

## 5. 契约三：投递记录及业务状态

**状态**：待实现。**归属**：组员 A（`career/db/`）。**实现波次**：W2–W3。

### 5.1 设计目标

把「岗位、材料、投递动作、状态变化」持久化到 MySQL，支持查询与状态推进。**不做真实投递**（只做本地模拟记录）。

### 5.2 实体与关系

```
求职画像 resume_snapshots (1) ──< (N) 投递记录 applications
岗位 job_refs (1) ──────────────< (N) 投递记录 applications
投递记录 applications (1) ──────< (N) 求职材料 materials
投递记录 applications (1) ──────< (N) 状态变更 application_status_events
岗位收藏 job_favorites（独立）
```

**岗位不建独立表**：`Job` 来自外部数据源，会变化。投递记录里**内嵌岗位快照**（`job_source`、`job_source_job_id`、`job_title`、`job_company`、`job_snapshot_json`），保证历史可追溯。

### 5.3 模型

```python
# career/db/models.py（待实现）
from datetime import date, datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime


class ApplicationStatus(StrEnum):
    DRAFT = "draft"              # 已创建，未提交
    SUBMITTED = "submitted"      # 已提交（模拟或真实，由 source 区分）
    INTERVIEWING = "interviewing"
    OFFERED = "offered"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class ApplicationSource(StrEnum):
    MANUAL = "manual"            # 用户手工记录
    SIMULATED = "simulated"      # 系统模拟投递（当前唯一允许的"投递"）
    EXTERNAL = "external"        # 真实外部投递（当前不实现，保留语义）


class JobSnapshot(BaseModel):
    """投递时的岗位快照，避免外部岗位变化后历史失真。"""
    model_config = ConfigDict(extra="forbid")

    source: str
    source_job_id: str
    title: str
    company: str
    cities: list[str] = Field(default_factory=list)
    source_url: str | None = None

    @property
    def identity(self) -> str:
        return f"{self.source}:{self.source_job_id}"


class Application(BaseModel):
    """一条投递记录。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    application_id: str = Field(description="UUID 字符串")
    user_id: str = Field(default="local")
    job: JobSnapshot
    status: ApplicationStatus = ApplicationStatus.DRAFT
    source: ApplicationSource = ApplicationSource.MANUAL
    resume_confirmed_at: AwareDatetime | None = Field(
        default=None, description="投递时使用的简历确认时间"
    )
    note: str = Field(default="", max_length=2000)
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ApplicationStatusEvent(BaseModel):
    """状态变更历史，用于审计与幂等判断。"""
    model_config = ConfigDict(extra="forbid")

    application_id: str
    from_status: ApplicationStatus | None
    to_status: ApplicationStatus
    reason: str = Field(default="")
    occurred_at: AwareDatetime


class JobFavorite(BaseModel):
    """岗位收藏。"""
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(default="local")
    job: JobSnapshot
    created_at: AwareDatetime
```

### 5.4 状态转换规则

```
draft ──submit──> submitted ──interview──> interviewing ──offer──> offered
  │                   │                          │
  │                   │                          └──reject──> rejected
  │                   └──reject────────────────────────────────────> rejected
  └──cancel──> cancelled

终态：offered / rejected / cancelled（不可再转换）
```

| 从 | 允许到 |
|---|---|
| `draft` | `submitted`、`cancelled` |
| `submitted` | `interviewing`、`rejected`、`cancelled` |
| `interviewing` | `offered`、`rejected`、`cancelled` |
| `offered` / `rejected` / `cancelled` | 无（终态） |

**规则**：

- 非法转换抛 `ApplicationTransitionError`，不改数据库。
- 转换到相同状态视为幂等成功（不新增 `ApplicationStatusEvent`）。
- 每次有效转换写一条 `ApplicationStatusEvent`，与 `Application.status` 更新在**同一事务**。

### 5.5 Repository 接口

```python
# career/db/repositories.py（待实现）
from abc import ABC, abstractmethod


class ApplicationRepository(ABC):
    @abstractmethod
    def create(self, application: Application) -> Application: ...

    @abstractmethod
    def get(self, application_id: str, *, user_id: str = "local") -> Application | None: ...

    @abstractmethod
    def list_by_user(
        self, *, user_id: str = "local", status: ApplicationStatus | None = None, limit: int = 50, offset: int = 0
    ) -> list[Application]: ...

    @abstractmethod
    def update_status(
        self, application_id: str, to_status: ApplicationStatus, *, reason: str = "", occurred_at: datetime
    ) -> Application:
        """原子更新状态并写事件；非法转换抛 ApplicationTransitionError。"""

    @abstractmethod
    def find_by_job(self, job_identity: str, *, user_id: str = "local") -> Application | None:
        """按 (source, source_job_id) 查是否已有投递记录。"""


class MaterialRepository(ABC):
    @abstractmethod
    def save(self, material: MaterialRecord, *, application_id: str) -> MaterialRecord: ...

    @abstractmethod
    def list_by_application(self, application_id: str) -> list[MaterialRecord]: ...


class FavoriteRepository(ABC):
    @abstractmethod
    def add(self, favorite: JobFavorite) -> JobFavorite: ...
    @abstractmethod
    def remove(self, job_identity: str, *, user_id: str = "local") -> bool: ...
    @abstractmethod
    def list_by_user(self, *, user_id: str = "local", limit: int = 50) -> list[JobFavorite]: ...
```

**接口纪律**：

- 只包含当前被调用的方法。**不要**提前加 `delete_all`、`bulk_import`、`search_by_keyword`。
- 返回值一律是领域模型，不是数据库行。
- 异常语义统一（见第 9 节）。

### 5.6 表结构（待负责人确认）

```sql
-- 投递记录
CREATE TABLE applications (
    application_id    CHAR(36)     NOT NULL PRIMARY KEY,
    user_id           VARCHAR(64)  NOT NULL DEFAULT 'local',
    job_source        VARCHAR(64)  NOT NULL,
    job_source_job_id VARCHAR(255) NOT NULL,
    job_title         VARCHAR(255) NOT NULL,
    job_company       VARCHAR(255) NOT NULL,
    job_snapshot_json JSON         NOT NULL,
    status            VARCHAR(32)  NOT NULL,
    source            VARCHAR(32)  NOT NULL,
    resume_confirmed_at DATETIME(6) NULL,
    note              TEXT         NOT NULL,
    created_at        DATETIME(6)  NOT NULL,
    updated_at        DATETIME(6)  NOT NULL,
    UNIQUE KEY uk_application_job (user_id, job_source, job_source_job_id),
    KEY idx_application_status (user_id, status, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- 状态变更事件
CREATE TABLE application_status_events (
    event_id       BIGINT       NOT NULL AUTO_INCREMENT PRIMARY KEY,
    application_id CHAR(36)     NOT NULL,
    from_status    VARCHAR(32)  NULL,
    to_status      VARCHAR(32)  NOT NULL,
    reason         VARCHAR(500) NOT NULL DEFAULT '',
    occurred_at    DATETIME(6)  NOT NULL,
    KEY idx_event_application (application_id, occurred_at),
    CONSTRAINT fk_event_application FOREIGN KEY (application_id)
        REFERENCES applications (application_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- 求职材料
CREATE TABLE materials (
    material_id     CHAR(36)     NOT NULL PRIMARY KEY,
    application_id  CHAR(36)     NOT NULL,
    material_type   VARCHAR(32)  NOT NULL,
    content         MEDIUMTEXT   NOT NULL,
    facts_json      JSON         NOT NULL,
    version         INT          NOT NULL DEFAULT 1,
    confirmed_at    DATETIME(6)  NOT NULL,
    resume_confirmed_at DATETIME(6) NOT NULL,
    created_at      DATETIME(6)  NOT NULL,
    UNIQUE KEY uk_material_version (application_id, material_type, version),
    CONSTRAINT fk_material_application FOREIGN KEY (application_id)
        REFERENCES applications (application_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- 岗位收藏
CREATE TABLE job_favorites (
    user_id           VARCHAR(64)  NOT NULL DEFAULT 'local',
    job_source        VARCHAR(64)  NOT NULL,
    job_source_job_id VARCHAR(255) NOT NULL,
    job_snapshot_json JSON         NOT NULL,
    created_at        DATETIME(6)  NOT NULL,
    PRIMARY KEY (user_id, job_source, job_source_job_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

**说明**：

- 时间统一存 UTC，`DATETIME(6)` 不带时区，由应用层保证写入前转 UTC。
- `utf8mb4_0900_ai_ci` 需 MySQL 8.0+；若环境是 5.7，改用 `utf8mb4_unicode_ci`（需负责人确认）。
- `job_snapshot_json` 存 `JobSnapshot.model_dump_json()`。
- 表结构是**设计草案**，A 必须先提 PR 由负责人确认后才能落地。

### 5.7 服务接口

```python
# career/db/service.py 或 career/materials/application_service.py（待实现）
class ApplicationService:
    def __init__(self, repository: ApplicationRepository): ...

    def create(
        self, job: Job, *, note: str = "", resume_confirmed_at: datetime | None = None
    ) -> Application:
        """创建 draft 记录；同一 (user, job) 已存在时抛 ApplicationDuplicateError。"""

    def submit(self, application_id: str) -> Application:
        """draft → submitted。当前只产生本地模拟记录，不触达外部平台。"""

    def transition(self, application_id: str, to_status: ApplicationStatus, *, reason: str = "") -> Application:
        """通用状态推进，内部校验转换合法性。"""
```

---

## 6. 契约四：招聘邮件事件

**状态**：待实现。**归属**：组员 B（`career/mail/`）。**实现波次**：W1–W3。

### 6.1 设计目标

把只读拉取的邮件，识别为结构化的招聘事件。**不做自动回复、不做自动改期、不做自动建日程**（建日程由负责人 P5 工作流决定）。

### 6.2 邮件读取模型

```python
# career/mail/models.py（待实现）
from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime


class MailFetchStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


class MailMessage(BaseModel):
    """一封已解析的邮件。正文是不可信数据。"""
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(description="邮箱账户标识，不含凭据")
    message_id: str = Field(description="优先用 Message-ID 头；缺失时用 uidvalidity:uid")
    uid: int = Field(ge=1, description="IMAP UID")
    uid_validity: int = Field(ge=1, description="IMAP UIDVALIDITY")
    subject: str = Field(default="")
    sender: str = Field(default="", description="发件人地址；不保存显示名中的敏感信息")
    received_at: AwareDatetime
    body_text: str = Field(default="", description="纯文本正文；已去除 HTML 标签")
    has_attachments: bool = Field(default=False, description="只记录是否有附件，不下载")
    is_read: bool = Field(default=True, description="读取时的已读状态；本模块从不改变它")


class MailFetchResult(BaseModel):
    """一次拉取的结果。四态语义与 JobSearchResult 一致。"""
    model_config = ConfigDict(extra="forbid")

    status: MailFetchStatus
    messages: list[MailMessage] = Field(default_factory=list)
    message: str = Field(default="", description="failed/unavailable 时必须有可读原因")
    next_uid: int | None = Field(default=None, description="下次增量起点；失败时为 None，保留旧位置")


class MailAccountConfig(BaseModel):
    """邮箱连接配置。凭据不在此模型内，由 config.py 的 SecretStr 提供。"""
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1)
    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    use_ssl: bool = True
    mailbox: str = Field(default="INBOX")
```

### 6.3 Provider 接口

```python
# career/mail/provider.py（待实现）
from abc import ABC, abstractmethod


class MailProvider(ABC):
    """只读邮件来源的最小接口。不提供发送、删除、标记已读。"""

    @abstractmethod
    def fetch_since(self, since_uid: int | None, *, limit: int = 50) -> MailFetchResult:
        """拉取 UID > since_uid 的邮件。since_uid=None 表示首次拉取最近 limit 封。"""
```

**实现**：

- `ImapMailProvider`：真实 IMAP，只读（`EXAMINE`）。
- `FakeMailProvider`：测试用，从合成邮件列表返回。

### 6.4 同步服务

```python
# career/mail/sync.py（待实现）
class MailSyncService:
    def __init__(self, provider: MailProvider, repository: MailRepository): ...

    def sync_once(self, account_id: str) -> MailSyncResult:
        """拉取一次增量、去重、落库。幂等：重复调用不产生重复邮件。"""


class MailSyncResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: MailFetchStatus
    fetched: int = Field(ge=0)
    new_messages: int = Field(ge=0)
    duplicates: int = Field(ge=0)
    message: str = Field(default="")
```

### 6.5 招聘事件模型

```python
# career/mail/events.py（待实现）
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime


class MailEventType(StrEnum):
    INTERVIEW = "interview"
    WRITTEN_TEST = "written_test"
    DEADLINE = "deadline"
    RESCHEDULE = "reschedule"
    CANCELLATION = "cancellation"
    UNKNOWN = "unknown"


class MailEventStatus(StrEnum):
    EXTRACTED = "extracted"      # 已识别，字段经证据校验
    NEEDS_REVIEW = "needs_review"  # 有歧义或信息不足，待人工核对
    LINKED = "linked"            # 已关联到投递记录（由负责人工作流设置）


class JobMailEvent(BaseModel):
    """一封邮件识别出的一个招聘事件。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: str = Field(description="UUID 字符串")
    source_message_id: str = Field(description="来源邮件的 MailMessage.message_id")
    event_type: MailEventType
    status: MailEventStatus = MailEventStatus.EXTRACTED

    company: str = Field(default="", description="公司；无法确定时为空")
    position: str = Field(default="", description="岗位；无法确定时为空")
    event_time: AwareDatetime | None = Field(
        default=None, description="面试/笔试时间；带时区。时区未知时为 None 并写入 warnings"
    )
    location: str = Field(default="", description="地点原文；可为线上")
    deadline: AwareDatetime | None = Field(default=None, description="截止时间；带时区")

    evidence: dict[str, str] = Field(
        default_factory=dict,
        description="字段名 → 邮件原文片段；每个非空字段都要有证据",
    )
    warnings: list[str] = Field(
        default_factory=list, description="歧义、时区未知、信息缺失等提示"
    )
    extracted_at: AwareDatetime
```

### 6.6 事件识别服务

```python
# career/mail/event_service.py（待实现）
class MailEventService:
    def __init__(self, *, model=None): ...

    def extract(self, message: MailMessage) -> list[JobMailEvent]:
        """一封邮件可能产生 0..N 个事件。模型只调用一次。"""

    def classify(self, message: MailMessage) -> MailEventType:
        """只做分类，不抽取字段。用于低成本预筛。"""
```

**规则**：

- 一封邮件多个事件（例如同时提到面试和截止）→ 返回多个 `JobMailEvent`。
- 无法判断 → `event_type=UNKNOWN`、`status=NEEDS_REVIEW`，**不丢弃邮件**。
- 任何非空字段必须有 `evidence`，且证据必须是 `message.body_text` 的逐字子串。校验失败的字段清空并写入 `warnings`。
- 时区未知 → `event_time=None`，`warnings` 写"邮件未写明时区，请确认"。
- **不自动创建日程**：`JobMailEvent` 只是事实，是否建日程由负责人 P5 决定。

### 6.7 与 A 的关系

- B 的 `JobMailEvent` 需要关联到 A 的 `Application`。关联字段是 `(company, position)` 的模糊匹配 + 人工确认，**当前不做自动关联**。
- A 不需要 import B 的模块；负责人 P5 负责把两者接起来。

---

## 7. 契约五：日程对象与冲突检测结果

**状态**：待实现。**归属**：组员 B（`career/schedule/`）。**实现波次**：W1。

### 7.1 设计目标

提供**确定性**的时间计算：日程增删改查、冲突检测、空闲区间、候选时段。**不做选择决策、不做动态重规划。**

### 7.2 模型

```python
# career/schedule/models.py（待实现）
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator


class ScheduleKind(StrEnum):
    """日程类型。只列当前真实需要的。"""
    COURSE = "course"          # 课程
    EXAM = "exam"              # 考试/笔试
    INTERVIEW = "interview"    # 面试
    PERSONAL = "personal"      # 个人事务
    OTHER = "other"


class ScheduleFlexibility(StrEnum):
    """可移动性。用于后续决策，本模块只记录不判断。"""
    FIXED = "fixed"            # 不可移动
    NEGOTIABLE = "negotiable"  # 可协商
    PREFERRED = "preferred"    # 偏好时段


class TimeRange(BaseModel):
    """左闭右开区间 [start, end)。"""
    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def _check_order(self):
        if self.start >= self.end:
            raise ValueError("开始时间必须早于结束时间")
        return self


class ScheduleItem(BaseModel):
    """一条日程。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_id: str = Field(description="UUID 字符串")
    title: str = Field(min_length=1, max_length=200)
    kind: ScheduleKind = ScheduleKind.OTHER
    flexibility: ScheduleFlexibility = ScheduleFlexibility.NEGOTIABLE
    time_range: TimeRange
    location: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=1000)
    linked_application_id: str | None = Field(
        default=None, description="关联的投递记录；由负责人工作流设置，本模块不推断"
    )
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ConflictResult(BaseModel):
    """两段日程的冲突。"""
    model_config = ConfigDict(extra="forbid")

    first_item_id: str
    second_item_id: str
    overlap_start: AwareDatetime
    overlap_end: AwareDatetime
    overlap_minutes: int = Field(ge=1)


class FreeSlot(BaseModel):
    """一段空闲时间。"""
    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(ge=1)


class ConflictCheckResult(BaseModel):
    """一次冲突检测的完整结果。"""
    model_config = ConfigDict(extra="forbid")

    has_conflict: bool
    conflicts: list[ConflictResult] = Field(default_factory=list)
    checked_at: AwareDatetime
    buffer_minutes: int = Field(default=0, ge=0, description="判定时使用的缓冲时间")
```

### 7.3 纯函数接口

```python
# career/schedule/conflict.py（待实现）


def detect_conflicts(
    items: list[ScheduleItem], *, buffer_minutes: int = 0
) -> list[ConflictResult]:
    """检测两两冲突。左闭右开；相邻不算冲突；buffer 参与判定。"""


def find_free_slots(
    busy: list[TimeRange],
    window: TimeRange,
    *,
    min_minutes: int = 30,
    buffer_minutes: int = 0,
) -> list[FreeSlot]:
    """在 window 内找长度 ≥ min_minutes 的空闲区间。"""


def suggest_candidate_slots(
    items: list[ScheduleItem],
    window: TimeRange,
    *,
    duration_minutes: int,
    buffer_minutes: int = 0,
    limit: int = 5,
) -> list[FreeSlot]:
    """按时间顺序返回可容纳 duration_minutes 的空闲区间。不做优先级排序。"""
```

**确定性要求**：

- 不读当前时间（由调用方传 `window` 与 `checked_at`）。
- 不调模型。
- 不读数据库。
- 相同输入必然相同输出。
- 时区不一致的输入 → 抛 `ValueError`（不隐式转换）。

### 7.4 服务接口

```python
# career/schedule/service.py（待实现）
class ScheduleService:
    def __init__(self, repository: ScheduleRepository): ...

    def create(self, item: ScheduleItem) -> ScheduleItem: ...
    def update(self, item: ScheduleItem) -> ScheduleItem: ...
    def delete(self, item_id: str) -> bool: ...
    def get(self, item_id: str) -> ScheduleItem | None: ...
    def list_between(self, window: TimeRange) -> list[ScheduleItem]: ...

    def check_conflicts(self, window: TimeRange, *, buffer_minutes: int = 0) -> ConflictCheckResult:
        """检查窗口内所有日程的冲突。"""

    def find_free(
        self, window: TimeRange, *, min_minutes: int = 30, buffer_minutes: int = 0
    ) -> list[FreeSlot]:
        """查询窗口内空闲时间。"""
```

### 7.5 与负责人的边界

| 组员 B 提供 | 负责人 P5 决定 |
|---|---|
| 哪些日程冲突（`ConflictResult`） | 冲突时优先保哪个 |
| 哪些时段空闲（`FreeSlot`） | 选哪个时段、如何解释 |
| 候选时段的**时间事实** | 候选时段的**优先级排序** |
| 日程的 CRUD | 工作流状态机、中断恢复、动态重规划 |

**组员 B 不得**：

- 实现"自动改期"
- 定义日程业务状态机（如 `pending/confirmed/rescheduled`）
- 实现"等待招聘方回复"的等待逻辑
- 决定重规划触发条件

---

## 8. 契约六：Agent 工具调用结果

**状态**：待实现。**归属**：负责人（`career/agent_tools/`）。**实现波次**：W2–W3。

### 8.1 设计目标

把 A/B 的业务服务封装成 Agent 可调用的工具，**工具只做参数转换与调用，不重复实现业务逻辑**。

### 8.2 工具结果模型

```python
# career/agent_tools/models.py（待实现）
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field


class ToolStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    FAILED = "failed"
    DENIED = "denied"        # 需要人工确认但未确认


class ToolResult(BaseModel):
    """所有 Agent 工具的统一返回结构。

    工具不抛异常给模型；失败用 status 表达，便于模型解释与重试。
    """
    model_config = ConfigDict(extra="forbid")

    status: ToolStatus
    summary: str = Field(description="一句话结果摘要，给模型读")
    data: dict = Field(default_factory=dict, description="结构化结果；不同工具不同")
    message: str = Field(default="", description="failed/denied 时的可读原因")
```

### 8.3 工具清单（按依赖，只列当前需要的）

| 工具名 | 依赖 | 状态 |
|---|---|---|
| `search_jobs` | `JobService`（已实现） | 待实现 |
| `match_jobs` | `MatchingService`（负责人） | 待实现 |
| `generate_material` | `MaterialService`（A） | 待实现，依赖 A1 |
| `list_applications` | `ApplicationRepository`（A） | 待实现，依赖 A2 |
| `check_schedule_conflicts` | `ScheduleService`（B） | 待实现，依赖 B3 |
| `find_free_slots` | `ScheduleService`（B） | 待实现，依赖 B3 |
| `list_mail_events` | `MailEventService`（B） | 待实现，依赖 B2 |

**不实现**：`send_email`、`apply_job`、`reschedule_event`、`delete_mail`。这些涉及外部副作用，当前阶段不做。

### 8.4 工具实现纪律

```python
# career/agent_tools/job_tools.py（待实现）
def make_search_jobs_tool(service: JobService):
    """工厂函数绑定服务实例；工具内不 new 服务、不读配置。"""

    @tool
    def search_jobs(keyword: str, cities: list[str], limit: int = 10) -> dict:
        """按关键词与城市查询岗位。只返回摘要，不返回完整 JD。"""
        ...
    return search_jobs
```

要求：

1. **工具只调 service**，不写业务逻辑、不拼 SQL、不直接调模型。
2. 工具参数用 Pydantic 校验（LangChain `@tool` 支持类型注解）。
3. 工具返回 `ToolResult.model_dump()`（dict），不返回 Pydantic 对象。
4. 工具内部捕获 service 异常，转成 `status=FAILED` + 可读 `message`，**不把异常抛给模型**。
5. 涉及外部副作用的工具，必须有 `confirmed: bool = False` 参数，未确认返回 `status=DENIED`。
6. 工具返回的 `data` 要控制体积：不返回完整 JD、不返回完整邮件正文（模型上下文有限）。

### 8.5 与 A/B 的联调

- A 提供 `MaterialService.generate(resume, job, material_type) -> MaterialRecord`。
- B 提供 `ScheduleService.check_conflicts(window, buffer_minutes) -> ConflictCheckResult`。
- 负责人写工具时**只依赖这两个签名**。A/B 改签名必须先改契约。

---

## 9. 契约七：错误与状态语义总表

### 9.1 错误层次

每个模块有自己的错误基类，**不跨模块复用**：

| 模块 | 基类 | 子类 |
|---|---|---|
| 简历（已实现） | `ResumeError(ValueError)` | `ResumeFileError`、`ResumeExtractionError`、`ResumeWorkflowError` |
| 手动导入（已实现） | `ImportNotice(ValueError)` | 由 `ManualJobNotice` 枚举区分 |
| 岗位匹配 | `MatchingError(ValueError)` | `MatchingInputError`、`MatchingGenerationError` |
| 材料（A） | `MaterialError(ValueError)` | `MaterialInputError`、`MaterialGenerationError`、`MaterialConfirmationRequired`、`MaterialValidationError` |
| 持久化（A） | `RepositoryError(Exception)` | `ApplicationDuplicateError`、`ApplicationTransitionError`、`RepositoryUnavailableError` |
| 邮件（B） | `MailError(ValueError)` | `MailAuthError`、`MailFetchError`、`MailParseError` |
| 日程（B） | `ScheduleError(ValueError)` | `ScheduleValidationError`、`ScheduleConflictError` |
| Agent 工具 | 不抛异常 | 统一用 `ToolResult.status` |

### 9.2 四态语义对照

| 场景 | 用枚举表达 | 不用异常 |
|---|---|---|
| 查询成功有结果 | `ok` | — |
| 查询成功无结果 | `empty` | 不用 `None` 混淆 |
| 外部服务失败 | `failed` | 不用空结果伪装 |
| 未配置/不可用 | `unavailable` | 不用 `failed` 混淆 |
| 需要人工确认但未确认 | `denied`（工具层） | 不静默执行 |

**为什么用枚举不用异常**：上层需要区分"没有"和"坏了"，异常只能表达"坏了"。既有 `JobSearchResult` 已确立这个范式。

### 9.3 状态字段总览

| 模型 | 状态字段 | 取值 |
|---|---|---|
| `Job` | `status` / `freshness` | `JobStatus` / `JobFreshness`（已实现） |
| `JobSearchResult` | `status` | `JobSearchStatus`（已实现） |
| `MailFetchResult` | `status` | `MailFetchStatus`（待实现） |
| `MailSyncResult` | `status` | `MailFetchStatus`（待实现） |
| `JobMailEvent` | `status` | `MailEventStatus`（待实现） |
| `Application` | `status` | `ApplicationStatus`（待实现） |
| `MaterialRecord` | 由 `draft`/`confirmed` 表达 | 无独立枚举（沿用简历范式） |
| `ToolResult` | `status` | `ToolStatus`（待实现） |

---

## 10. Mock 与测试替身替换表

**核心原则：前置模块未完成时，用契约中定义的对象造合成实例，不要等。**

| 被依赖的模块 | 未完成时用什么 | 放在哪 | 替换成真实实现的条件 |
|---|---|---|---|
| `ConfirmedResume` | 直接构造合成实例（模型已实现） | 测试文件内 | 无需替换（已实现） |
| `Job` | 直接构造合成实例（模型已实现） | 测试文件内 | 无需替换（已实现） |
| `ManualJobStore` | 直接构造（已实现） | 测试文件内 | 无需替换 |
| `MatchingService` | 构造 `JobMatch` 合成实例 | `tests/test_materials.py` 内 | 负责人 W2 完成后 |
| `MaterialService` | 构造 `MaterialRecord` 合成实例 | `tests/test_api.py`、负责人工具测试 | A1 完成后 |
| `ApplicationRepository` | `MemoryApplicationRepository` | `career/db/memory_repository.py` | 始终可用；MySQL 用环境变量切换 |
| `MailProvider` | `FakeMailProvider` | `career/mail/fake_provider.py` | 始终可用；真实 IMAP 用环境变量切换 |
| `JobMailEvent` | 直接构造合成实例 | 测试文件内 | 无需替换（模型定义后即可构造） |
| `ScheduleService` | 直接用内存 Repository | `career/schedule/repository.py` | 始终可用 |
| `get_chat_model()` | Fake Model（实现 `with_structured_output`） | 测试文件内 | 真实模型测试单独开关 |
| `ToolResult` | 直接构造 | 测试文件内 | 无需替换 |

### 10.1 Fake Model 的最小形态

参考 `tests/test_manual_job.py` 的 `FakeJobModel`：

```python
class FakeMaterialModel:
    """替身：模拟 with_structured_output(...).invoke(...)。"""

    def __init__(self, result=None, *, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.result
```

**替身纪律**：必须能模拟成功、抛异常、返回错误类型三种情况；不得放宽真实实现的校验。

### 10.2 Fake Repository 的最小形态

```python
class MemoryApplicationRepository(ApplicationRepository):
    """内存实现：行为必须与 MySQL 一致（含唯一约束与状态转换校验）。"""

    def __init__(self):
        self._items: dict[str, Application] = {}
        self._events: list[ApplicationStatusEvent] = []
```

**关键**：内存实现要**真的**实现唯一约束与状态转换校验，不能只是 `dict` 存取。否则测试通过而线上失败。

### 10.3 Fake Provider 的最小形态

```python
class FakeMailProvider(MailProvider):
    """从内存列表返回邮件；可模拟失败与空结果。"""

    def __init__(self, messages=None, *, status=MailFetchStatus.OK, error=None):
        ...
```

### 10.4 替换开关一览

| 环境变量 | 作用 | 默认 |
|---|---|---|
| `RUN_RESUME_LIVE_TESTS=1` | 简历真实模型测试（已存在） | 跳过 |
| `RUN_JOB_IMPORT_LIVE_TESTS=1` | 手动导入真实模型测试（已存在） | 跳过 |
| `RUN_MATERIAL_LIVE_TESTS=1` | A1 真实模型测试（待新增） | 跳过 |
| `RUN_MAIL_LIVE_TESTS=1` | B1 真实邮箱测试（待新增） | 跳过 |
| `RUN_MYSQL_TESTS=1` | A2 真实 MySQL 测试（待新增） | 跳过 |

---

## 11. 合成数据规范

### 11.1 标注要求

所有合成数据必须在三个位置标明：

1. **文件头 docstring**：`"""A1 离线测试：全部使用合成简历与合成岗位，不读取真实数据、不联网。"""`
2. **变量命名**：`SYNTHETIC_RESUME`、`SYNTHETIC_JOB`、`SYNTHETIC_MAIL`
3. **数据本身**：公司名带"合成"，邮箱域名用 `example.invalid`

### 11.2 命名约定

| 类型 | 约定 | 示例 |
|---|---|---|
| 公司 | `青禾合成…` / `云杉合成…` | `青禾合成制造有限公司` |
| 学校 | `青禾理工大学` / `云杉大学` | （沿用 P2-01 合成简历） |
| 人名 | `林知夏` / `周予安` | （沿用 P2-01） |
| 邮箱域名 | `example.invalid` | `hr@qinghe-synthetic.example.invalid` |
| URL | `https://jobs.example.invalid/...` | 保证不可达 |
| 岗位 ID | `synthetic-<模块>-<序号>` | `synthetic-a1-1` |

### 11.3 示例：合成简历与岗位

```python
# tests/test_materials.py（待实现）
"""A1 离线测试：全部使用合成简历与合成岗位，不读取真实数据、不联网。"""

SYNTHETIC_RESUME = ConfirmedResume(
    profile=ResumeProfile(
        name=EvidenceFact(value="林知夏", evidence="林知夏"),
        school=EvidenceFact(value="青禾理工大学", evidence="青禾理工大学"),
        major=EvidenceFact(value="计算机科学与技术", evidence="计算机科学与技术"),
        grade=EvidenceFact(value="大三", evidence="大三"),
        skills=[Skill(name="Python", evidence="Python")],
    ),
    preferences=JobPreferences(target_cities=["杭州"], target_roles=["后端开发"]),
    confirmed_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
)

SYNTHETIC_JOB = Job(
    source="job_radar",
    source_job_id="synthetic-a1-1",
    title="后端开发实习生",
    company="青禾合成制造有限公司",
    cities=["杭州"],
    recruit_types=[RecruitType.INTERN],
    description="参与合成业务系统的后端开发。",
    requirements="熟悉 Python；每周到岗 4 天。",
)
```

### 11.4 禁止

- 不得使用真实简历、真实 JD、真实邮件、真实公司名。
- 不得从 `.runtime/`、`data/private/` 读取数据构造测试。
- 不得在测试中打印完整合成数据到日志（保持日志可读）。
- 不得让合成数据通过 `ManualJobStore` 或真实数据库（保持测试隔离）。

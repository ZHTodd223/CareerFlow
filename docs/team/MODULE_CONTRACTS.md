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
| 岗位匹配结果 `JobMatch` / `MatchBatch` | 负责人 | 负责人 | 已实现（L1） |
| 单岗位 AI 解释 `JobMatchExplanation` | 负责人 | 负责人 | 已实现（L2） |
| 个性化材料 `MaterialRecord` 等 | 负责人定契约，组员 A 实现 | 组员 A | 待实现 |
| 投递记录 `Application` | 负责人定契约，组员 A 实现 | 组员 A | 待实现 |
| 招聘邮件事件 `JobMailEvent` | 负责人定契约，组员 B 实现 | 组员 B | 待实现 |
| 日程 `ScheduleItem` / `ConflictResult` | 负责人定契约，组员 B 实现 | 组员 B | 待实现 |
| Agent 工具结果 `ToolResult` | 负责人 | 负责人 | 已实现（L3-A） |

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

**状态**：L1 确定性判定与 L2 单岗位 AI 解释均已实现（`career/matching/`）。**归属**：负责人。**实现波次**：W1–W2。

### 3.1 设计目标

把「已确认简历 + 岗位」变成「可解释的匹配结果」：哪些**招聘方硬性资格条件**满足、哪些不满足、哪些无法判断，并给出可追溯的理由。**不做投递、不做材料生成。**

### 3.2 两类条件必须分开：用户偏好 ≠ 招聘方资格

这是本契约最重要的一条区分，**混用会造成虚假的"不符合"**：

| 类别 | 含义 | 判定方式 | 举例 |
|---|---|---|---|
| **招聘方硬性资格**（`CriterionKind`） | 岗位明确要求的客观门槛 | 程序按岗位字段与简历事实比对，三态判定 | 学历要求"本科及以上"、届次"2027 届"、岗位截止日期已过 |
| **用户求职偏好** | 用户自己的筛选意愿 | 只作为**筛选项**，不产生 `fail` | 意向城市"杭州"、目标岗位"后端开发" |

具体规则：

- **`CITY` 属于偏好，不是资格。** 岗位在成都、用户意向杭州，只表示"不在意向城市"，**不能判定为 `FAIL`**。该维度的 `verdict` 用 `UNKNOWN` 或直接不产生 `CriterionResult`，并在 `preferences_mismatch` 中单独记录。
- **目标岗位（`preferences.target_roles`）同理**：岗位标题与目标岗位不一致不是"不符合资格"，只是不匹配用户意愿。
- 真正的硬性资格来自岗位侧的明确要求：`Job.degree_min`、`Job.grad_year`、`Job.deadline`、`Job.recruit_types`。
- 招聘类型（`RECRUIT_TYPE`）介于两者之间：它既是招聘方标注的类型，也是用户想找的类型。**只有岗位侧明确标注且与用户明确排除的类型冲突时才算 `FAIL`**；用户未表达偏好时按 `PASS`/`UNKNOWN` 处理，不算 `FAIL`。

### 3.3 模型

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
    """招聘方硬性资格维度。只列出岗位侧能提供依据的。"""
    STATUS = "status"                  # 来源状态（Job.status 为 closed/expired）
    RECRUIT_TYPE = "recruit_type"      # 招聘类型（岗位明确标注 vs 用户明确排除）
    DEGREE = "degree"                  # 最低学历（Job.degree_min）
    GRAD_YEAR = "grad_year"            # 毕业届次（Job.grad_year）
    DEADLINE = "deadline"              # 岗位标注的截止日期


class PreferenceKind(StrEnum):
    """用户求职偏好维度。不产生 fail，只用于筛选与提示。"""
    CITY = "city"                      # 意向城市（JobPreferences.target_cities）
    TARGET_ROLE = "target_role"        # 目标岗位（JobPreferences.target_roles）


class CriterionResult(BaseModel):
    """一条招聘方硬性资格的判定，必须能回指依据。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: CriterionKind
    verdict: MatchVerdict
    requirement: str = Field(default="", description="岗位侧的要求原文或结构化值")
    candidate: str = Field(default="", description="简历侧的事实值；缺失时为空")
    reason: str = Field(default="", description="面向用户的简短解释")


class PreferenceMismatch(BaseModel):
    """用户偏好与岗位不一致。是筛选信息，不是资格不符。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: PreferenceKind
    preference: str = Field(description="用户的偏好值，例如 杭州")
    actual: str = Field(description="岗位的实际值，例如 成都")


class JobMatch(BaseModel):
    """一个岗位的匹配结果。不含材料、不含投递状态。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job: Job
    criteria: list[CriterionResult] = Field(default_factory=list)
    hard_pass: bool = Field(
        description=(
            "仅表示未发现明确不符合的硬性资格（没有 verdict=fail 的 criterion）。"
            "不代表已确认满足全部招聘要求；unknown 项可能是不满足但信息不足。"
        )
    )
    preference_mismatches: list[PreferenceMismatch] = Field(
        default_factory=list,
        description="用户偏好不一致项；不影响 hard_pass",
    )
    explanation: str = Field(
        default="",
        description=(
            "兼容字段，当前恒为空字符串。L2 的 AI 分析放在独立的 "
            "JobMatchExplanation.analysis，不写回这里"
        ),
    )
    gaps: list[str] = Field(
        default_factory=list,
        description=(
            "面向用户的差距与待核实项。前缀区分来源："
            "[明确不符合] 来自 fail、[待确认] 来自 unknown、"
            "[数据时效] 来自 freshness 为 stale/not_seen 的独立提示"
        ),
    )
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

### 3.4 服务接口

```python
# career/matching/service.py
class MatchingService:
    def __init__(self): ...                  # 确定性判定，不接收 model

    def match(
        self,
        resume: ConfirmedResume,
        jobs: list[Job],
        *,
        as_of: date,                          # 必填：截止判定的参照日
        max_candidates: int = 50,
    ) -> MatchBatch:
        """对岗位做硬条件筛选。不调用模型、不生成材料、不写数据库。"""

    def match_one(self, resume: ConfirmedResume, job: Job, *, as_of: date) -> JobMatch:
        """单个岗位的匹配结果。"""
```

**`MatchingService` 不接收 `model` 参数**（与本文早期草案不同，已按 L2 实施调整）：批量筛选是纯确定性路径，"不隐式调用模型"是硬要求。模型解释走下面的独立入口，两者不共用状态。

**约定**：

- `criteria` 的顺序固定为 `STATUS`、`RECRUIT_TYPE`、`DEGREE`、`GRAD_YEAR`、`DEADLINE`，只包含能判断的维度。**`CITY` 不在 `criteria` 中**，它走 `preference_mismatches`。
- **`as_of` 必须由调用方显式传入**，不默认 `date.today()`。截止判定依赖参照日；用当前日期会让同一批输入在跨日时给出不同结果，测试也无法复现。
- `hard_pass` 只由 `criteria` 决定，**不受 `explanation` 影响**。模型不能说"其实可以"就翻转 `fail`。
- `hard_pass=True` 的语义是"没有发现明确的资格不符"，**不是"确认满足全部招聘要求"**。界面文案必须体现这一点，不能写成"完全匹配"。
- **信息不足一律 `UNKNOWN`**：岗位未写 `degree_min`、简历未写学历/届次时，不得推断为 `PASS` 或 `FAIL`。
- `explanation` 只能解释，不能引入简历/岗位中不存在的事实，也不能覆盖确定性判定。L1 阶段恒为空字符串。
- 空岗位列表返回 `MatchBatch(matches=[], total_candidates=0)`，不抛异常。
- 输出顺序等于输入去重后的顺序，**不排序、不打分**。

**L1 的实现限制（如实记录，不是遗漏）**：`ConfirmedResume` 目前没有学历、毕业届次与招聘类型偏好字段，因此 `DEGREE`、`GRAD_YEAR`、`RECRUIT_TYPE` 三个维度在 L1 只能产出 `UNKNOWN`，`reason` 中会明确写出缺什么。真正能产出 `PASS`/`FAIL` 的是 `STATUS` 与 `DEADLINE`。补齐简历字段需要改公共模型与 P2-01 的既有测试，不在 L1 范围内。

### 3.8 L2：单岗位 AI 解释

**位置**：`career/matching/explanation_*.py`、`prompts/matching_explanation.txt`。

模型只做分析与解释，**不修改任何确定性判定**。它与 `MatchingService` 是两个入口，不共用状态：

```python
# career/matching/explanation_service.py
class MatchExplanationService:
    def __init__(self, *, model=None): ...   # model 供 Fake Model 注入

    def explain(
        self,
        resume: ConfirmedResume,     # 当前已确认画像
        job: Job,                    # 当前岗位
        *,
        as_of: date,                 # 必填：本次重新判定的参照日
        consented: bool = False,     # 严格 is not True 才算未授权
    ) -> JobMatchExplanation: ...
```

**为什么入参是 `resume + job + as_of` 而不是一个旧的 `JobMatch`**：`JobMatch` 没有保存画像版本，`job_identity` 相同也不代表岗位正文没被改写。直接复用旧结果会把旧判定挂到新画像上。因此每次解释都用**当前输入重新执行一次 `match_one`**，把新结果放进 `JobMatchExplanation.match`，再基于同一份输入做模型分析。不引入版本管理框架，只用两个字段绑定版本：`resume_confirmed_at`（画像版本）与 `job_fingerprint`（岗位内容指纹，覆盖标题/公司/城市/招聘类型/职责/要求/学历/届次/截止/状态，**不含** `observed_at` 与 `freshness`）。

**快照保护**：`JobMatchExplanation` 在校验器中把 `match` **深拷贝**一份。Pydantic 默认不复制传入的模型实例，若继续持有调用方那个 `Job` 对象，调用方之后修改岗位字段会悄悄改写已产出的旧分析（含 `hard_pass` 与 `gaps`）。深拷贝让"旧结果"真正是快照。

**两个有效性判断必须分开**（`explanation_models.py`）：

| 函数 | 判断范围 | 用途 |
|---|---|---|
| `is_analysis_current(explanation, resume=, job=)` | 画像确认时间 + 岗位身份 + 岗位内容指纹 | AI 语义分析本身是否仍对应当前输入 |
| `is_explanation_current(explanation, resume=, job=, as_of=)` | 上述三项 + `as_of` + 数据时效 | 整份结果（含其中的 L1 判定快照）能否直接展示 |

`is_explanation_current` 采用**最保守的失效口径**，五项任一变化即返回 `False`：

- `as_of` 变化 —— **跨越截止日期时必须失效**：旧快照的 `hard_pass` 是按旧参照日算出的，继续展示会给出"仍可投递"的假象；
- 数据时效（`Job.freshness`）变化 —— 旧快照的 `gaps` 带有当时的 `[数据时效]` 提示，时效变化后继续展示就是过时的确定性提示。

失效后由调用方重新调用 `explain`（或重新执行 `match_one`），不引入缓存、持久化或版本管理框架。`as_of` 与时效**不**进入岗位内容指纹，因此它们的变化只让整份结果失效，不会让模型分析本身"看起来像换了岗位"。

**模型输出结构 `MatchAnalysis`**（`explanation_models.py`）：

```python
class MatchAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str                                     # 1–600 字
    match_points: list[MatchPoint]                   # 最多 8 条
    gaps: list[SkillGap]                             # 最多 8 条
    advice: list[PreparationAdvice]                  # 最多 6 条
```

`MatchPoint.evidence` / `SkillGap.evidence` 是 `list[EvidenceRef]`（`source`、`field`、`quote`）。**结构中没有任何 `verdict`、`hard_pass`、`score`、`criteria` 字段**，模型若输出这些键，`extra="forbid"` 让整次分析判为 `failed`。

`GapKind` 只有 `no_evidence`（简历未体现）与 `needs_verification`（需核实）两个取值，**从类型层面取消"明确不会某技能"的表达**。

**四态结果 `JobMatchExplanation.status`**：

| 取值 | 含义 | 是否带 `analysis` |
|---|---|---|
| `not_requested` | 未进行 AI 分析：岗位存在明确 `FAIL`，按策略不调用模型 | 否 |
| `ok` | 本次分析通过结构与事实依据校验，`issues` 为空 | 是 |
| `needs_review` | 分析可用，但有内容被剔除或需人工核对，`issues` 非空 | 是 |
| `failed` | 模型调用失败、输出非法，或全部条目未通过校验 | 否 |

`ok` **只**表示本次 AI 分析通过了当前程序的结构与证据校验，**不**代表岗位完全匹配、也不代表简历事实全部真实。L1 的 `UNKNOWN` 与 `[数据时效]` 提示不改变该状态。

**事实依据校验（`explanation_validation.py`）**：

| 规则 | 不通过时 |
|---|---|
| `field` 必须在允许集合内（`resume.skills`/`resume.projects`/`resume.work_experience_years`/`job.title`/`job.company`/`job.cities`/`job.description`/`job.requirements`） | 剔除该条 + issue |
| `source` 必须与 `field` 前缀同源 | 剔除 + issue |
| `quote` 非空，且是对应字段**送入提示词的同一段文本**的逐字子串 | 剔除 + issue |
| 匹配点必须有简历侧与岗位侧依据；`skill` 类必须含 `resume.skills`，`project` 类必须含 `resume.projects` | 剔除 + issue |
| `subject` 必须逐字匹配已确认画像中的技能名或项目名 | 剔除 + issue |
| **技能关联**：`skill` 类匹配点的简历证据必须提到该技能名 | 剔除 + issue |
| **项目关联**：`project` 类匹配点的简历证据必须落在该项目**自己的**文本块内（不是别的项目里同样出现过的原文） | 剔除 + issue |
| **差距关联**：`SkillGap` 至少有一条岗位证据提到该技能名 | 剔除 + issue |
| `no_evidence`：必须有岗位依据、**不得**有简历依据，且该技能在简历文本中检索不到 | 剔除 + issue |
| `needs_verification`：必须同时有简历与岗位依据，且该技能在简历文本中能检索到 | 剔除 + issue |
| 建议必须指向一条**通过校验**的差距，指向不存在的差距时整条删除（不是清空 `related_gap` 保留） | 剔除 + issue |
| 发生任何剔除时，模型原始 `summary` 不再采用，改由程序按通过条目数量重建 | — |
| 没有任何可核对条目 | `status=failed` |

**证据关联性校验的边界**：上面三条"关联"规则解决的是"证据真实但与该技能/项目无关"这一类问题——真实存在却讲的是别的内容，逐字校验发现不了。判定方式是最保守的字符串核对：ASCII 按词边界、中文按去空白子串，只在**已校验通过的引用**范围内比对，**不做**语义理解、不做同义词或缩写展开、不额外调用模型。因此它仍可能误判：把"Spring Boot"与"SpringBoot"当作不同技能，或把一句话里顺带提到的技能名当作相关依据。无法确认关联时一律剔除，宁可少报也不虚报。

**能力边界**：逐字校验只能证明"这段文字在给定字段里出现过"，**不能**保证结论正确，也不能消除曲解、遗漏或把"了解"说成"精通"。`claim`、`summary`、`note`、`advice` 是自由文本，仍可能存在曲解或虚构，只能靠提示词约束 + 界面标注"AI 生成分析，请核对"。**不宣称能完全消除模型幻觉。**

**外发最小化**：只发 `skills[].name`、`projects[].{name,description,tech_stack}`、`work_experience_years.value`、`title`、`company`、`cities`、`description`、`requirements`。姓名、学校、专业、年级、意向城市/岗位、`user_fields`、所有链接、`status`、`freshness`、`degree_min`、`grad_year`、`recruit_types` 与**全部判定结果**都不外发。判定结果不外发是有意的：模型看不到判定，就无从推翻判定。

**调用纪律**：业务层只调用模型一次，不重试、不二次审查、不遍历候选列表；存在明确 `FAIL` 的岗位在授权检查之前就返回 `not_requested`，既不建客户端也不发请求。

### 3.5 时间与状态的三个不同概念

这三个字段经常被混为一谈，**判定时必须分开**：

| 概念 | 字段 | 含义 | 能否推出"不能投" |
|---|---|---|---|
| **截止时间** | `Job.deadline` | 招聘方标注的报名截止日期 | 已过 → `DEADLINE` 判 `FAIL`（明确不符合） |
| **招聘状态** | `Job.status` | 来源是否标记关闭/过期 | `closed`/`expired` → `STATUS` 判 `FAIL`；`listed` **不等于**仍在招 |
| **数据时效** | `Job.observed_at` / `Job.freshness` | 这条记录最近一次被观测到的时间 | **不能**。`stale`/`not_seen` 只说明数据旧，不说明岗位已关 |

规则：

- `freshness=stale` 或 `not_seen` **不得**判 `FAIL`，也**不得**进入 `criteria`（因此不影响 `hard_pass`），只能在 `gaps` 中追加一条以 `[数据时效]` 开头的独立待核实提示。该提示只要求用户核实，**不得**表述为"岗位已关闭"或"已过期"。

**城市与岗位名称的匹配口径（两者必须分开）**：

| 维度 | 口径 | 已知局限 |
|---|---|---|
| `CITY` | 去掉全部空白，再去掉明确的行政区划后缀（当前只有"市"），然后**精确相等** | 不做简称还原（"杭"≠"杭州"）、不做行政区划推断（"杭州西湖区"≠"杭州"）、不建行政区划库 |
| `TARGET_ROLE` | 去掉全部空白后**字面精确相等** | 无法识别"后端开发"与"Java 后端开发实习生"这类包含关系，也无法识别同义词与中英文差异，会偏保守地报出不符 |

两者都**不使用双向子串匹配**：子串包含会把"杭"误判成"杭州"，把"京"误判成"北京"。城市匹配做有限的写法规范化，岗位名称暂时只做字面匹配并如实标注局限，需要更宽松的匹配时应由调用方先把目标岗位写成与岗位名称一致的说法。
- `deadline` 为空 **不得**推断为"长期有效"或"已过期"，按 `UNKNOWN` 处理。
- 没有 `deadline` 且 `status=unknown` 时，`DEADLINE` 维度不产生 `CriterionResult`（无从判断），而不是伪造一个 `PASS`。
- `status=listed` 或 `unknown` 时，`STATUS` 维度同样**不产生** `CriterionResult`。`listed` 只表示来源没标关闭，不能当作"确认可投"。

**为什么 `STATUS` 必须是独立的 `CriterionKind`**：`Job.status` 是招聘方侧最明确的不符合依据之一（岗位已关闭），如果不进 `criteria`，`hard_pass` 就会漏掉它，用户会看到一个"硬条件通过"的已关闭岗位。它与 `DEADLINE` 分开是因为二者成因不同：一个是来源主动关闭，一个是自然到期，用户需要分别理解。

### 3.6 不做评分

**不引入匹配分数、权重、排序分。** 理由：

- 分数需要可辩护的权重，当前没有数据支撑，任意权重会制造虚假精确感。
- 用户真正需要的是"哪些明确不符合、哪些不确定"，而不是一个 0–100 的数字。
- 排序需求由用户偏好筛选 + 发布时间解决，不需要综合评分。

如果将来确有排序需求，应先有真实使用数据再设计，不在本轮预留字段。

### 3.7 与 A/B 的关系

- **不依赖 A/B**。输入是已实现的 `ConfirmedResume` 与 `Job`。
- A 的材料生成可以接收 `JobMatch` 作为可选输入（用于"针对差距写材料"），但**必须能只靠 `ConfirmedResume + Job` 工作**，不能把 `JobMatch` 变成硬依赖。

---

## 4. 契约二：个性化求职材料

**状态**：待实现。**归属**：组员 A（`career/materials/`）。**实现波次**：W1。

### 4.1 设计目标

基于**已确认简历**与**岗位**生成六类材料草稿，用户修改并确认后形成快照。**所有关于用户的事实必须有可核对的依据，或由用户明确补充并确认。**

两条不可让步的底线：

1. **外发授权在服务层检查。** 把简历、个人信息发送给外部模型前必须获得明确授权；`generate` 用 `consented is True` 在服务层判定，**不能只依赖页面按钮禁用**。这与既有 `ManualJobService.extract(record, consented=True)` 的做法一致。
2. **证据校验不是幻觉防火墙。** 逐字证据只能证明"这句话在简历里出现过"，**不能保证模型没有编造、曲解或漏抽**。材料最终必须经用户阅读核对才能确认；契约中的校验只是把"无依据的断言"显式暴露出来，不是自动放行。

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

### 4.3 事实依据的两种合法来源

材料中的事实断言只有两种合法来源，**必须能被区分**：

| 来源 | 判定方式 | 含义 |
|---|---|---|
| **简历原文证据** | `MaterialFact.evidence` 非空，且逐字存在于 `ConfirmedResume` 对应字段的 `evidence` 中 | 简历里写过，可核对 |
| **用户补充并确认** | `MaterialFact.user_supplied=True`，且该字段路径出现在 `ConfirmedResume.user_fields` 中 | 简历没写，用户自己填的 |

`ConfirmedResume` 已实现这一机制，**直接复用，不重新设计简历模型**：

- `user_fields: set[str]`（`career/schemas.py:121`）记录用户手工填写/修改过的字段路径。
- 用户填写时 `EvidenceFact.evidence` 为空字符串（`career/resume_service.py:592` 只构造 `EvidenceFact(value=value)`），因此"无证据"与"用户提供"是同一件事的两面。

**`user_fields` 的真实路径与粒度（照抄源码，不要臆造）**：

| 路径 | 粒度 | 来源 |
|---|---|---|
| `profile.name`、`profile.school`、`profile.major`、`profile.grade`、`profile.work_experience_years` | **单字段级** | `resume_service.py:593` |
| `profile.skills` | **整个列表级** | `resume_service.py:607` |
| `profile.projects` | **整个列表级** | `resume_service.py:615` |
| `preferences.target_roles`、`preferences.target_cities`、`preferences.availability` | **整个列表/字段级** | `resume_service.py:633` |

**粒度限制必须在实现中如实处理**：`user_fields` 只标记"用户改过技能列表"，**不区分列表里哪一条是用户加的**。因此：

- 对单字段级路径（如 `profile.school`）：`evidence == ""` 且 `profile.school ∈ user_fields` → 可判 `user_supplied=True`。
- 对列表级路径（如 `profile.skills`）：**不能**仅凭 `profile.skills ∈ user_fields` 就放行任意一条技能。必须额外核对这条 `statement` 的取值确实出现在 `resume.profile.skills` 的当前项中（`Skill.name`），否则仍判无依据。

这条限制是既有模型的真实粒度决定的，**不通过新增简历字段来解决**（那会改动公共模型）。材料侧承担这个判断成本。

**推论**：`evidence` 为空 **且** 无法通过上述规则确认是用户提供的断言，既不是简历原文、也不是用户确认过的事实 —— 它就是无依据断言，必须进 `unsupported_claims`。

**判定从严**：无法确定来源时，归入 `unsupported_claims`（阻止确认），而不是放行。误拦一条可以靠用户修改通过，误放一条会写进最终材料。

### 4.4 模型

```python
# career/materials/models.py（待实现）
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime


class MaterialFact(BaseModel):
    """材料中的一条事实断言及其依据。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(description="材料中的一句话")
    resume_field: str = Field(
        default="",
        description=(
            "该断言对应的 ConfirmedResume 字段路径，例如 profile.school、"
            "profile.skills、preferences.target_cities；无法定位时为空字符串"
        ),
    )
    evidence: str = Field(
        default="",
        description=(
            "简历原文片段，必须是 ConfirmedResume 中对应字段 evidence 的逐字子串；"
            "用户补充的事实为空字符串"
        ),
    )
    user_supplied: bool = Field(
        default=False,
        description="True 表示该事实来自用户填写并已在简历确认时确认，不是模型从原文抽取",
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
        description="正文中涉及用户事实的断言；每条都要有简历证据或用户确认标记",
    )
    unsupported_claims: list[MaterialFact] = Field(
        default_factory=list,
        description="校验发现的无依据断言；保留在草稿中供用户修改，非空时禁止确认",
    )
    resume_confirmed_at: AwareDatetime = Field(
        description="生成本草稿时使用的简历确认时间；用于判断材料是否基于过期简历"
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
        description="继承自确认时的草稿；简历重新确认后此材料视为过期"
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

**为什么 `resume_confirmed_at` 放在 `MaterialDraft` 上**：草稿本身就依赖某一次简历确认，`confirm` 直接继承草稿的值，不重新读取简历。这样"生成用哪一版简历"在草稿阶段就固化，不会因中途简历重新确认而悄悄改变。`ConfirmedMaterial` 保留同名副本，用于事后核对。

**为什么 `unsupported_claims` 是 `list[MaterialFact]` 而不是 `list[str]`**：需要保留 `statement` 与 `resume_field` 才能让用户知道"哪句话缺依据、本该对应哪个字段"，也才能在用户修改后重新核验（见 4.5）。

### 4.5 服务接口

```python
# career/materials/service.py（待实现）
class MaterialService:
    def __init__(self, *, model=None): ...

    def generate(
        self,
        resume: ConfirmedResume,
        job: Job,
        material_type: MaterialType,
        *,
        consented: bool = False,
    ) -> MaterialRecord:
        """生成一次草稿。模型只调用一次。

        consented 必须是严格 True：False/None/非布尔值一律抛 MaterialConsentRequired，
        且不创建模型客户端、不发起请求。页面禁用按钮只是体验，不是授权边界。
        """

    def update_draft(
        self,
        record: MaterialRecord,
        content: str,
        *,
        resume: ConfirmedResume,
    ) -> MaterialRecord:
        """保存用户修改，并用 resume 重新核验受影响的事实。

        修改后不能沿用旧的 unsupported_claims 判定：必须对改动涉及的断言
        重新校验，未通过的新断言进入 unsupported_claims，已修复的移出。
        内容变化使 confirmed 失效并 revision+1。
        """

    def confirm(
        self,
        record: MaterialRecord,
        *,
        acknowledged: bool = False,
    ) -> MaterialRecord:
        """acknowledged is True 且草稿无未处理 unsupported_claims 时才生成快照。

        存在 unsupported_claims 时抛 MaterialUnresolvedClaims；
        resume_confirmed_at 直接继承草稿，不重新读取简历。
        """
```

**`update_draft` 为什么需要 `resume` 参数**：重新核验必须能访问简历原文与 `user_fields`。如果只传 `content`，服务无法判断"用户改完的这句话现在有没有依据"，只能清空 `unsupported_claims` 假装通过 —— 这正是要禁止的绕过路径。

**重新核验的范围（不是全量重跑模型）**：

1. 对比新旧 `content`，定位被修改的断言：`MaterialFact.statement` 不再出现在新 `content` 中的视为删除；新出现且未匹配旧断言的视为新增或修改。
2. 对新增/修改的断言重新执行 4.3 的依据判定。
3. 未受影响的断言保留原判定，不重复消耗模型调用。
4. `unsupported_claims` 完全由本次核验结果重建，**不接受调用方传入**（与 `ManualJobService.update_draft` 不采信外部 `evidence` 的做法一致）。

**错误类型**（定义在 `career/materials/models.py` 或 `errors.py`）：

```python
class MaterialError(ValueError):
    """材料流程可向用户说明的错误基类。"""

class MaterialInputError(MaterialError):
    """输入不足：简历未确认、岗位缺 title/company、材料类型未知。"""

class MaterialConsentRequired(MaterialError):
    """未获得向外部模型发送简历/个人信息的明确授权。"""

class MaterialGenerationError(MaterialError):
    """模型调用失败或输出不符合约定结构。"""

class MaterialConfirmationRequired(MaterialError):
    """未显式确认。"""

class MaterialUnresolvedClaims(MaterialError):
    """草稿仍存在无依据的事实断言，不允许确认。"""

class MaterialValidationError(MaterialError):
    """草稿内容不合法（例如 content 为空、超长）。"""
```

### 4.6 校验能做什么、不能做什么

**能做**：

- 判断一段 `evidence` 是否逐字出现在简历对应字段中。
- 区分"简历原文""用户确认补充""无依据"三种情况。
- 把无依据断言从 `facts` 移到 `unsupported_claims`，并阻止确认。
- 阻止用户通过清空 `unsupported_claims` 绕过校验（重建而非接受传入）。

**不能做**：

- 不能保证模型没有编造简历里没写但听起来合理的内容 —— 只要伪造的 `evidence` 恰好是原文片段，逐字校验就会通过。
- 不能保证模型正确理解原文（把"了解 Python"写成"精通 Python"仍可能通过字符串校验）。
- 不能保证模型没有漏掉简历里实际存在的事实。
- 不能判断简历本身是否真实。

因此：**确认材料前的用户核对不可省略**。`confirm` 必须有 `acknowledged is True`，界面必须展示 `facts` 的 `evidence` 与全部 `unsupported_claims`，让用户能逐条对照。这与既有 `ConfirmedResume` / `ConfirmedImportJob` 的"证据 + 显式确认"范式一致。

### 4.7 与既有代码的关系

| 复用 | 方式 |
|---|---|
| `get_chat_model()` | `MaterialService(model=None)` 时惰性调用；`consented is not True` 时不调用 |
| `ConfirmedResume` | 唯一允许的简历输入 |
| `ConfirmedResume.user_fields` | 判定"用户补充并确认"的依据，**不新建简历模型** |
| `Job` | 唯一允许的岗位输入 |
| `prompts/` 目录约定 | 提示词放 `prompts/materials/<type>.txt` |
| 证据校验思想 | 参考 `career/resume_service.validate_extraction`，但**不复用其函数**（那是简历专用） |

**禁止**：

- 不得 import `career.resume_service` 的私有函数。
- 不得修改 `career/schemas.py`。
- 不得在 `career/materials/` 里定义新的简历模型或新的 `user_fields` 机制。

### 4.8 与 A2/A3 的关系

- A2 持久化时，`MaterialRecord` 需要 `application_id` 或 `material_id` 作为主键。**这由 A2 的契约三决定**，不在本契约里加字段。
- A2 的 `materials` 表需要存 `resume_confirmed_at`，用于判断历史材料是否基于过期简历（见 5.6）。
- A3 的 API 输出模型从 `MaterialRecord` 转换。`unsupported_claims` **必须输出**（不能隐藏），否则前端无法提示用户；内部路径字段可以裁剪。
- A3 的生成接口必须要求请求体显式携带授权字段，并在 service 层透传为 `consented=True`。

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
- **L4-C 起**：`draft → submitted` 的正式路径只有“选择当前投递的已确认材料 → 创建绑定材料 ID/版本/确认快照指纹的审批任务 → 人工批准 → 事务提交”。
  Streamlit 页面不再提供直接 draft→submitted 按钮；FastAPI `PATCH /api/applications/{id}/status` 对 draft→submitted 返回 409 `application_approval_required`；
  其他合法转换保持原行为。`ApplicationService.transition` 的通用状态机能力保留给内部/测试，不作为页面/API 绕过正式审批的入口。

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

### 5.8 L4-C 正式模拟投递审批与事务（已实现）

**位置**：`career/workflows/state.py`、`career/workflows/binding.py`、`career/workflows/fingerprint.py`、
`career/workflows/application_approval.py`、`career/db/approval_repository.py`、`career/db/approval_schema.sql`。

- **任务绑定**：`ApprovalTask` 在原有 `task_id/application_id/material_version/action` 上增加 `material_id` 与 `material_fingerprint`；
  `ApprovalTaskRecord` 持久化 `decision/created_at/decided_at`。`material_fingerprint` 是 `ConfirmedMaterial` 全字段规范化 JSON 的 SHA-256，
  不只用版本数字；同版本号的不同材料、被修改/取消确认/替换/删除的材料都不能复用旧审批。
  仅允许选择属于当前投递、岗位 identity 一致且已人工确认的材料；创建审批任务时应用状态必须为 `draft`，动作只支持 `submit_application`。
- **表结构**（独立脚本 `career/db/approval_schema.sql`，重复执行安全、非破坏性、不修改 A2 表，部署时在 `schema.sql` 之后手工执行一次）：
  `application_approval_tasks`（`task_id` PK，绑定 application/material/version/fingerprint/action，`decision` nullable 仅 approved/rejected，索引 application+created_at）；
  `application_approval_receipts`（`task_id` PK + FK→task，`UNIQUE KEY uk_approval_receipt_application (application_id)`，保存 material 绑定/version/fingerprint、
  `channel='simulated'`、submitted_at、message；CHECK channel 只能 simulated）。不删除/清空 A2 数据，应用不自动执行 DDL。
- **内存/MySQL 同一套语义**：`MemoryApprovalStore` 复用 I2 的同一个 `MemoryDatabase`（applications/materials/status_events 及同库审批容器）；
  `MySQLApprovalStore` 复用 A2 `MySQLDatabase` 与 `config.Settings`；`BusinessServices.approvals` 由 `build_business_services()` 装配，
  LangGraph 检查点继续走独立 SQLite `sqlite_checkpointer`，不在 MySQL 事务内。
- **首次决定**：`claim_decision` 在行锁/内存锁内只对 `decision IS NULL` 写入，先到决定生效；后续批准/拒绝请求只能沿用首次决定，不能覆盖。
- **原子执行边界**：`save_receipt` 在一个 MySQL 事务中：锁任务并核对批准决定/动作/绑定 → 锁投递与材料并重新校验归属、确认快照、版本、指纹 →
  用 `ALLOWED_TRANSITIONS` 确认 draft→submitted → 更新 application 状态 → 插入一条 `application_status_events` → 插入唯一 simulated receipt。
  任一步失败/注入故障全部回滚；同一任务或不同任务并发提交同一投递都只能得到一次提交与一份回执（行锁 + 唯一键）。
- **检查点落后与回执优先**：业务回执是业务事实。`ApprovalWorkflow.inspect` 先查回执，有回执即 `FINISHED/EXECUTED`（即使 SQLite 检查点缺失或仍停留旧等待状态）；`WorkflowRun.checkpoint_error` 标记无法正常同步的检查点（`WorkflowCheckpointAnomalyError`），可同步的待执行节点仍复用回执恢复。`resume` 在 `execute` 开头复用已有回执，不重做状态更新/事件/回执；未经批准（无持久化 approved 决定）不得通过 `resume_task` 恢复执行。
- **并发验证范围**：MySQL 并发测试为同进程多线程（`ThreadPoolExecutor` + 多个独立 Service/MySQLDatabase 实例），验证行锁/唯一约束；**未做多 OS 进程并发验证**。跨进程设计依靠 MySQL 行锁与唯一约束。
- **服务入口**：`ApplicationApprovalService(store, *, checkpoint_path=...)`：`create_task / start_task / create_and_start_task / decide_task / resume_task / inspect_task / list_task_views`；
  页面复用 `BusinessServices.approvals`，选择已确认材料后发起审批、展示等待/批准/拒绝/回执/失效/中断恢复；FastAPI 普通状态入口对 draft→submitted 明确受控拒绝。


### 5.9 L5-C 日程与动态规划持久化（已实现）

- **仓储装配**：`build_schedule_repository()` 按 I2 `CAREERFLOW_STORAGE_BACKEND`/`MySQLConfig` 返回 `MemoryScheduleRepository` 或 `MySQLScheduleRepository`；`get_schedule_repository()` 以 `ScheduleRepository` 接口判断缓存，不再以具体内存类型判断；日程页、Agent 工具、规划工作流共用同一实例。MySQL 失败抛 `RepositoryError`/`RepositoryUnavailableError`，不回退内存。`schedules` 表以 UTC `DATETIME(6)` 保存时刻，另存原始时区表示以保证 `ScheduleItem` 返回契约与 B3 校验一致。
- **规划业务事实**：`build_planning_store()` 返回 `MemoryPlanningStore` 或 `MySQLPlanningStore`；`planning_tasks` 保存 `PlanningTask` JSON 与来源账户/文件夹/事件 ID，`planning_reply_consumptions` 以 `operation_id`（内容指纹）为主键、`(source_account_id, source_mailbox, source_event_id)` 唯一约束防止同一事件被其他任务/方案版本重复消费，`planning_registrations` 保存任务/方案版本/登记时段/稳定日程 ID。`schedule_mail_sources` 以结构化来源关联直接邮件日程（不解析 note），事件唯一。
- **回复一致性**：页面人工确认后先写 `pending` 消费记录再调用现有 L5-B 门面；成功后标 `applied`。`recover_confirmed_reply_with(store, workflow, operation_id)` 仅在当前仍等待原 `plan_version`/`communication_id` 时继续投递；工作流已推进则标 `manual_review` 并提示人工，不再次投递、不用于新方案；未确认/错误关联/旧版本在写记录前拒绝。
- **最终登记**：`MySQLScheduleRepository.register_planned_schedule` 在同一事务内锁 `schedule_write_locks` 单例行（`create/update/delete/create_mail_schedule` 也先取同一锁）→ 查 `planning_registrations` → 重读全部日程 → 复用 B3 `ScheduleService` 写入前校验与 `detect_conflicts` → 写 `schedules` + `planning_registrations`。发现新冲突返回 `conflict` 交现有 replan；重复/已登记返回既有登记，不重复写。业务登记记录优先于旧检查点：`SchedulePlanningWorkflow.inspect` 先查登记记录，缺失/旧等待检查点写 `checkpoint_error`，`resume_execution` 抛 `PlanningCheckpointAnomalyError`；已登记日程被手动修改/删除后登记记录仍保留，不因旧检查点重建/覆盖。
- **两个邮件入口互斥**：直接登记走 `career.schedule.mail_service.create_mail_schedule`（业务写入入口，非仅 UI）：已有规划任务/登记记录则拒绝；`MySQLPlanningStore.add_task`/`create_planning_task_from_event` 检查直接来源则拒绝。MySQL 中 `create_mail_schedule` 与 `MySQLPlanningStore.add_task`/`set_task_link`/`record_direct_schedule`/`remove_direct_schedule_source` 均在各自事务中**先调用公共 `career.db.schedule_lock.acquire_schedule_write_lock(cursor)` 锁 `schedule_write_locks` 单例行**，再执行互斥检查与写入；不新增表结构。手动删除直接日程会删除来源关联（MySQL FK CASCADE/内存显式清理）后事件可重新进入；规划登记记录不随日程删除，旧检查点不会重建。
- **页面/恢复**：规划页列出 `list_task_records` 的已有任务（新会话/重启可选），普通重跑不自动启动未启动任务；MySQL 模式经 `PlanningWorkflowService` 每次操作打开并关闭 `sqlite_checkpointer`（`planning:{task_id}` thread），不长期持有 SQLite 连接；memory 模式沿用会话内存检查点/仓储。

### 5.10 P6-B 反馈、复盘与提醒（已实现）

- **反馈实体**：`ApplicationFeedback(feedback_id, application_id, user_id, source, content, related_status, occurred_at, created_at)`，
  `FeedbackSource` ∈ {`recruiter`, `self_review`, `unknown`}，正文上限 2000 字符。
  反馈**不参与状态机**：写入不改变 `Application.status`/`updated_at`，也不写 `application_status_events`；
  终态记录可继续补录。表 `application_feedback` 外键指向 `applications`，`seq` 自增列仅用于同刻稳定排序。
- **新增只读仓储方法**：`ApplicationRepository.list_status_events(application_id, *, user_id="local") -> list[ApplicationStatusEvent]`，
  按 `occurred_at` 升序、同刻保持写入顺序；记录不存在或不属于该用户时返回空列表。内存与 MySQL 行为一致。
- **反馈服务**：`ApplicationFeedbackService.record / list_by_application / status_events / timeline / list_applications / get_application`；
  `timeline` 把状态变化与反馈合并为 `TimelineEntry`，只影响展示顺序，不产生新事实。
- **复盘契约**：`JobSearchReviewService.review(application_ids, *, resume=None, consented=False, user_id="local") -> JobSearchReview`。
  `ReviewStatus` ∈ {`ok`, `needs_review`, `insufficient_data`, `failed`}；
  `ReviewFinding` 必须带至少 1 条 `ReviewEvidenceRef`（引用对不上即被剔除）；
  `ReviewHypothesis` **没有** evidence 字段，必须给出 `basis` 与 `how_to_verify`；
  `ReviewStatistics` 由程序计算，与模型输出无关；
  未授权抛 `ReviewConsentRequired`（发生在创建模型客户端之前），输入非法抛 `ReviewInputError`，
  模型异常/结构非法返回 `failed` 而不抛出。
- **证据引用标识（全局唯一）**：`feedback` 用 `feedback_id`；`status_history` 用
  `<application_id>#status-<该投递内下标>`；`job` 用 `<application_id>#job.<字段名>`；
  `application` 用 `<application_id>#note`；`resume` 用 `profile.skills` 等标准字段路径。
  裸键（`note`、`title`、`0`）不再被接受。证据索引按**实际外发内容**构建（反馈按
  `prompt_feedback_text` 截断），模型没看到的截断部分无法通过核对。
- **摘要不得绕过核对**：只要发生任何剔除，模型原始 `summary` 弃用并由程序重建
  （`_rebuilt_summary`），重建说明计入 `issues`；`has_usable_content` 只看结论类字段
  （findings/hypotheses/resume_advice/search_suggestions），结论全空返回 `failed`；
  **不增加第二次模型审查调用**。
- **数据不足判定**：`is_system_status_reason` 精确匹配系统自动写入的原因前缀
  （`页面手动推进`、`本地模拟投递审批通过`）。这类事件仍进入确定性统计与页面展示，
  但不进入证据索引、发送时标 `usable_as_evidence=false`、不计入 `_count_evidence`；
  只有流程日志时返回 `insufficient_data` 且不调用模型。
- **搜索建议预填**：`build_prefill(...) -> SearchPrefill`，`as_query()` 用真实 `JobQuery` 校验；
  `prefill_payload` 写入 `st.session_state[JOB_SEARCH_PREFILL_KEY]`，岗位搜索页只消费一次且**不发起查询**。
- **提醒契约**：`ReminderService.summarize(*, window_hours=24) -> ReminderSummary`；
  `ReminderGroup.available=False` 表示该数据源不可用（附 `message`），**不得渲染成"没有待办"**；
  部分失败时仍返回已成功读取的 `items`，同时 `available=False`。
  规划类优先使用 `run.target`，缺失才回退 `task.target`。审批与规划各最多扫描
  `APPROVAL_SCAN_LIMIT` / `PLANNING_SCAN_LIMIT`（50）条，命中上限时 `message` 必须说明
  "列表可能不完整"。
  只读：不写任何表、不调用模型、不发通知、不执行提醒对应的业务动作。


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


class MailboxKey(BaseModel):
    """游标的作用域：同一账户的不同文件夹是不同的 UID 空间，不能混用。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    account_id: str = Field(min_length=1)
    mailbox: str = Field(default="INBOX", min_length=1, description="IMAP 文件夹名")


class MailCursor(BaseModel):
    """增量游标：UIDVALIDITY 与 UID 必须成对出现。

    UIDVALIDITY 变化意味着该文件夹所有 UID 重新编号，旧 UID 不再可解释，
    因此二者不能分开存储或单独比较。
    """
    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    uid_validity: int = Field(ge=1)
    last_uid: int = Field(ge=0, description="已确认安全落库的最大 UID；首次为 0")
    updated_at: AwareDatetime


class MailScanScope(BaseModel):
    """本次扫描的显式范围。UIDVALIDITY 变化时必须给出，避免"重扫"含义模糊。"""
    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    uid_validity: int = Field(ge=1)
    from_uid: int = Field(ge=1, description="含")
    to_uid: int | None = Field(default=None, description="含；None 表示到当前最新")
    truncated: bool = Field(
        default=False,
        description="是否因单次扫描上限被截断；True 时下次继续，不视为已完成全量",
    )


class MailMessage(BaseModel):
    """一封已解析的邮件。正文是不可信数据。"""
    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    message_id: str = Field(description="优先用 Message-ID 头；缺失时用 <uidvalidity>:<uid>")
    uid: int = Field(ge=1, description="IMAP UID")
    uid_validity: int = Field(ge=1, description="该邮件所在文件夹的 UIDVALIDITY")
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
    mailbox: MailboxKey
    uid_validity: int = Field(
        ge=1,
        description="本次观测到的 UIDVALIDITY；**即使 status=empty 也必须给出**",
    )
    messages: list[MailMessage] = Field(default_factory=list)
    message: str = Field(default="", description="failed/unavailable 时必须有可读原因")
    uid_validity_changed: bool = Field(
        default=False,
        description="本次观测到的 UIDVALIDITY 与请求携带的不一致；True 时旧游标作废",
    )
    scope: MailScanScope | None = Field(
        default=None,
        description="本次实际扫描范围；uid_validity_changed=True 时必须给出",
    )


class MailAccountConfig(BaseModel):
    """邮箱连接配置。凭据不在此模型内，由 config.py 的 SecretStr 提供。"""
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1)
    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    use_ssl: bool = True
    mailbox: str = Field(default="INBOX")
```

**为什么 `MailFetchResult` 在 `empty` 时也要带 `uid_validity`**：首次同步时若邮箱为空，必须能建立初始游标；否则下次仍按"首次"处理，无法区分"确实没有邮件"与"从未成功读取"。同理，`uid_validity` 是判断文件夹是否被重建的唯一依据，不能只在有邮件时返回。

**为什么用 `MailboxKey` 而不是裸字符串**：同一账户的 `INBOX` 与 `Sent` 有各自独立的 UIDVALIDITY 和 UID 序列。游标、消息、扫描范围全部带上 `mailbox`，从类型层面杜绝"拿 INBOX 的 UID 去查另一个文件夹"。

### 6.3 Provider 接口

```python
# career/mail/provider.py（待实现）
from abc import ABC, abstractmethod


class MailProvider(ABC):
    """只读邮件来源的最小接口。不提供发送、删除、标记已读。"""

    @abstractmethod
    def fetch_since(
        self,
        mailbox: MailboxKey,
        cursor: MailCursor | None,
        *,
        limit: int = 50,
    ) -> MailFetchResult:
        """按游标拉取一个文件夹的增量。

        cursor=None 表示该文件夹首次同步：从当前最新 UID 起向前取最近 limit 封。
        cursor 非 None 但 UIDVALIDITY 与文件夹当前值不一致时，必须返回
        uid_validity_changed=True 并给出重扫 scope，不得沿用旧 UID。
        """
```

**实现**：

- `ImapMailProvider`：真实 IMAP，只读（`EXAMINE`）。每次连接先读 `UIDVALIDITY`，再与 `cursor.uid_validity` 比对。
- `FakeMailProvider`：测试用，可模拟成功、空、失败、UIDVALIDITY 变化。

### 6.4 同步服务与游标推进

```python
# career/mail/sync.py（待实现）
class MailSyncService:
    def __init__(
        self,
        provider: MailProvider,
        repository: MailRepository,
        *,
        rescan_max_messages: int = 500,
    ): ...

    def sync_once(self, mailbox: MailboxKey) -> MailSyncResult:
        """拉取一次增量、解析、去重、落库，最后才推进游标。

        幂等：重复调用不产生重复邮件。
        安全：只有成功解析并落库的邮件才允许推进游标。
        """


class MailSyncResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: MailFetchStatus
    mailbox: MailboxKey
    uid_validity: int = Field(ge=1, description="本次观测到的 UIDVALIDITY")
    fetched: int = Field(ge=0, description="本次拉取的邮件数")
    new_messages: int = Field(ge=0, description="成功落库的新邮件数")
    duplicates: int = Field(ge=0, description="已存在而跳过的邮件数")
    parse_failed: int = Field(ge=0, description="解析失败的邮件数")
    cursor_advanced_to: int = Field(ge=0, description="本次结束后游标的 last_uid")
    cursor_blocked_by_uid: int | None = Field(
        default=None,
        description="导致游标无法继续推进的最小失败 UID；None 表示无阻塞",
    )
    rescan_triggered: bool = Field(default=False, description="本次是否因 UIDVALIDITY 变化触发重扫")
    message: str = Field(default="")
```

**游标推进的四条规则**：

1. **先落库，后推进。** 解析 → 校验 → 写入 → 全部成功后，才写游标。任何一步失败都不写游标。
2. **连续推进，不跳洞。** `last_uid` 只能推进到"从 `old_last_uid + 1` 起连续成功"的最大 UID。若 UID 5 解析失败、6 成功，游标停在 4，`cursor_blocked_by_uid=5`。下次重试 5、6；6 会因 `message_id` 重复被计入 `duplicates`，不会重复入库。
3. **失败不倒退。** 拉取整体失败（`status=failed`）时游标保持原值，`cursor_advanced_to` 回显旧值，绝不设为 `None` 或 0。
4. **游标写入与邮件写入同一事务**（或先写邮件、再写游标的两段式，中间失败只重放不丢信）。

**UIDVALIDITY 变化的处理**：

| 步骤 | 动作 |
|---|---|
| 1 | Provider 读到文件夹当前 `UIDVALIDITY` ≠ `cursor.uid_validity` |
| 2 | 返回 `uid_validity_changed=True`，`scope` 给出新 UID 空间下的扫描范围（`from_uid=1`，`to_uid` 按 `rescan_max_messages` 截断） |
| 3 | Sync 服务**丢弃旧游标**，按 `scope` 重新扫描 |
| 4 | 重扫仍按 `message_id` 去重，已入库的邮件不重复写入 |
| 5 | 若 `scope.truncated=True`，写入新 UIDVALIDITY + 本次已到 UID 的游标，下次从断点继续，**不标记为全量完成** |
| 6 | 重扫结束后写新 `MailCursor`，旧游标作废 |

**为什么不能直接重置为"从 1 开始拉全部"**：邮箱可能有数万封邮件，一次性全量会超时且烧额度。必须给出显式范围并允许截断续扫。

**文件夹隔离**：`MailCursor`、`MailMessage`、`MailScanScope` 全部携带 `MailboxKey`。仓储层的游标主键是 `(account_id, mailbox)`，消息去重键是 `(account_id, mailbox, message_id)`。**不同文件夹的 UID 永不互相比较。**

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
    """一封邮件识别出的一个招聘事件。

    唯一性：event_id 是 UUID，一封邮件可以产生多个同类型事件
    （例如同一封邮件列出两场面试），因此**不能**用
    (source_message_id, event_type) 作为唯一键。
    """
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: str = Field(description="UUID 字符串，事件级唯一")
    mailbox: MailboxKey = Field(description="来源邮件所在文件夹")
    source_message_id: str = Field(description="来源邮件的 MailMessage.message_id")
    event_index: int = Field(
        ge=0,
        description=(
            "该邮件内的事件序号，从 0 开始，由 MailEventService 按抽取顺序分配。"
            "与 source_message_id 组合可稳定定位同一事件，供重复抽取时去重"
        ),
    )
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

**事件唯一性约定**：

| 场景 | 处理 |
|---|---|
| 同一邮件两场面试 | 两个事件，`event_index` 分别为 0、1，`event_type` 都是 `interview` |
| 重复抽取同一邮件 | 按 `(mailbox, source_message_id, event_index, event_type)` 判重；`event_id` 复用已有值，不新建 |
| 邮件内容更新后重抽 | 视为新版本：保留旧事件（标记为已被取代），新事件用新 `event_id` |

**禁止**：把 `source_message_id + event_type` 作为数据库唯一键，会直接丢掉同一邮件的第二场面试。

### 6.6 事件识别服务

```python
# career/mail/event_service.py（待实现）
class MailEventService:
    def __init__(self, *, model=None): ...

    def extract(self, message: MailMessage) -> list[JobMailEvent]:
        """一封邮件可能产生 0..N 个事件。模型只调用一次。

        返回列表按 event_index 顺序编号，从 0 开始，保证同一邮件重复调用时
        同一事件得到相同的 (source_message_id, event_index, event_type)。
        """

    def classify(self, message: MailMessage) -> MailEventType:
        """只做分类，不抽取字段。用于低成本预筛。"""
```

**规则**：

- 一封邮件多个事件（例如同时提到面试和截止）→ 返回多个 `JobMailEvent`。
- 无法判断 → `event_type=UNKNOWN`、`status=NEEDS_REVIEW`，**不丢弃邮件**。
- 任何非空字段必须有 `evidence`，且证据必须是 `message.body_text` 的逐字子串。校验失败的字段清空并写入 `warnings`。
- 时区未知 → `event_time=None`，`warnings` 写"邮件未写明时区，请确认"。
- **不自动创建日程**：`JobMailEvent` 只是事实，是否建日程由负责人 P5 决定。
- **只读**：不发送、不回复、不删除、不改变已读状态。事件识别只读取已落库的 `MailMessage`，不回写邮箱。

### 6.7 后续规划：求职结果闭环（本轮不实现）

当前六类事件覆盖"过程"（面试、笔试、截止、改期、取消），**不覆盖"结果"**。求职结果闭环需要再补两类：

| 规划事件类型 | 含义 | 支撑的业务闭环 |
|---|---|---|
| `OFFER` | 录用/意向书通知 | `Application.status → offered` |
| `REJECTION` | 拒绝/感谢信通知 | `Application.status → rejected` |

**本轮明确不实现**，原因：

- 需要先有 A2 的 `ApplicationStatus` 与状态转换规则落地，否则事件无处落地。
- Offer/拒绝邮件的措辞差异大（正式 offer letter、口头意向、模板拒信），需要单独校准提示词与合成夹具，不能顺手加两个枚举值了事。
- 加入后 `MailEventType` 会从 6 类变 8 类，影响 B2 的测试矩阵与 B4 页面分组，应由负责人统一排期。

**规划时的约束（提前记录，避免将来返工）**：

1. 新增类型时**只加枚举值**，不改 `JobMailEvent` 结构；`event_index` 机制已能支持"一封邮件同时是拒信又是别的通知"。
2. `OFFER`/`REJECTION` 必须携带 `evidence`，且**不得自动改投递状态** —— 状态推进仍需负责人工作流 + 人工确认。
3. 两类事件的 `status` 默认 `NEEDS_REVIEW`，因为"是不是真的 offer"需要用户判断，模型不应自动定案。

### 6.8 与 A 的关系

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


class ConflictKind(StrEnum):
    """冲突的两种成因。二者是不同的业务事实，不能混为一谈。"""
    OVERLAP = "overlap"                # 实际时间区间重叠
    BUFFER_VIOLATION = "buffer_violation"  # 未重叠，但间隔不足所需缓冲


class ConflictResult(BaseModel):
    """两段日程的冲突。

    两种成因：
    - OVERLAP：区间真实重叠，overlap_seconds > 0，缓冲字段为 0。
    - BUFFER_VIOLATION：区间不重叠（overlap_seconds == 0），
      但两段之间的间隔小于 buffer_minutes，buffer_shortfall_seconds > 0。
    不会出现"既不重叠、缓冲也足够"却仍判为冲突的情况。
    """
    model_config = ConfigDict(extra="forbid")

    kind: ConflictKind
    first_item_id: str
    second_item_id: str

    # --- 实际重叠（仅 OVERLAP 有值）---
    overlap_start: AwareDatetime | None = Field(
        default=None, description="实际重叠区间起点；无重叠时为 None，不伪造"
    )
    overlap_end: AwareDatetime | None = Field(
        default=None, description="实际重叠区间终点；无重叠时为 None，不伪造"
    )
    overlap_seconds: int = Field(
        ge=0,
        description=(
            "实际重叠的秒数。用秒而非分钟，避免不足一分钟的重叠被整数截断成 0 而漏判；"
            "OVERLAP 时 > 0，BUFFER_VIOLATION 时恒为 0"
        ),
    )

    # --- 缓冲不足（仅 BUFFER_VIOLATION 有值）---
    gap_start: AwareDatetime | None = Field(
        default=None, description="两段之间的间隔区间起点（较早一段的结束）；无间隔时为 None"
    )
    gap_end: AwareDatetime | None = Field(
        default=None, description="两段之间的间隔区间终点（较晚一段的开始）；无间隔时为 None"
    )
    gap_seconds: int = Field(
        ge=0, description="两段之间的实际间隔秒数；OVERLAP 时恒为 0"
    )
    required_buffer_seconds: int = Field(
        ge=0, description="判定时要求的缓冲秒数；OVERLAP 时仍回显本次使用的配置值"
    )
    buffer_shortfall_seconds: int = Field(
        ge=0,
        description=(
            "缓冲不足的秒数 = required_buffer_seconds - gap_seconds；"
            "OVERLAP 时恒为 0，BUFFER_VIOLATION 时 > 0"
        ),
    )


class FreeSlot(BaseModel):
    """一段空闲时间。"""
    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime
    duration_seconds: int = Field(
        ge=1, description="空闲时长（秒），避免不足一分钟的区间被截断为 0"
    )


class ConflictCheckResult(BaseModel):
    """一次冲突检测的完整结果。"""
    model_config = ConfigDict(extra="forbid")

    has_conflict: bool
    conflicts: list[ConflictResult] = Field(default_factory=list)
    checked_at: AwareDatetime
    buffer_minutes: int = Field(default=0, ge=0, description="判定时使用的缓冲时间")
```

**字段语义与不变式（必须由测试保证）**：

| 不变式 | 说明 |
|---|---|
| `kind=OVERLAP` → `overlap_seconds > 0` | 且 `overlap_start`/`overlap_end` 非 None，`gap_seconds=0`、`buffer_shortfall_seconds=0` |
| `kind=BUFFER_VIOLATION` → `overlap_seconds == 0` | 且 `overlap_start`/`overlap_end` 为 None，`gap_seconds >= 0`、`buffer_shortfall_seconds > 0` |
| `buffer_shortfall_seconds == required_buffer_seconds - gap_seconds` | 仅 `BUFFER_VIOLATION` 成立 |
| `has_conflict == bool(conflicts)` | 两者必须一致 |
| 重叠与缓冲同时不满足时 | 只产出一条 `OVERLAP`，不重复计为两条 |

**用户给出的示例（必须被正确表达）**：

- 课程 `[09:00, 10:00)`，面试 `[10:10, 11:00)`，`buffer_minutes=15`。
- 实际重叠为 0 → `overlap_seconds=0`，`overlap_start/end=None`。
- 间隔 `[10:00, 10:10)` → `gap_seconds=600`。
- `required_buffer_seconds=900`，`buffer_shortfall_seconds=300`。
- `kind=BUFFER_VIOLATION`，`has_conflict=True`。

### 7.3 纯函数接口

```python
# career/schedule/conflict.py（待实现）


def detect_conflicts(
    items: list[ScheduleItem], *, buffer_minutes: int = 0
) -> list[ConflictResult]:
    """检测两两冲突，同时区分实际重叠与缓冲不足。

    左闭右开；相邻（gap=0）且 buffer_minutes=0 时不算冲突。
    buffer_minutes>0 时，gap < buffer 即判 BUFFER_VIOLATION。
    结果按 (first_item_id, second_item_id) 稳定排序，保证相同输入相同输出。
    """


def find_free_slots(
    busy: list[TimeRange],
    window: TimeRange,
    *,
    min_minutes: int = 30,
    buffer_minutes: int = 0,
) -> list[FreeSlot]:
    """在 window 内找长度 ≥ min_minutes 的空闲区间。

    buffer_minutes 从每个 busy 区间两侧向外扩张后再求补集，
    因此返回的空闲区间已经预留了缓冲。
    """


def suggest_candidate_slots(
    items: list[ScheduleItem],
    window: TimeRange,
    *,
    duration_minutes: int,
    buffer_minutes: int = 0,
    limit: int = 5,
) -> list[FreeSlot]:
    """按时间顺序返回可容纳 duration_minutes 的空闲区间。不做优先级排序。

    duration_minutes 是**调用方传入的需求时长**（参数，整数分钟，够用）；
    FreeSlot.duration_seconds 是**返回的实际空闲时长**（结果，用秒，避免截断）。
    两者单位不同是刻意的，不要统一。
    """
```

**确定性要求**：

- 不读当前时间（由调用方传 `window` 与 `checked_at`）。
- 不调模型。
- 不读数据库。
- 相同输入必然相同输出（含 `conflicts` 的顺序）。
- 时区不一致的输入 → 抛 `ValueError`（不隐式转换）。
- 左闭右开区间：`[9:00, 10:00)` 与 `[10:00, 11:00)` 的实际重叠为 0。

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
| 哪些日程冲突、是重叠还是缓冲不足（`ConflictResult`） | 冲突时优先保哪个 |
| 哪些时段空闲、扣除缓冲后还剩多少（`FreeSlot`） | 选哪个时段、如何解释 |
| 候选时段的**时间事实** | 候选时段的**优先级排序** |
| 日程的 CRUD | 工作流状态机、中断恢复、动态重规划 |

**边界的关键**：日程模块只回答"事实"，不回答"选择"。

- `ConflictResult` 说明**冲突存在及其精确量化**（重叠多少秒 / 缓冲差多少秒），不说"应该改哪个"。
- `FreeSlot` 说明**哪里有空**，不排序、不打分、不推荐。
- `ScheduleFlexibility` 只记录用户标注的可移动性，**不据此自动决定移动谁**。

**组员 B 不得**：

- 实现"自动改期"
- 定义日程业务状态机（如 `pending/confirmed/rescheduled`）
- 实现"等待招聘方回复"的等待逻辑
- 决定重规划触发条件
- 按 `kind`（课程/面试）或 `flexibility` 推断优先级

---

## 8. 契约六：Agent 工具调用结果

**状态**：已实现（L3-A + L3-B1 + L3-B2 + L3-B3 + L3-B4）。**归属**：负责人（`career/agent_tools/`）。

**L3-A 范围**：`search_jobs`、`match_jobs`、`explain_job_match` 三个求职工具。
**L3-B1 增量**：`check_schedule_conflicts`、`find_free_slots` 两个只读日程工具（依赖 B3，已实现，见 §8.11）。
**L3-B2 增量**：`generate_material` 材料草稿生成工具（依赖 A1，已实现，见 §8.12）。
**L3-B3 增量**：`list_mail_events` 招聘邮件事件只读查询工具（依赖 B2，已实现，见 §8.13）。
**L3-B4 增量**：`list_applications` 投递记录只读查询工具（依赖 A2/I2 共享 `ApplicationService`，已实现，见 §8.14）。

### 8.1 设计目标

把已实现的业务服务封装成 Agent 可调用的工具，**工具只做参数校验、可信对象读取、
Service 调用、结果摘要与异常映射，不重复实现业务逻辑**。

### 8.2 工具结果模型（已实现）

**位置**：`career/agent_tools/models.py`。

```python
class ToolStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    FAILED = "failed"
    DENIED = "denied"                # 需要人工授权但未授权
    UNAVAILABLE = "unavailable"      # L3-A 新增：缺前置条件或对象不存在


class ToolReason(StrEnum):
    """机器可读原因码，放在 ToolResult.data["reason"]。"""


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ToolStatus
    summary: str                      # 一句话摘要，给模型读
    data: dict = {}                   # 结构化摘要；不同工具不同
    message: str = ""                 # failed/denied/unavailable 的可读原因
```

**`unavailable` 为什么必须与 `failed` 分开**：`failed` 表示外部服务或参数出错，换个时间重试
可能成功；`unavailable` 表示前置条件不满足（没有已确认画像、岗位 identity 不在当前对话、
没有会话上下文），**重试同一请求不会变好**，必须先让用户去完成一步。混用会让模型反复重试
一个永远不会成功的调用，也会让用户以为服务坏了。

**`data["reason"]` 的取值**（`ToolReason`）：`no_confirmed_resume`、`consent_required`、
`job_not_found`、`no_session_context`、`invalid_argument`、`service_error`、
`all_sources_failed`、`all_sources_unavailable`、`partial_source_failure`、
`no_matching_jobs`、`explanation_failed`、`explanation_not_requested`、
`schedule_service_unavailable`（L3-B1：未注入日程服务）、
`mail_event_store_unavailable`（L3-B3：本地邮件事件存储不可用）、
`application_service_unavailable`（L3-B4：未注入 ApplicationService）、
`application_store_unavailable`（L3-B4：投递记录存储不可用）。

**纪律**：原因码用于测试断言与后续工作流分支；中文文案只给人看，**不得**用来做逻辑判断。

### 8.3 工具清单

| 工具名 | 依赖 | 状态 |
|---|---|---|
| `search_jobs` | `JobService` | **已实现** |
| `match_jobs` | `MatchingService` | **已实现** |
| `explain_job_match` | `MatchExplanationService` | **已实现** |
| `generate_material` | `MaterialService`（A1） | **已实现（L3-B2）**，只生成草稿 |
| `list_applications` | `ApplicationService`（A2，经 I2 共享装配） | **已实现（L3-B4）**，只读；页面/Agent 共用 ApplicationService |
| `check_schedule_conflicts` / `find_free_slots` | `ScheduleService`（B3） | **已实现（L3-B1）**，只读 |
| `list_mail_events` | `MailEventRepository`（B2，SQLite 查询） | **已实现（L3-B3）**，只读；每次调用临时连接并关闭 |

**不实现**：`send_email`、`apply_job`、`reschedule_event`、`delete_mail`。这些涉及外部副作用，
当前阶段不做。L3-A 的三个工具**全部只读**，没有任何外部写操作。

### 8.4 三个工具的签名与返回（已实现）

**位置**：`career/agent_tools/job_tools.py`，工厂函数形式，Service 由工厂注入。

```python
def make_search_jobs_tool(service: JobService, *, store=..., ...): ...
def make_match_jobs_tool(matching: MatchingService, *, store=..., as_of=...): ...
def make_explain_job_match_tool(explanation: MatchExplanationService, *, store=..., as_of=...): ...
```

**模型可见的参数**（`runtime` 由框架注入，不在 schema 里）：

| 工具 | 参数 | 说明 |
|---|---|---|
| `search_jobs` | `keyword: str\|None`、`cities: list[str]\|None`、`recruit_types: list[str]\|None`、`limit: int = 10` | `limit` 上限 **20**（比 `JobQuery` 的 100 更小：对话场景不需要 100 条）；默认查询两个来源 |
| `match_jobs` | `job_identities: list[str]` | 只能是 `search_jobs` 返回过的 identity |
| `explain_job_match` | `job_identity: str` | 只能是 `search_jobs` 返回过的 identity |

**三个工具都没有 `resume` / `job` / `consented` / `session_id` 参数。** 这不是疏漏：

- 简历与岗位对象由程序持有，模型拿不到、也传不进来（见 8.5）。
- 授权由应用层写入，模型无法自证（见 8.6）。
- 会话 ID 通过 `config.configurable["careflow_session_id"]` 传入，模型改不了。

**`search_jobs` 的 `data` 结构**：

```python
{
  "query": {...},                    # 归一后的查询条件
  "sources": [                       # 每个来源各自一条，部分失败必须保留
    {"source", "source_label", "status", "status_label", "job_count", "message"}
  ],
  "jobs": [                          # 岗位摘要；不含 description / requirements
    {"identity", "title", "company", "cities", "source", "source_label",
     "recruit_types", "status", "freshness", "deadline", "degree_min", "grad_year"}
  ],
  "job_count": int,
  "session_job_count": int,
  "dropped_job_count": int,
  "is_partial": bool,
  "reason": str,                     # 仅非纯 ok 时出现
}
```

**来源状态合成规则**（`_aggregate_status`）：

| 各来源状态 | 工具状态 | 说明 |
|---|---|---|
| 至少一个 `ok` | `ok` | `is_partial=True`，`message` 列出失败来源 |
| 全部 `empty` | `empty` | 查询成功但没有结果 |
| 全部 `failed` | `failed` | 来源故障，不是"没有岗位" |
| 其余（全 `unavailable`，或 failed 与 unavailable 混合） | `unavailable` | 来源不可用 |

**`match_jobs` / `explain_job_match` 的 `data`**：都带 `identity`、`hard_pass`、`criteria`
（含 `verdict` 与中文 `verdict_label`）、`preference_mismatches`、`gaps`。
`explain_job_match` 额外带 `status`（`ExplanationStatus`）与**仅在 ok/needs_review 时**出现的
`analysis`（已通过证据校验的模型输出）。**不返回完整 JD。**

**`search_jobs` 的 `jobs[]` 还带三个链接**：`source_url`（来源原始链接）、`detail_url`
（平台详情页）、`apply_url`（投递入口）。三者语义不同，**不互相顶替**；复用
`career.ui.valid_web_url` 校验，非法或缺失一律留空字符串，不伪造投递地址。
`career.ui` 的 `streamlit` 导入已改为在 `render_link` 内延迟导入，因此工具层复用
`valid_web_url` 不会引入 UI 依赖。

### 8.5 可信对象只能由程序持有

**硬约束**：模型不得提供 `ConfirmedResume` 或 `Job` 的完整对象作为可信业务输入。

实现方式：

1. 工具参数里**没有** `resume` / `job` / `job_object` 之类字段，只有 identity 字符串。
2. `match_jobs` / `explain_job_match` 按 identity 从 `ToolSessionState` 取真实 `Job`；
   取不到就返回 `unavailable` + `job_not_found`，**不做模糊匹配、不用同名岗位顶替**。
3. `ConfirmedResume` 只来自应用层写入：Streamlit 聊天页每次重跑时把简历页面的
   `record.confirmed` 同步进 `ToolSessionState.confirmed_resume`。
4. 没有已确认画像时返回 `unavailable` + `no_confirmed_resume`，**不猜、不自动执行**。

### 8.6 授权门：模型生成的 `consented=True` 不算授权

**硬约束**：涉及简历信息使用、或向外部模型返回画像相关分析结果时，必须通过实际用户授权，
并由应用层传递。**不得把模型生成的 `consented=True` 当作用户确认。**

**`match_jobs` 同样需要授权**，尽管它不调用模型：它的返回会作为 ToolMessage 进入下一轮
模型上下文，其中 `preference_mismatches` 含用户意向城市与目标岗位。**"确定性计算"与
"个人数据外发"是两件事**，后者需要授权。

实现方式（两层）：

| 层 | 做法 |
|---|---|
| 工具层 | `match_jobs` 与 `explain_job_match` 都读 `ToolSessionState.consent_for_external_model`，`is not True` 时返回 `denied` + `consent_required`，**不调用服务、不返回任何画像信息**。`search_jobs` 不受限制。 |
| 服务层 | `MatchExplanationService.explain(..., consented=True)` 自身仍在 `get_chat_model()` **之前**检查 `consented`；两层都过才发请求。 |

工具不接受 `consented` 参数，因此模型在工具调用里写 `{"consented": true}` 会被框架按未声明
字段丢弃，授权状态不受影响。这一条有专门的端到端测试
（`test_model_cannot_supply_consent_parameter`）。

**检查顺序**（两个工具一致）：参数校验 → 有无已确认画像 → 授权 → 读取并使用画像。
前三步都不读画像内容，所以未授权返回值里没有任何画像信息，同时保留
`no_confirmed_resume` / `invalid_argument` 这两个更具体的状态。

**授权语义**：

| 项 | 约定 |
|---|---|
| 绑定对象 | 授权记录的是"**哪一份已确认画像**被允许使用"（`ConfirmedResume.confirmed_at`），不是一个独立布尔开关 |
| 简历版本 | 用户重新确认简历后 `confirmed_at` 变化，旧授权**自动失效**（`consent_for_external_model` 变回 `False`） |
| 对话隔离 | 授权存在各自的 `ToolSessionState` 里；新建对话默认未授权，切换对话不继承 |
| 撤销 | 取消勾选或画像被取消确认后立即失效 |
| **撤销不追溯历史** | 撤销只阻止**后续**工具读取画像。已产生的聊天历史仍可能作为模型上下文再次发送；如需避免旧内容再次外发，应新建对话。 |

### 8.7 会话内状态：生命周期与隔离

**位置**：`career/agent_tools/session_state.py`。

```python
class ToolSessionState:          # 属于一个对话
    session_id: str
    confirmed_resume: ConfirmedResume | None
    dropped: int
    def remember_jobs(jobs: list[Job]) -> list[Job]: ...
    def job(identity: str) -> Job | None: ...     # 返回深拷贝
    def jobs() -> list[Job]: ...
    def grant_consent() -> bool: ...              # 为当前画像版本授权
    def revoke_consent() -> None: ...
    def consent_matches_resume() -> bool: ...
    @property consent_for_external_model -> bool  # 授权版本 == 当前画像版本
    @property consent_resume_confirmed_at -> datetime | None

class ToolSessionStore:          # 按 session_id 分发
    def for_session(session_id: str) -> ToolSessionState: ...
```

| 项 | 约定 |
|---|---|
| 生命周期 | **仅进程内存**，不落盘、不进数据库；进程重启即丢失（旧岗位快照不宜继续用于匹配） |
| 数量上限 | `MAX_SESSION_JOBS = 50`；超出时丢弃**最早写入**的岗位，并在 `dropped` 留痕 |
| 覆盖 | 同一 identity 再次查询到时用新快照覆盖并移到末尾（来源可能改写了正文） |
| 隔离 | 按 `session_id` 分开；不同对话的岗位与授权互不可见 |
| 不污染 | 工具只读 `confirmed_resume` 与 `consent_for_external_model`，**不写**；只有应用层写 |

**应用层接线**（`app.py`）：侧边栏勾选框的键名是
`chat_consent:<session_id>:<confirmed_at>`，因此"换对话"与"换简历版本"都会得到
一个新的勾选状态。`_sync_tool_context` 每次重跑时按该键同步授权，并在画像变化后
清掉旧键，避免界面残留"已授权"的假象。

**为什么不用 LangGraph 的 store 或数据库**：本机单用户单进程，对话内状态只需要活一次会话；
引入持久化会带来"旧快照继续参与匹配"的正确性问题，超出 L3-A 范围。

### 8.8 工具实现纪律

1. **工具只调 service**，不写业务逻辑、不拼 SQL、不直接调模型。
   `career/agent_tools/` 下**禁止** `import model.factory`（有纯度测试守卫）。
2. 工具参数用类型注解声明，框架据此生成 JSON Schema；工具内部再做一次显式校验，
   因为框架层对 `list[str]` 等类型不做强校验。
3. 工具返回 `ToolResult.as_dict()`（普通 dict），不返回 Pydantic 对象。
4. 工具内部捕获 service 异常，转成 `status=FAILED` + 可读 `message`，**不把异常抛给模型**。
5. 涉及外部副作用的工具（本轮未实现）必须有 `confirmed: bool = False` 参数，
   未确认返回 `status=DENIED`。
6. 工具返回的 `data` 控制体积：不返回完整 JD、不返回完整简历；标题/公司名按字符上限裁剪。

### 8.9 注册入口与 Embedding 解耦

**位置**：`career/agent_tools/registry.py` 的 `build_career_tools(...)`，
由 `agent/react_agent.py` 的 `build_tools(...)` 调用。

**硬约束**：求职业务工具**不依赖 Embedding 配置**。关闭知识库后，`search_jobs` /
`match_jobs` / `explain_job_match` 仍然注册且可用。

注册顺序固定：

```
search_jobs, match_jobs, explain_job_match,                 # 不依赖 Embedding
check_schedule_conflicts, find_free_slots,                  # L3-B1 只读日程工具，不依赖 Embedding
generate_material,                                          # L3-B2 材料草稿生成，不依赖 Embedding
list_mail_events,                                           # L3-B3 只读本地已识别邮件事件，不依赖 Embedding
list_applications,                                          # L3-B4 只读本地模拟投递记录，不依赖 Embedding
[rag_summarize, save_memory, recall_memory]                 # 仅 vectors_enabled 为真时追加
```

原有行为全部保留：`vectors_enabled` 为假时仍只组装求职工具（原先返回空列表，现在返回
三个求职工具）；显式传 `tools=[]` 仍然禁用所有工具。

### 8.10 与 A/B 的联调

- A 提供 `MaterialService.generate(resume, job, material_type, *, consented=False) -> MaterialRecord`。
- B 提供 `ScheduleService.check_conflicts(window, buffer_minutes) -> ConflictCheckResult`。
- 负责人写工具时**只依赖这两个签名**。A/B 改签名必须先改契约。
- 后续工具沿用 L3-A 的范式：工厂函数绑定 Service、`ToolResult` 返回、授权/前置条件用
  `denied` / `unavailable` 表达、可信对象存 `ToolSessionState`。

### 8.11 L3-B1 日程只读工具（已实现）

**位置**：`career/agent_tools/schedule_tools.py`，工厂函数形式；`build_career_tools` 与 `build_tools` 负责注入。

```python
def make_check_schedule_conflicts_tool(service: ScheduleService | None = None, *, store=...): ...
def make_find_free_slots_tool(service: ScheduleService | None = None, *, store=...): ...
```

| 工具 | 模型可见参数（`runtime` 由框架注入，不在 schema 中） | 调用的 Service |
|---|---|---|
| `check_schedule_conflicts` | `window_start: str`、`window_end: str`、`buffer_minutes: int = 0` | `ScheduleService.check_conflicts(window, buffer_minutes=...)` |
| `find_free_slots` | `window_start: str`、`window_end: str`、`duration_minutes: int = 30`、`buffer_minutes: int = 0`、`limit: int = 10`（1–20） | `ScheduleService.find_free(window, min_minutes=duration_minutes, buffer_minutes=...)` |

**语义区分（不得混用）**：
- `check_schedule_conflicts` 只检查指定窗口相关的**已有日程之间**是否存在重叠/缓冲冲突；`has_conflict=false` / `empty`
  **不代表该窗口空闲，也不代表可以安排面试**（单条日程铺满窗口时也没有已有日程之间的冲突）。
- `find_free_slots` 扣除全部日程与缓冲后返回**实际可用**的空闲区间；判断某时段能否安排面试、寻找可用空档必须依据它返回的
  `slots` 实际区间。`empty` 表示没有实际可用时段。工具 docstring、摘要与 `prompts/system.txt` 均要求模型遵守这一选择规则。

**时间与时区语义**：`window_start` / `window_end` 必须为带时区偏移的 ISO 8601 字符串，左闭右开；
工具不接受 naive 时间、不做本地时区猜测、不接受微秒；`TimeRange` 校验/服务的时间规则校验失败统一映射为
`failed` + `invalid_argument`。不重新实现任何时间计算、冲突检测或空闲算法。

**结果状态**：
- `check_schedule_conflicts`：发现已有日程之间的冲突 → `ok`；检查成功但冲突列表为空 → `empty`（`data.has_conflict=false`，
  摘要明确说明“未发现已有日程之间的冲突”且“不代表该窗口空闲或可以安排面试”，并提示用 `find_free_slots` 判断可用性）；
  参数非法 → `failed` + `invalid_argument`；未注入日程服务 → `unavailable` + `schedule_service_unavailable`；
  未授权 → `denied` + `consent_required`；服务异常 → `failed` + `service_error`。
- `find_free_slots`：有实际可用空闲时段 → `ok`；扣除全部日程与缓冲后没有任何满足时长与缓冲的可用时段 → `empty`；其余同上。
- `data` 只含最小事实：`check_schedule_conflicts` 返回窗口、缓冲、`has_conflict`、冲突数、
  `conflicts[]`（`kind`、相关 `first_item_id`/`second_item_id` 及重叠/间隔/缓冲秒数）与 `checked_at`，
  冲突列表最多返回 20 条并带 `truncated`；`find_free_slots` 返回窗口、`duration_minutes`、`buffer_minutes`、
  `limit`、`slot_count`、`returned_count`、`truncated` 与 `slots[]`（`start`、`end`、完整空闲区间的
  `duration_seconds`，**不按目标时长裁剪**）。不返回标题、备注、地点等完整日程内容。

**数据来源（依赖注入，禁止工具自建空仓储）**：
- `build_career_tools(..., schedule_service: ScheduleService | None = None)` / `build_tools(..., schedule_service=None)` / `ReactAgent(..., schedule_service=None)`；
  当前用户实际使用的 `ScheduleService` 必须由调用方注入。
- 未注入时日程工具仍注册，但调用返回 `unavailable` + `schedule_service_unavailable`，**不是**“用户日程为空”；
  工厂函数不会自行创建 `MemoryScheduleRepository` 或任何默认服务。
- 离线演示/测试使用合成 `MemoryScheduleRepository` + `ScheduleService` 注入；当前聊天页尚未接入真实日程仓储，因此默认返回 unavailable。

**独立日程数据授权**：
- `ToolSessionState.schedule_consent_for_external_model` 是独立于简历画像授权的会话级布尔状态，
  通过 `grant_schedule_consent()` / `revoke_schedule_consent()`（或属性赋值）由应用层显式写入；
  不读取 `consent_for_external_model`，不绑定 `ConfirmedResume.confirmed_at`，撤销简历授权不会改变它。
- 两个日程工具都没有 `consented` / `schedule_consent` / `schedule_service` 参数；未授权返回 `denied` + `consent_required`，
  且在调用服务之前返回，不读取、不返回任何日程信息。
- 聊天页 `app.py` 增加按对话隔离的日程数据授权勾选（`schedule_consent:<session>`），`_sync_tool_context` 每次重跑时同步。
- 与简历授权提示一致：**撤销授权只阻止后续工具读取日程；已生成的聊天历史仍可能包含日程信息，并作为模型上下文再次发送**；
  如需避免旧内容再次外发，请新建对话。不引入历史清理机制。

**边界**：只读；不实现创建、删除、移动日程，不接真实邮箱/模型，不新增依赖或数据库。

### 8.12 L3-B2 材料草稿生成工具（已实现）

**位置**：`career/agent_tools/material_tools.py`，工厂函数形式；Registry / `build_tools` / `ReactAgent` 负责注入。

```python
def make_generate_material_tool(service: MaterialService, *, store=...): ...
def build_career_tools(..., material_service: MaterialService | None = None): ...
```

- **模型可见参数**：`identity: str`、`material_type: str`；`runtime` 由框架注入，不在 schema 中。
  不接受 `resume` / `job` / `consented` / `evidence` / `session_id` / 授权状态等模型参数。
- **`material_type`**：只支持 A1 已定义的 `resume_suggestion` / `cover_letter` / `greeting` /
  `application_email` / `self_intro` / `interview_prep`；不新增材料类型。
- **可信对象**：简历只取当前对话 `ToolSessionState.confirmed_resume`；岗位只取同一状态
  `state.job(identity)`（来自 `search_jobs` 返回过的 identity）。
- **独立材料授权**：`ToolSessionState.material_consent_for_external_model` 记录当前已确认画像的
  `confirmed_at`，绑定当前对话与简历版本；与 `consent_for_external_model` / 日程授权互不复用。
  重新确认简历后旧材料授权自动失效。未授权返回 `denied + consent_required`，不调用 `MaterialService`。
  应用层通过 `grant_material_consent()` / `revoke_material_consent()` 写入；聊天侧边栏独立勾选，
  撤销提示沿用简历授权：只阻止后续工具读取，已生成聊天历史/草稿仍可能作为模型上下文再次发送，不追溯清理。
- **调用**：仅在用户明确提出生成材料需求时调用 `MaterialService.generate(resume, job, material_type, consented=True)`；
  工具层不生成、修改、确认、重试或改写事实校验结果。`search_jobs` / `match_jobs` 不自动触发材料生成。
- **草稿输出**：`data` 含 `job_identity`、`material_type`、`is_draft`、`stage`、`draft`（`content` / `revision` /
  `resume_confirmed_at`）、`record_revision`、`facts`（已核验非占位事实）、`placeholder_hints`（占位提示）、
  `unsupported_claims`（**完整、不隐藏**）、`unsupported_statements`、`has_unsupported_claims`、
  `unsupported_claim_count`、`confirmed_material=None`、`confirmed_at=None`。
- **约束**：本阶段只生成草稿，不调用 `MaterialService.confirm`，不提供确认/修改工具，不保存到 A2 仓储、
  不发送邮件、不投递岗位；存在无依据断言时仍返回 `ok` 草稿内容，但摘要明确列出 `unsupported_claims`、
  提示不能满足确认条件，要求用户逐条核对/修改，模型不得隐藏或改写事实校验结果。
- **ToolStatus 映射**：生成草稿（含带 `unsupported_claims` 的草稿）→ `ok`；无已确认简历 → `unavailable + no_confirmed_resume`；
  无会话上下文 → `unavailable + no_session_context`；岗位不存在 → `unavailable + job_not_found`；
  MaterialService 输入错误 → `unavailable + material_input_invalid`；未授权/授权过期 → `denied + consent_required`；
  参数非法 → `failed + invalid_argument`；生成/校验异常 → `failed + material_generation_failed`（其它服务异常 `service_error`）。
- **系统提示与 UI**：`prompts/system.txt` 写明仅用户明确要求时调用、独立授权、只生成草稿、完整陈述
  `unsupported_claims`/`placeholder_hints`、不得声称已确认/已发送/已投递；聊天页最小授权框由 `_sync_tool_context` 独立同步。

### 8.13 L3-B3 招聘邮件事件查询工具（已实现）

**位置**：`career/agent_tools/mail_tools.py`，工厂函数形式；Registry / `build_tools` / `ReactAgent` 负责注入。

```python
def make_list_mail_events_tool(*, store=..., settings_loader=None, repository_factory=None): ...
def build_career_tools(..., mail_event_settings_loader=None, mail_event_repository_factory=None): ...
```

- **模型可见参数**：`event_type: str | None`、`status: str | None`、`limit: int = 20`；`runtime` 由框架注入，
  不在 schema 中。模型不能提交数据库路径、邮箱账号、凭据、mailbox/source_message_id 或会话 ID。
- **筛选**：`event_type` 只支持 B2 六种 `interview` / `written_test` / `deadline` / `reschedule` /
  `cancellation` / `unknown`；`status` 只支持 `extracted` / `needs_review` / `linked`；省略表示不筛选。
  `limit` 为 1–50（默认 20）。复用 `MailEventRepository.list_events(mailbox=...)`，在工具层按类型/状态
  过滤并对结果做稳定顺序截取；返回 `total_matched` / `returned_count` / `truncated` / `filters`。
- **可信数据源与范围**：只使用应用配置 `MailSettings()` 的 `database_path` / `mail_account_id` /
  `mail_mailbox`，与 B4 邮件页同一 SQLite 配置和邮箱范围；不接受模型指定路径/账号/凭据。默认
  `repository_factory(settings)=SqliteMailEventRepository(settings.database_path)`。每次调用临时打开
  一个 Repository，在 `finally` 中关闭；Registry/工具/Agent 不长期持有 Repository 或已关闭实例。
  邮件页每次渲染也关闭自己的 Repository；B2 `SqliteMailEventRepository.__init__` 初始化异常分支补充
  最小连接 close 清理，避免损坏数据库导致文件句柄泄漏（不改变识别/查询语义）。
- **独立授权**：`ToolSessionState.mail_event_consent_for_external_model` 为当前对话独立开关，默认 False；
  `grant_mail_event_consent()` / `revoke_mail_event_consent()` 只由应用层调用，与 B4 邮件页“单封邮件识别授权”
  （per-message checkbox）、简历/材料/日程授权互不复用。未授权返回 `denied + consent_required`，不读取
  MailSettings、不打开数据库。应用层键 `mail_event_consent:<session>`；撤销只阻止后续读取，
  已产生聊天历史仍可能包含事件信息并作为模型上下文再次发送（提示新建对话），不追溯清理。
- **最小事件摘要**：每个事件只返回 `event_id`、`event_type`、`company`、`position`、`event_time`、
  `deadline`、`status`、`status_label`、`needs_review`、`warnings`。不返回完整正文、evidence、发件人/
  联系方式、mailbox、source_message_id、location、提取时间或凭据。`NEEDS_REVIEW` 返回
  `needs_review=true`、`status_label="待人工核对"`，摘要明确不能当作已确认的招聘事实；没有 warning 时
  至少加“待人工核对”提示。
- **ToolStatus**：有结果 → `ok`；查询成功但无匹配（含所有筛选后为空）→ `empty`（不是故障、不代表邮箱无邮件）；
  未授权 → `denied + consent_required`；配置无效/数据库打不开或读取失败 → `unavailable + mail_event_store_unavailable`
  （不是空结果）；无会话上下文 → `unavailable + no_session_context`；参数非法 → `failed + invalid_argument`。
- **边界**：只调用 `list_events` 读取 B2 已落库事件；不调用 IMAP、不主动同步、不调用模型识别、
  不改邮件事件/日程、不发送邮件、不提前实现 L5-B3 动态重规划。

### 8.14 L3-B4 投递记录只读查询工具（已实现）

**位置**：`career/agent_tools/application_tools.py`，工厂函数形式；Registry / `build_tools` / `ReactAgent` / `app.py` 负责注入共享业务服务。

```python
def make_list_applications_tool(service: ApplicationService | None = None, *, store=...): ...
build_career_tools(..., application_service: ApplicationService | None = None): ...
```

- **模型可见参数**：`status: str | None = None`、`limit: int = 20`、`offset: int = 0`；`runtime` 由框架注入，不在 schema 中。
  模型不能提交 `user_id`、数据库配置、Repository、`session_id` 或任何授权参数。
- **枚举与分页**：`status` 复用 `ApplicationStatus`（`draft` / `submitted` / `interviewing` / `offered` / `rejected` / `cancelled`，省略或空串不筛选）；
  `limit` 必须是 1–50 的整数；`offset` 必须是非负整数；复用 `ApplicationService.list_by_user(user_id="local", status=..., limit=..., offset=...)`，
  不重新实现过滤、排序或分页。用户范围固定为当前本机单用户 `local`。
- **统一数据源**：`app.py` 聊天页首次创建 `ReactAgent` 时注入 `get_business_services().applications`，与 I2 的投递/材料页面共享同一会话业务服务实例；
  MySQL 模式沿用该服务使用的 MySQL Repository；Agent 不新建 `MemoryDatabase`，不重复 SQL 查询。未注入 `application_service` 时工具仍注册但返回
  `unavailable + application_service_unavailable`，不伪造空记录。
- **独立授权**：`ToolSessionState.application_consent_for_external_model` 为当前对话独立布尔开关，默认 False；
  `grant_application_consent()` / `revoke_application_consent()` 只由应用层调用，与简历/材料/日程/邮件事件授权互不复用，也不绑定简历版本。
  应用层键 `application_consent:<session>`；`_sync_tool_context` 在简历 early-return 前独立同步；侧边栏新增「投递记录工具授权」复选框。
  未授权时在调用 `ApplicationService` 之前返回 `denied + consent_required`，不读取也不返回投递数据；撤销只阻止后续查询，历史消息仍可能作为上下文外发（提示新建对话）。
- **最小摘要**：每个 `applications[]` 项仅含 `application_id`、`job_identity`、`job_title`、`company`、`cities`、`status`、
  `status_label`、`created_at`、`updated_at`。顶层含 `applications`、`returned_count`、`limit`、`offset`、`filters.status`、`record_scope="local_simulated"`；
  不返回备注、`user_id`、`resume_confirmed_at`、简历/材料正文、完整 JD、链接、数据库信息或凭据；不提供总数。
- **本地模拟语义**：`status_label` 复用页面中文含义（如 `submitted` → `已提交（本地模拟）`）；摘要固定说明这些是本地业务记录，
  `submitted` 等不代表系统已向招聘平台真实投递；工具只读，不创建投递、不推进状态、不发送材料或邮件。
- **ToolStatus**：有结果 → `ok`；查询成功但无匹配 → `empty`（不是故障，不代表没有投递）；未授权 → `denied + consent_required`；
  无会话上下文 → `unavailable + no_session_context`；未注入服务 → `unavailable + application_service_unavailable`；
  `RepositoryError`（含 `RepositoryUnavailableError`）→ `unavailable + application_store_unavailable`（不是 empty，不回退内存）；
  参数非法 → `failed + invalid_argument`（不调用服务）；其它未知异常 → `failed + service_error`。
- **系统提示词**：`prompts/system.txt` 写明查询能力、参数、独立授权、本地模拟状态语义、`empty`/`unavailable` 区分与只读边界；硬性要求第 13 条明确不得声称已创建投递、推进状态、发送材料、审批或真实投递。

---

## 9. 契约七：错误与状态语义总表

### 9.1 错误层次

每个模块有自己的错误基类，**不跨模块复用**：

| 模块 | 基类 | 子类 |
|---|---|---|
| 简历（已实现） | `ResumeError(ValueError)` | `ResumeFileError`、`ResumeExtractionError`、`ResumeWorkflowError` |
| 手动导入（已实现） | `ImportNotice(ValueError)` | 由 `ManualJobNotice` 枚举区分 |
| 岗位匹配（已实现） | `MatchingError(ValueError)` | `MatchingInputError`、`MatchingConsentRequired` |
| 材料（A） | `MaterialError(ValueError)` | `MaterialInputError`、`MaterialConsentRequired`、`MaterialGenerationError`、`MaterialConfirmationRequired`、`MaterialUnresolvedClaims`、`MaterialValidationError` |
| 持久化（A） | `RepositoryError(Exception)` | `ApplicationDuplicateError`、`ApplicationTransitionError`、`RepositoryUnavailableError` |
| 邮件（B） | `MailError(ValueError)` | `MailAuthError`、`MailFetchError`、`MailParseError`、`MailCursorError` |
| 日程（B） | `ScheduleError(ValueError)` | `ScheduleValidationError`、`ScheduleConflictError` |
| Agent 工具 | 不抛异常 | 统一用 `ToolResult.status` |

**`MaterialConsentRequired` 为什么必须是独立类型**：未授权与"生成失败"是不同原因，页面要给出不同引导（前者让用户勾选授权，后者提示稍后重试）。混用会导致用户以为模型坏了。

**岗位匹配为什么没有 `MatchingGenerationError`**：模型失败必须能同时带回未受影响的 L1 判定结果，异常做不到这一点，因此改用 `JobMatchExplanation.status=failed` 表达。抛出的异常只覆盖"调用方用错"（输入类型不对、参照日非法、未授权）。

**`MailCursorError` 的用途**：游标损坏、UIDVALIDITY 与游标不一致却无法重扫、仓储层游标读写失败。它与 `MailFetchError`（网络/协议失败）分开，便于区分"该重试网络"还是"该重建游标"。

### 9.2 四态语义对照

| 场景 | 用枚举表达 | 不用异常 |
|---|---|---|
| 查询成功有结果 | `ok` | — |
| 查询成功无结果 | `empty` | 不用 `None` 混淆 |
| 外部服务失败 | `failed` | 不用空结果伪装 |
| 未配置/不可用 | `unavailable` | 不用 `failed` 混淆 |
| 需要人工确认但未确认 | `denied`（工具层） | 不静默执行 |
| 缺前置条件（无已确认画像、identity 不存在） | `unavailable` + `data["reason"]`（工具层） | 不猜、不自动执行、不模糊匹配 |

**为什么用枚举不用异常**：上层需要区分"没有"和"坏了"，异常只能表达"坏了"。既有 `JobSearchResult` 已确立这个范式。

**工具层的 `unavailable` 有两种含义，靠 `data["reason"]` 区分**：

- `all_sources_unavailable`：数据源不可用（对应 `JobSearchStatus.UNAVAILABLE`）；
- `no_confirmed_resume` / `job_not_found` / `no_session_context`：缺前置条件。

两者对模型的动作指引相同（"不要重试，先让用户补一步"），所以共用 `unavailable`，
但原因码不同，便于页面给出不同引导。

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
| `ConflictResult` | `kind` | `ConflictKind`：`OVERLAP` / `BUFFER_VIOLATION`（待实现） |
| `ToolResult` | `status` | `ToolStatus`（已实现，L3-A；含 `unavailable`） |

**状态字段的判定纪律**：枚举只表达"已被证据支持的状态"。信息不足时用 `unknown`/`UNKNOWN`，**不得用默认值代替判断**（例如 `MailMessage.is_read` 只是读取时的事实快照，不是本模块的行为）。

---

## 10. Mock 与测试替身替换表

**核心原则：前置模块未完成时，用契约中定义的对象造合成实例，不要等。**

| 被依赖的模块 | 未完成时用什么 | 放在哪 | 替换成真实实现的条件 |
|---|---|---|---|
| `ConfirmedResume` | 直接构造合成实例（模型已实现） | 测试文件内 | 无需替换（已实现） |
| `Job` | 直接构造合成实例（模型已实现） | 测试文件内 | 无需替换（已实现） |
| `ManualJobStore` | 直接构造（已实现） | 测试文件内 | 无需替换 |
| `MatchingService` | 构造 `JobMatch` 合成实例 | `tests/test_materials.py` 内 | 已实现（L1） |
| `MatchExplanationService` | Fake Model（实现 `with_structured_output`） | `tests/test_matching_explanation.py` 内 | 已实现（L2） |
| `MaterialService` | 构造 `MaterialRecord` 合成实例 | `tests/test_api.py`、负责人工具测试 | A1 完成后 |
| `ApplicationRepository` | `MemoryApplicationRepository` | `career/db/memory_repository.py` | 始终可用；MySQL 用环境变量切换 |
| `MailProvider` | `FakeMailProvider` | `career/mail/fake_provider.py` | 始终可用；真实 IMAP 用环境变量切换 |
| `JobMailEvent` | 直接构造合成实例 | 测试文件内 | 无需替换（模型定义后即可构造） |
| `ScheduleService` | 直接用内存 Repository | `career/schedule/repository.py` | 始终可用 |
| `get_chat_model()` | Fake Model（实现 `with_structured_output`） | 测试文件内 | 真实模型测试单独开关 |
| `ToolResult` | 直接构造 | 测试文件内 | 无需替换（L3-A 已实现） |
| `JobService`（工具用） | `FakeJobProvider` 注入 `JobService(providers=...)` | `tests/test_agent_tools.py` 内 | 无需替换；真实来源测试单独开关 |
| `ToolSessionStore` | 每个测试新建独立实例 | `tests/test_agent_tools.py` 内 | 无需替换（L3-A 已实现） |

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
| `RUN_MATCHING_LIVE_TESTS=1` | L2 单岗位匹配解释真实模型验收（已存在） | 跳过 |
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

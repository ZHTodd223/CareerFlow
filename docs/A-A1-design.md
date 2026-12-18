# A1 设计方案：个性化求职材料生成（待负责人审核；本轮不编码）

> 状态：设计方案，待负责人审核；工作分支 `feat/a1-materials`（基于 `origin/main` `f8102af`）；尚未编写代码。

## 0. 源码与文档审查结论

- 已同步最新 `origin/main`（`f8102af`），并从它创建 `feat/a1-materials` 分支；工作区干净，尚未编写任何代码。
- 已阅读 [README.md](<team/README.md>)、[DEVELOPMENT_GUIDE.md](<team/DEVELOPMENT_GUIDE.md>)、[TASK_A.md](<team/TASK_A.md>)、[MODULE_CONTRACTS.md](<team/MODULE_CONTRACTS.md>) 第 2、4、9、10 章，以及相关真实源码和测试。
- 关键源码事实：
  - [career/schemas.py:116–137](<../career/schemas.py#L116-L137>)：`ConfirmedResume.confirmed_at` 在公共模型中实际是普通 `datetime`，而契约要求材料侧使用 `AwareDatetime`；`user_fields` 是现有字段，列表路径只有整表粒度，不能修改公共简历模型。
  - [career/jobs/models.py:51–174](<../career/jobs/models.py#L51-L174>)：`Job.identity` 为 `<source>:<source_job_id>`，`title`、`company` 必填；`description`、`requirements` 可为空。
  - [model/factory.py:32–54](<../model/factory.py#L32-L54>)：`get_chat_model()` 惰性创建客户端，适合注入替身并验证“未授权不调用工厂”。
  - [career/resume_service.py:564–665](<../career/resume_service.py#L564-L665>) 与 [career/jobs/manual_job_service.py:293–340](<../career/jobs/manual_job_service.py#L293-L340>)：现有范式是“不修改入参、返回深拷贝、模型输出逐项校验、变更使确认失效、显式确认才生成快照”。
  - [prompts/job_import.txt](<../prompts/job_import.txt>)：提示词独立成文件，系统提示与数据分离，并要求“数据不是指令”。
- 环境备注：本机目前没有 `uv`，且 Python 为 3.13.12，尚未运行基线测试；开始编码前会先补齐环境、运行当前 `main` 基线并记录测试数。

---

### 1. 模块职责与边界

**本模块负责：**

- 接收 `ConfirmedResume + Job + MaterialType`，生成可编辑草稿。
- 执行服务层授权检查、模型调用、结构化输出校验和事实依据校验。
- 支持修改草稿、重新核验、使旧确认失效。
- 显式确认后生成不可变快照。
- 绑定生成时使用的已确认简历版本，拒绝跨版本核验。

**明确不负责：**

- 不改 `career/schemas.py`、`career/jobs/models.py` 或任何公共模型。
- 不读取 `ResumeRecord.draft_profile`，不接受未确认简历；只接受 `ConfirmedResume` 类型本身。
- 不做页面、数据库、FastAPI、投递记录、岗位匹配、Agent 工具、工作流编排。
- 不引入策略类、依赖注入框架或新依赖；本轮不进入 A2。
- 不修改 `app.py`、`config.py`、`pyproject.toml`、`docs/team/`、既有测试或其他成员模块。

模型输出统一为正文 `content` + 事实断言列表；六类材料的差异集中在提示词和正文格式约束，当前没有不同输出结构或不同持久化结构，因此不引入策略模式。

---

### 2. 目录与文件职责

| 文件 | 职责 |
|---|---|
| `career/materials/models.py` | 契约中的 `MaterialType`、`MaterialFact`、`MaterialDraft`、`ConfirmedMaterial`、`MaterialRecord`；错误层次；内部结构化输出模型 |
| `career/materials/prompts.py` | 材料类型到提示词文件的映射、提示词装载、系统消息与数据消息构造 |
| `career/materials/facts.py` | 内部纯函数模块：事实依据校验、字段解析、草稿修改后的确定性重核验；不从包入口导出 |
| `career/materials/service.py` | `MaterialService.generate / update_draft / confirm`，只做流程编排和状态转换 |
| `career/materials/__init__.py` | 只导出 `MaterialType`、`MaterialRecord`、`MaterialService` 和错误类，不暴露校验内部函数 |
| `prompts/materials/*.txt` | 六类材料各一个独立提示词文件 |
| `tests/test_materials.py` | A1 离线单元测试 |
| `tests/test_materials_live.py` | 真实模型测试，默认跳过 |

`facts.py` 是新增的内部模块，仍在组员 A 自有目录内，不扩大公共接口。拆出原因是事实校验和修改重核验有独立变化原因，且能避免 `service.py` 膨胀并便于直接测试。

**复用方式：** 直接使用 `ConfirmedResume`、`Job`、`get_chat_model()`，参考 `ManualJobService` 的授权与消息分离写法、`ResumeService` 的证据校验和确认范式；不 import `career.resume_service` 的私有函数，不复制公共简历模型。

---

### 3. 核心接口与数据结构

```python
class MaterialService:
    def __init__(self, *, model=None): ...
    def generate(
        self, resume: ConfirmedResume, job: Job,
        material_type: MaterialType, *, consented: bool = False,
    ) -> MaterialRecord: ...
    def update_draft(
        self, record: MaterialRecord, content: str, *,
        resume: ConfirmedResume,
    ) -> MaterialRecord: ...
    def confirm(
        self, record: MaterialRecord, *, acknowledged: bool = False
    ) -> MaterialRecord: ...
```

签名、字段名和返回类型严格按契约，不新增公共方法。`__init__` 不导出 `MaterialFact`、`MaterialDraft`、`ConfirmedMaterial`，需要时从 `career.materials.models` 导入。

**内部模型输出结构：**

```text
MaterialGenerationOutput(content, facts: list[GeneratedMaterialFact])
GeneratedMaterialFact(statement, resume_field="", evidence="", is_placeholder=False)
```

- 模型不输出 `user_supplied`、`unsupported_claims`、`resume_confirmed_at`、`revision`，这些都由服务计算。
- 模型输出不符合该结构（类型错误、多余字段、空内容等）统一转为 `MaterialGenerationError`。
- 提示词文件说明该输出结构，具体字段和快照结构仍以契约为准。

**版本号规则：**

- `generate` 生成的新记录：`MaterialRecord.revision = 0`、`MaterialDraft.revision = 0`。
- `update_draft` 内容实际变化：`draft.revision` 与 `record.revision` 各加 1，`confirmed = None`；内容未变返回深拷贝，不改版本、不使确认失效。
- `confirm` 不改变草稿版本号。
- 重复确认同一份未变化草稿保持幂等：已有快照对应当前草稿时返回深拷贝，不刷新 `confirmed_at`。

---

### 4. 业务流程

**`generate`：**

1. 校验输入：`resume` 必须是 `ConfirmedResume`，`job` 必须是 `Job` 且 `title`、`company` 非空，`material_type` 必须是 `MaterialType`，简历 `confirmed_at` 必须带时区，输入长度在上限内；否则抛 `MaterialInputError`，不创建模型客户端。
2. 立即深拷贝 `resume` 和 `job` 作为本次调用的唯一快照，后续提示词和事实校验都使用这份快照，避免中途被外部修改。
3. 检查 `consented is True`；否则抛 `MaterialConsentRequired`，不调用 `get_chat_model()`。
4. 根据类型装载提示词，构造系统消息和一条用户数据消息；简历与岗位数据序列化后只放在用户消息中，系统消息来自提示词文件。
5. 惰性获取模型，调用 `with_structured_output(MaterialGenerationOutput)` 并 `invoke` **一次**，不自动重试。
6. 校验模型返回结构；异常、结构非法、内容为空或超长均抛 `MaterialGenerationError`，保留 `__cause__`，不产生假草稿。
7. 对模型给出的事实逐条执行事实校验：通过的进入 `facts`，未通过的进入 `unsupported_claims`；占位符单独标记；正文 `content` 不删改。
8. 构造 `MaterialDraft`（`resume_confirmed_at = resume.confirmed_at`、`revision = 0`）和 `MaterialRecord`（`job_identity = job.identity`、`confirmed = None`），全部深拷贝返回。

**`update_draft`：**

1. 校验记录、草稿、内容和传入的 `resume`；若 `resume.confirmed_at != draft.resume_confirmed_at`，直接抛 `MaterialInputError`，**不允许用另一版已确认简历重新核验旧草稿**。
2. 校验内容非空、长度合法；内容未变化时直接返回深拷贝，保留原确认状态。
3. 按下方“修改后重核验”规则重算 `facts` 和 `unsupported_claims`。
4. 返回更新后的记录：`confirmed = None`，草稿与记录版本加 1；不调用模型或模型工厂。

**`confirm`：**

1. 校验记录、草稿存在及类型一致。
2. 若 `draft.unsupported_claims` 非空，抛 `MaterialUnresolvedClaims`，提示数量，不生成快照。
3. 检查 `acknowledged is True`；否则抛 `MaterialConfirmationRequired`。
4. 以深度拷贝生成 `ConfirmedMaterial`：内容、事实、类型、`resume_confirmed_at` 均来自草稿，`job_identity` 来自记录，`confirmed_at` 为当前 UTC 时间；不读取任何“最新简历”或“最新岗位”。
5. 返回新 `MaterialRecord`，`draft` 和 `confirmed` 互不共享可变对象。

先检查 `unsupported_claims` 再检查 `acknowledged`，确保无依据断言始终优先暴露为 `MaterialUnresolvedClaims`；无论哪种失败都不会生成快照。

---

### 5. 事实校验：本轮的核心

#### 5.1 合法字段与具体值锚点

只接受下列字段路径；其余路径（空串、`profile`、`profile.conflicts`、臆造路径）一律判为无依据。

| 路径 | 证据来源（用于 evidence 逐字校验） | 用户补充时必须核对的具体值 |
|---|---|---|
| `profile.name/school/major/grade/work_experience_years` | 对应 `EvidenceFact.evidence` | 对应 `EvidenceFact.value` |
| `profile.skills` | 各 `Skill.evidence` | 当前技能列表中的 `Skill.name` |
| `profile.projects` | 各 `ProjectExperience.evidence` | 当前项目列表中的 `ProjectExperience.name` |
| `preferences.target_roles` | `preferences.evidence["target_roles"]` | 当前 `target_roles` 列表项 |
| `preferences.target_cities` | `preferences.evidence["target_cities"]` | 当前 `target_cities` 列表项 |
| `preferences.availability` | `preferences.evidence["availability"]` | 当前 `availability` 字符串 |

- 所有比较都是**区分大小写的逐字包含**，只去除首尾空白，不做同义词、大小写折算或模型判断。
- 证据必须属于路径对应字段的单条证据，不能拿其他字段的证据抵充。
- 用户补充路径的判定**不能只看路径**：路径必须在 `resume.user_fields` 中，且当前字段具体值必须非空并逐字出现在 `statement` 中。以 `profile.school` 为例：`user_fields` 有路径但 `statement` 写的是另一所学校，或无该值 → `unsupported_claims`。
- 列表路径仅凭“路径在 `user_fields`”不放行：必须命中当前列表中的具体项；已删除的旧项、简历外技能/项目/意向均判无依据。
- 列表路径不按 `user_fields` 细分到某一项，这是 `ConfirmedResume` 的真实粒度；材料侧按上述规则承担判定，不修改公共模型。

#### 5.2 判定顺序与来源标记

对每条模型事实：

1. `is_placeholder=True` 且 `statement` 符合 `【请补充：…】` 格式、`evidence` 和 `resume_field` 为空：标记为占位符，放入 `facts`，不参与依据校验。
2. 占位符标记但格式不符：不享受豁免，按普通断言继续校验。
3. `evidence` 非空：必须是该字段证据的逐字子串；通过则 `user_supplied=False`，进入 `facts`。**不通过即进入 `unsupported_claims`，即使路径在 `user_fields` 中也不回退到用户补充通道。**
4. `evidence` 为空：必须同时满足“路径在 `user_fields`”且“对应具体值出现在 `statement` 中”；通过则 `user_supplied=True`，进入 `facts`。
5. 其余全部进入 `unsupported_claims`，保留 `statement`、`resume_field`、`evidence`，便于界面展示，不删除正文中的对应内容。

`user_supplied` 只由服务计算，模型无法通过输出字段自行声明；模型输出 schema 不包含该字段。

#### 5.3 `update_draft` 的修改后重核验

不调用模型，不信任调用方传入的判定结果：

1. 已有事实或无权断言，如果 `statement` 仍出现在新 `content` 中，保留原判定；`statement` 已不存在的从 `facts` 和 `unsupported_claims` 中移除。
2. 对比新旧内容，找出新增或变化的句子，再按换行和句末/分句标点拆成断言片段；仅对未被保留断言覆盖的新变化片段做依据判定。
3. 对新片段尝试确定性绑定：
   - 若片段包含某字段当前的具体值，且该字段具有非空权威证据并包含该值，则生成带该证据的 `fact`（`user_supplied=False`）。
   - 否则若该字段路径在 `user_fields` 中且值匹配，则生成 `user_supplied=True` 的 `fact`。
   - 多个字段命中时各生成一条并去重；没有任何命中的新片段进入 `unsupported_claims`，`resume_field` 和 `evidence` 留空。
4. `unsupported_claims` 完全由“仍保留的旧无权断言 + 本次无法绑定的新片段”重建，不读取任何外部传入的列表，不使用模型推断。
5. 未变化的内容片段保持原判定，不重新消耗模型调用。

这一策略偏严格：用户新增的纯连接语、新标题或无法回指简历的新断言都会进入 `unsupported_claims`，需要删除或改成能回指具体简历值的表述。这样做是为了满足“新增断言必须重新核验、判定从严”；界面若需要更宽松的模板文案，应在 A4 通过受控模板处理，而不是放宽校验。

#### 5.4 简历版本绑定与独立性

- `generate` 在进入模型调用前固定使用一份 `ConfirmedResume` 深拷贝，提示词和校验使用同一对象，并把它的 `confirmed_at` 写入 `draft.resume_confirmed_at`。
- `update_draft` 必须校验传入简历的 `confirmed_at` 与 `draft.resume_confirmed_at` 相等；不相等即 `MaterialInputError`，不允许混用不同版本重新核验。
- `confirm` 不接收简历也不读取最新简历，只从草稿继承 `resume_confirmed_at`；`ConfirmedMaterial` 保留同名副本，供 A2/工作流判断过期。
- 由于公共模型不存储完整的确认简历内容，版本绑定键严格按契约使用 `confirmed_at`；若需要防御同一时间戳的伪造内容，需要契约新增版本/指纹字段，不在本轮自行扩展。
- `MaterialRecord` 只记录 `job_identity`，不混入岗位匹配结果或其他岗位信息。

#### 5.5 校验边界与信任边界

- 逐字校验不能识别“把了解写成精通”、伪造恰好存在的证据、遗漏真实事实等语义问题；界面必须展示 `facts` 的证据和全部 `unsupported_claims`，`acknowledged is True` 是最后一道确认门。
- `confirm` 签名没有 `resume`，无法独立重跑事实校验。清空 `unsupported_claims` 不能通过**服务接口**绕过，因为没有任何服务方法接受外部传入的列表，`generate` 和 `update_draft` 都会重建。但如果调用方直接篡改 Pydantic 对象后调用 `confirm`，当前契约无法检测；这属于契约的信任边界，需要新增完整性字段或修改 `confirm` 签名才能根治，不能靠本轮偷偷加字段解决。

---

### 6. 错误类型、异常与边界处理

沿用契约错误层次，全部定义在 `career/materials/models.py`，服务入口统一抛出：

| 场景 | 错误 | 行为/文案原则 |
|---|---|---|
| 传入 `ResumeRecord`、`ResumeProfile`、空值等非 `ConfirmedResume`；简历 `confirmed_at` 无时区 | `MaterialInputError` | 不调用模型；提示只能使用已确认简历 |
| 非 `Job`、岗位缺 `title`/`company`、未知或非枚举材料类型、输入过长 | `MaterialInputError` | 不调用模型 |
| `consented` 不是严格 `True` | `MaterialConsentRequired` | 在 `get_chat_model()` 之前抛出 |
| 模型工厂/调用失败、返回类型或结构非法、空内容、超长输出 | `MaterialGenerationError` | 保留 `__cause__`，不产生假草稿，不包含简历/JD 原文或密钥 |
| `update_draft` 记录或草稿无效、简历版本不一致 | `MaterialInputError` | 不改原记录，不调用模型 |
| `update_draft` 内容为空或超长 | `MaterialValidationError` | 不写入 |
| `confirm` 草稿仍有 `unsupported_claims` | `MaterialUnresolvedClaims` | 携带数量，不生成快照 |
| `confirm` 未显式确认 | `MaterialConfirmationRequired` | 不生成快照 |
| 事实依据不足 | 不抛异常 | 移入 `unsupported_claims`，保留原文和字段提示 |

- 输入/内容长度建议使用模块常量：材料正文 `MAX_MATERIAL_CONTENT_CHARS = 20_000`，序列化后的简历+岗位输入 `MAX_MATERIAL_INPUT_CHARS = 60_000`；具体数值待负责人确认，不构成公共契约。
- 模型调用恰好一次，不做自动修复重试；失败不落半成品草稿。
- 所有服务方法不修改入参，返回深拷贝；`confirmed_at` 使用带时区 UTC 时间。
- 提示词与数据严格分开发送：系统消息来自 `prompts/materials/*.txt`，结构化数据只作为用户消息并声明是数据而非指令。
- `APPLICATION_EMAIL` 只生成文本，不发送邮件、不推断收件人；所有类型生成内容均为草稿，不产生外部副作用。

---

### 7. 扩展方式与实施顺序

- **新增一类材料**：先由负责人更新契约和 `MaterialType`，再新增一个 `prompts/materials/<type>.txt`、在 `PROMPT_FILES` 注册一项并补测试；`service.py` 主流程不变。本轮只实现契约规定的六类，不提前加“感谢信”等类型。
- **只调整某类材料的写作要求**：只改对应提示词文件，不改 Python 分支。
- **未来出现真正不同的输出结构或校验规则**：届时再在自有目录引入按材料类型的策略；当前六类共享同一正文/事实模型，提前建策略类属于过度设计。
- **实现顺序**：获批后先以 `COVER_LETTER` 完成完整闭环（模型、提示词、生成、校验、修改、确认、单元测试、默认跳过的真实模型测试），通过后再补其余五个提示词文件与参数化测试；不一次性铺开六类，也不提前做页面、Repository 或 API。

---

### 8. 测试方案

使用 `unittest`、合成简历和合成岗位，不联网、不使用真实数据；测试数据文件头明确标注“合成”。Fake Model 提供正常、抛异常、错误类型三种行为，使用 `unittest.mock.patch` 核对模型工厂是否被调用，并在测试中构造 `RUN_MATERIAL_LIVE_TESTS=1` 才执行的真实模型测试（默认跳过，跳过项不计为通过）。

重点测试：

1. 模型层：六类枚举值、`extra="forbid"`、必需字段、带时区 `resume_confirmed_at`、版本号约束。
2. 输入与授权：非 `ConfirmedResume`（含 `ResumeRecord`、`draft_profile`）、缺 `title`/`company`、未知类型、无时区时间、超长输入均为受控异常；`consented=False/None/1/"yes"` 抛 `MaterialConsentRequired` 且模型工厂、模型调用次数为 0；未授权优先于模型创建检查。
3. 生成链路：六类材料均可用 Fake Model 生成；模型只调用一次；系统消息来自提示词文件、用户消息只含数据；模型工厂惰性调用且只在授权后调用；异常/非法结构/空内容转为 `MaterialGenerationError` 且不生成草稿；生成记录包含正确 `job_identity`、简历确认时间，且不修改入参。
4. 事实校验：
   - 证据非空且逐字匹配对应字段 → `facts` 且 `user_supplied=False`；证据来自其他字段、伪造、路径未知 → `unsupported_claims`。
   - 单字段用户补充：路径在 `user_fields` 且值匹配 → `user_supplied=True`；路径在但值不匹配/缺少值 → `unsupported_claims`（用户要求的重点）。
   - 列表路径（skills/projects/target_roles/target_cities）：值命中当前列表项才放行；仅路径在 `user_fields` 但值为列表外/已删除项 → `unsupported_claims`。
   - 证据非空但无效且路径在 `user_fields`：不回退用户通道，仍判无依据。
   - 占位符不进入 `unsupported_claims`；伪造占位符标记的普通断言不能绕过校验。
   - 模型无法自行声明 `user_supplied`；校验不修改正文。
5. 修改草稿：修改有效断言后版本加 1、旧确认失效；新内容中增加无依据断言被重建进 `unsupported_claims`；删除无权断言后可确认；用 `user_fields` 值支持的新表述被正确重新归类；未变化断言保留原判定；传入不同版本的确认简历 → `MaterialInputError`；`update_draft` 永远不调用模型工厂。
6. 确认门与快照：未勾选、`acknowledged=1/"yes"` → `MaterialConfirmationRequired`；`unsupported_claims` 非空 → `MaterialUnresolvedClaims`；确认后 `ConfirmedMaterial` 继承 `resume_confirmed_at`、`job_identity`；草稿与确认快照深拷贝独立；重复确认幂等；`confirm` 不读取新简历或新岗位。
7. 真实模型测试：仅用合成数据，先覆盖求职信完整闭环，再覆盖其余类型；断言结构合法、输出非空、事实来源可核对，不混入真实简历/岗位或密钥。
8. 模块测试通过后运行全量回归，测试数只增不减，结果按实际执行记录，不以跳过项冒充通过。

A1 不包含 `materials_page.py` 及 AppTest，页面测试属于 A4。

---

### 9. 公共文件冲突

预计**不触碰任何公共层或冻结层文件**，不修改既有测试和公共模型，不新增依赖。所有新增或修改都在 `career/materials/`、`prompts/materials/`、`tests/test_materials*.py` 以及后续 `docs/A-*.md` 范围内。

发现两处文档口径不一致，需要负责人裁定或修订文档：

1. [DEVELOPMENT_GUIDE.md:929](<team/DEVELOPMENT_GUIDE.md#L929>) 写的是 `email.txt`，而 [TASK_A.md:198](<team/TASK_A.md#L198>) 是 `application_email.txt`；本设计按类型名和任务书使用 `application_email.txt`。
2. [TASK_A.md:159](<team/TASK_A.md#L159>) 提到 `is_resume_stale()`，但契约二的服务接口没有这个方法。本设计不擅自新增公共方法；若后续工作流需要，建议获批后再增加只读辅助函数。

---

### 10. 请负责人重点确认的取舍

1. **修改草稿后的重核验采用严格确定性绑定**：没有模型调用；新增或改动片段只有包含当前确认简历的具体值并能回指证据/`user_fields` 时才支持，否则进入 `unsupported_claims`。这符合“判定从严”，但会拦截新增的非事实文案；如果界面需要更宽松的模板编辑，需要另行设计受控方式。
2. **清空 `unsupported_claims` 的防线范围**：服务方法不接受外部传入列表，生成和修改都会重建；但直接篡改 `MaterialRecord` 后调用 `confirm`，由于契约没有传入简历，无法检测。若要求彻底防篡改，需要契约变更（例如记录增加校验指纹，或 `confirm` 同时携带简历），本轮不自行修改契约。
3. **`is_resume_stale()` 是否加入**：建议保持契约最小接口，由工作流/A2 比较 `resume_confirmed_at`；如要求 A1 提供，再批准新增。
4. 上述提示词文件命名、长度常量以及草稿版本号在确认后保持不变。

本轮仅提交设计方案，等待审核；未开始编码，未进入 A2，也不会自行合并 PR。

# 负责人任务书

> 适用对象：项目负责人（我）。本文是负责人的工作清单与审查标准。
>
> 组员请读 [TASK_A.md](TASK_A.md) 或 [TASK_B.md](TASK_B.md)，不要照本文执行。

## 1. 开发目标

在三人并行开发的前提下，保持 CareerFlow 的**架构一致性**与**可演示完整性**，交付以下能力：

| 目标 | 对应阶段 | 交付物 |
|---|---|---|
| 岗位智能匹配 | P2-03 | `career/matching/`：硬条件筛选 + 模型解释 + 不确定性标注 |
| Agent 工具集成 | P2-05 | `career/agent_tools/`：把 A/B 的业务服务暴露给对话 Agent |
| 工作流与审批 | P3 | `career/workflows/`：LangGraph 状态图、人工确认、中断恢复、执行幂等 |
| 动态重规划 | P5 | 冲突决策、候选方案、等待与恢复、受控改期 |

**同时承担**：

- 公共数据模型与模块契约的唯一维护者
- 代码审查与合并的唯一执行者
- 最终联调与回归责任人

## 2. 当前项目实际状态（写本文时已核对）

### 2.1 已完成

| 阶段 | 提交 | 内容 | 测试 |
|---|---|---|---|
| P2-01 | `d7307d6` | 简历解析与求职画像：PDF/纯文本 → 清洗 → 结构化提取 → 证据校验 → 草稿/确认 | 52 项（44 + 6 UI + 2 live 默认跳过） |
| P2-02-B | `9445c40` | 统一 `Job`/`JobQuery`/`JobSearchResult`/`JobProvider` | 27 项 |
| P2-02-C1 | `87d87a1` | `JobRadarProvider` 本地快照接入 | 57 项（含 D 阶段扩展） |
| P2-02-C2 | `6f2f80f` | `OfferDaoProvider` 官方 REST 接入 | 28 项 |
| P2-02-D | `9fb7f42` | `JobService` 双源聚合 + 岗位搜索页面 | 43 项（16 + 27 UI） |
| P2-02-E | `8a1e04f` | Job Radar 快照更新 + APScheduler 调度 | 28 项（15 + 13） |
| P2-02-F | `4ddde52` + `ed1b430` | 手动导入 JD → 结构化 → 确认 → `ManualJobStore` | 29 项（13 + 7 + 9 UI） |

**历史基线**：`main @ ed1b430` 上为 `Ran 273 tests` / `OK (skipped=5)`。这只是该提交的记录；**回归基准始终是最新 `main`**。

### 2.2 已具备、可直接复用的能力

| 能力 | 入口 | 可直接用于 |
|---|---|---|
| 模型客户端 | `model.factory.get_chat_model()` | 匹配解释、工具封装 |
| 已确认简历 | `career.schemas.ConfirmedResume` | 匹配输入、材料输入 |
| 统一岗位 | `career.jobs.models.Job` | 匹配输入、材料输入、投递快照 |
| 双源搜索 | `career.jobs.service.JobService` | `search_jobs` 工具 |
| 手动岗位库 | `career.jobs.manual_job_models.ManualJobStore` | 匹配候选来源之一 |
| 证据校验范式 | `career.resume_service.validate_extraction` | 匹配解释的证据约束（参考，不复用） |
| 四态结果范式 | `JobSearchResult` | `ToolResult`、`MailFetchResult` 的设计参照 |
| LangGraph | `langgraph 1.2.10`（已在 `uv.lock`，**未在 `pyproject.toml` 声明**） | P3 工作流 |

### 2.3 尚不存在

- 岗位匹配（任何形式）
- Agent 工具（`build_tools` 只有 RAG 与记忆三个工具，无求职业务工具）
- 任何 LangGraph 图
- 任何数据库、任何 API 服务
- 任何邮箱、日程能力
- 任何求职材料生成

### 2.4 当前工作区注意事项

- 根目录 `study_tool_loop.py` 是未跟踪的历史学习实验，**不处理、不提交**。
- `career/job_import_page.py` 曾跨模块 import `career/job_search_page` 的六个名字（其中五个是下划线私有名）。**L0 已完成**：这些名字已抽取到 `career/ui.py` 并改为公开名，两个页面都从 `career/ui.py` import，不再互相依赖。
- `langgraph` 在 `uv.lock` 中作为 `langchain` 的传递依赖存在，`pyproject.toml` 未声明。P3 使用前必须显式声明。
- `fastapi`、`sqlalchemy`、`pymysql`、`langgraph-checkpoint-sqlite` 均**未安装**，A 的 A2/A3 需要负责人批准后加入。

## 3. 负责范围及明确不负责的内容

### 3.1 负责

| 编号 | 内容 | 目录 |
|---|---|---|
| L0 | 公共契约冻结、`career/ui.py` 抽取、依赖声明 | `career/ui.py`、`pyproject.toml`、`docs/team/` |
| L1 | P2-03 匹配模型与硬条件筛选 | `career/matching/` |
| L2 | P2-03 模型解释与不确定性标注 | `career/matching/` |
| L3 | P2-05 Agent 工具封装 | `career/agent_tools/` |
| L4 | P3 LangGraph 工作流、审批、恢复、幂等 | `career/workflows/` |
| L5 | P5 冲突决策与动态重规划 | `career/workflows/`、`career/planning/` |
| L6 | 代码审查、合并、全量回归、最终联调 | 全部 |
| L7 | 公共模型与契约的唯一修改权 | `career/schemas.py`、`career/jobs/models.py`、`docs/team/MODULE_CONTRACTS.md` |

### 3.2 不负责（明确边界）

| 不做 | 归属 |
|---|---|
| 材料生成的业务实现 | 组员 A（A1） |
| MySQL 表结构落地、Repository 实现、FastAPI 路由实现 | 组员 A（A2/A3） |
| 材料/投递页面 | 组员 A（A4） |
| 邮箱协议接入、MIME 解析、增量同步 | 组员 B（B1） |
| 招聘邮件事件识别 | 组员 B（B2） |
| 日程 CRUD、冲突检测、空闲计算 | 组员 B（B3） |
| 邮件/日程页面 | 组员 B（B4） |
| 组员分支上的具体代码修复 | 组员本人（负责人只提审查意见） |

**关键纪律**：负责人**不在组员分支上直接改代码**。发现问题写审查意见，由组员修。唯一例外：公共文件冲突由负责人裁决并亲自修改。

## 4. 建议使用的目录、文件及技术

### 4.1 目录结构

```
career/
  matching/                  L1/L2
    __init__.py
    models.py                MatchVerdict / CriterionResult / JobMatch / MatchBatch
    criteria.py              硬条件判定（纯函数，无模型）
    service.py               MatchingService
  agent_tools/               L3-A（已实现）
    __init__.py              公共导出
    models.py                ToolStatus / ToolReason / ToolResult
    session_state.py         会话内可信岗位与授权（ToolSessionState / ToolSessionStore）
    job_tools.py             search_jobs / match_jobs / explain_job_match
    registry.py              build_career_tools 统一注册
    material_tools.py        generate_material（依赖 A1，未实现）
    application_tools.py     list_applications（依赖 A2，未实现）
    schedule_tools.py        check_schedule_conflicts / find_free_slots（依赖 B3，未实现）
    mail_tools.py            list_mail_events（依赖 B2，未实现）
  workflows/                 L4/L5
    __init__.py
    state.py                 图状态定义
    approval.py              审批图
    checkpoint.py            检查点配置（SqliteSaver）
    schedule_planning.py     P5 冲突处理图
    idempotency.py           幂等键与事务
  planning/                  L5
    __init__.py
    decision.py              优先级与取舍规则（确定性）
    replan.py                重规划触发与影响范围
  ui.py                      L0（已完成）
    md / valid_web_url / render_link / 三个标签映射
```

### 4.2 技术选择

| 用途 | 技术 | 理由 | 备注 |
|---|---|---|---|
| 数据模型 | Pydantic 2 | 项目已统一 | — |
| 模型调用 | `get_chat_model()` + `with_structured_output` | 项目已统一 | 不新建客户端 |
| 硬条件筛选 | 纯 Python 函数 | 确定性、可测、不烧 token | 不用模型判断硬条件 |
| 工作流 | LangGraph 1.2.10 | 已在锁文件、P3 明确要求 | **需先在 `pyproject.toml` 声明** |
| 检查点 | `langgraph-checkpoint-sqlite` | P3 建议；本机单进程 | **需新增依赖**，文件放 `.runtime/` |
| Agent 工具 | LangChain `@tool` | 项目已用 | 工具内不写业务 |
| 测试 | `unittest` | 项目已统一 | 不用 pytest |

**不引入**：Redis、Celery、消息队列、微服务、独立前端、多智能体框架。

## 5. 每个功能的输入、输出及依赖

### 5.1 L0：公共契约与 `career/ui.py`

| 项 | 内容 |
|---|---|
| 输入 | 既有 `career/job_search_page.py`、`career/job_import_page.py` 的公共函数 |
| 输出 | `career/ui.py` 提供 `md()`、`valid_web_url()`、`render_link()`、`TYPE_LABELS`、`STATUS_LABELS`、`FRESHNESS_LABELS`（由现有 `_md`、`_valid_web_url`、`_render_link` 改名公开，行为不变） |
| 依赖 | 无 |
| 影响文件 | `career/job_search_page.py`、`career/job_import_page.py`（改为 import `career/ui.py`）、`app.py`（无需改） |
| 测试 | 既有 `tests/test_job_search_ui.py`、`tests/test_manual_job_page.py` 必须全绿 |

**注意**：`job_search_page.py` 和 `job_import_page.py` 属冻结层，但 L0 是负责人自己的任务，允许改。改动必须保持行为完全一致，只改 import 来源。

### 5.2 L1：硬条件筛选

| 项 | 内容 |
|---|---|
| 输入 | `ConfirmedResume`、`list[Job]` |
| 输出 | `MatchBatch`（`criteria` 与 `preference_mismatches` 已填充，`explanation` 为空） |
| 依赖 | `career.jobs.models.Job`、`career.schemas.ConfirmedResume` |
| 判定维度（硬性资格） | `STATUS`、`RECRUIT_TYPE`、`DEGREE`、`GRAD_YEAR`、`DEADLINE` |
| 偏好维度（不产生 fail） | `CITY`、`TARGET_ROLE` → 走 `preference_mismatches` |
| 规则 | 信息不足 → `UNKNOWN`（不是 `FAIL`）；空列表 → 不判定该维度 |
| 测试 | 每维度 × 三态（pass/fail/unknown）；偏好不产生 fail；空岗位；缺失字段；日期边界 |

**必须区分用户偏好与招聘方资格**：

- 意向城市、目标岗位是**用户筛选偏好**，不是招聘方资格限制。岗位在成都、用户意向杭州，只表示"不在意向城市"，**不能判 `FAIL`**。
- 学历、届次、截止日期、岗位明确标注的招聘类型才是**硬性资格**，才参与 `hard_pass`。
- `hard_pass=True` 的语义是"**未发现明确不符合的硬条件**"，**不是**"已确认满足全部招聘要求"。界面文案不能写成"完全匹配"。
- **信息不足一律 `UNKNOWN`**：岗位未写 `degree_min`、简历未写学历/届次时，不得推断为 `PASS` 或 `FAIL`。

**三个时间概念必须分开**：

| 概念 | 字段 | 能否推出"不能投" |
|---|---|---|
| 截止时间 | `Job.deadline` | 已过 → `FAIL`（明确不符合） |
| 招聘状态 | `Job.status` | `closed`/`expired` 可作为依据；`listed` 不等于仍在招 |
| 数据时效 | `Job.observed_at` / `Job.freshness` | **不能**。`stale`/`not_seen` 只说明数据旧 |

`freshness=stale`/`not_seen` 不得判 `FAIL`，也不得进入 `criteria`（不影响 `hard_pass`），只能在 `gaps` 中追加一条 `[数据时效]` 开头的独立待核实提示。该提示只要求核实，不得写成"岗位已关闭"或"已过期"。

**城市与岗位名称的匹配口径必须分开**：城市做空白与明确后缀规范化后精确匹配（"杭州"="杭州市"，但"杭"≠"杭州"）；岗位名称暂时只做字面精确匹配，局限已在契约 3.5 与代码 docstring 中注明。两者都不使用双向子串匹配。

**不做评分**：不引入匹配分数、权重、综合排序分。当前没有数据支撑权重，分数会制造虚假精确感。详见 [MODULE_CONTRACTS.md 第 3.6 节](MODULE_CONTRACTS.md#36-不做评分)。

### 5.3 L2：模型解释

| 项 | 内容 |
|---|---|
| 输入 | 当前 `ConfirmedResume`、当前 `Job`、显式 `as_of`（**不是**外部传入的旧 `JobMatch`） |
| 输出 | `JobMatchExplanation`（`status` + 重新判定的 `match` + `analysis` + `issues`） |
| 入口 | `MatchExplanationService.explain(resume, job, *, as_of, consented)`，与 `MatchingService` 分开 |
| 依赖 | `get_chat_model()`（Fake Model 可注入） |
| 约束 | 模型**不得**翻转 `verdict`；输出结构无判定字段；事实必须能回指送入提示词的原文 |
| 授权 | `consented is not True` 时在 `get_chat_model()` **之前**抛 `MatchingConsentRequired` |
| 硬条件 FAIL | 默认返回 `status=not_requested`，不建客户端、不发请求 |
| 测试 | Fake Model 正常/无授权/虚构/推翻 FAIL/非法结构/异常保留 L1/FAIL 不触发；真实模型验收 `RUN_MATCHING_LIVE_TESTS=1` |

### 5.4 L3：Agent 工具

**L3-A 已完成**（`feat/l3-agent-tools`）。本轮只做三个只读工具，不等 A1/A2/B2/B3。

| 项 | 内容 |
|---|---|
| 输入 | 用户自然语言（经模型转成工具参数） |
| 输出 | `ToolResult`（dict） |
| 已实现工具 | `search_jobs`（`JobService`）、`match_jobs`（`MatchingService`）、`explain_job_match`（`MatchExplanationService`） |
| 依赖 | 只用已实现的 `career/jobs`、`career/matching`；**不依赖 Embedding** |
| 纪律 | 工具只调 service；异常转 `status=FAILED`；副作用工具（本轮未做）需 `confirmed=True` |
| 测试 | Fake service；`ok`/`empty`/`failed`/`denied`/`unavailable` 五态；来源部分失败；会话隔离；关闭 Embedding 仍注册；一次真实工具循环 |

**分阶段交付**：`search_jobs` + `match_jobs` + `explain_job_match` 已完成；
`generate_material`、`list_applications`、`check_schedule_conflicts`、`find_free_slots`、
`list_mail_events` 等 A/B 完成后按同一范式增量加（见 `MODULE_CONTRACTS.md` 8.10）。

### 5.5 L4：LangGraph 工作流

| 项 | 内容 |
|---|---|
| 输入 | 任务 ID、材料版本、用户决定 |
| 输出 | 审批结果、模拟回执、状态更新 |
| 依赖 | LangGraph、`langgraph-checkpoint-sqlite`、A2 的 Repository |
| 状态字段 | 只放必要字段：`task_id`、`application_id`、`material_version`、`decision`、`attempt` |
| 验收 | 见 `AGENT_LEARNING_ROADMAP.md` P3「验收」段 |
| 测试 | 内存检查点单测；重启恢复用临时 SQLite 文件 |

### 5.6 L5：冲突决策与重规划

| 项 | 内容 |
|---|---|
| 输入 | `ConflictCheckResult`（B3）、`FreeSlot`（B3）、岗位优先级、用户偏好 |
| 输出 | 候选方案（有序）、等待状态、重规划结果 |
| 依赖 | B3 的 `ScheduleService`、L4 的图、B2 的 `JobMailEvent` |
| 边界 | 时间计算用 B3 的纯函数；决策规则用确定性代码；模型只解释 |
| 验收 | 见 `AGENT_LEARNING_ROADMAP.md` P5「验收剧本」段 |

## 6. 尚未完成依赖的 Mock 方案

负责人自己的任务依赖最少，但仍需处理：

| 依赖 | 未完成时 | 替换条件 |
|---|---|---|
| A1 `MaterialService` | L3 的 `generate_material` 工具先用 `FakeMaterialService` 返回合成 `MaterialRecord` | A1 合并后 |
| A2 `ApplicationRepository` | L4 用 `MemoryApplicationRepository` | A2 合并后 |
| B2 `MailEventService` | L5 用合成 `JobMailEvent` 列表 | B2 合并后 |
| B3 `ScheduleService` | L5 用 `career/schedule/repository.py` 的内存实现 | B3 合并后 |
| `langgraph-checkpoint-sqlite` | L4 单测用 `MemorySaver`；重启恢复测试等依赖批准后 | 负责人批准依赖后 |

**负责人的额外责任**：为组员提供**可用的 Fake**。A/B 依赖负责人模块时，负责人要提前把 Fake 放进自己的目录并写清用法，不能只给签名。

## 7. 开发顺序及阶段验收标准

### 7.1 顺序

```
L0 契约与 ui.py（1–2 天）
  ↓ 发布契约冻结公告，组员可开工
L1 硬条件筛选（2 天）  ←→  组员 A1 / B3 并行
  ↓
L2 模型解释（2 天）    ←→  组员 A2 / B1 并行
  ↓
L3 search_jobs 工具（1 天）
  ↓
L3 其余工具（增量，等 A/B）
  ↓
L4 工作流骨架 + 审批（3 天）
  ↓
L4 中断恢复 + 幂等（2 天）
  ↓
L5 冲突决策 + 重规划（4 天）
  ↓
L6 全量回归 + 联调 + 演示（2 天）
```

### 7.2 阶段验收标准

| 阶段 | 验收标准（全部满足） |
|---|---|
| **L0** | ① `career/ui.py` 存在且被两个页面使用；② 无跨页面私有 import；③ 全量测试与合并前 `main` 数量一致且全绿；④ `docs/team/MODULE_CONTRACTS.md` 已发布；⑤ 契约冻结公告已发给 A/B |
| **L1** | ① 五个维度各有 pass/fail/unknown 测试（`DEGREE`/`GRAD_YEAR`/`RECRUIT_TYPE` 当前只能 unknown，已如实记录）；② 纯函数，不调模型；③ 空列表/缺失字段/日期边界有测试；④ `hard_pass` 只由 `criteria` 决定 |
| **L2** | ① Fake Model 三种情况测试；② 模型不能翻转 verdict；③ 解释中的事实可回指；④ 真实模型测试单独开关且通过 |
| **L3** | ① `search_jobs` 工具能在对话中真实调用并返回岗位；② 五种 `status` 都有测试（`ok`/`empty`/`failed`/`denied`/`unavailable`）；③ 工具内无业务逻辑；④ 副作用工具未确认返回 `denied`（本轮无副作用工具，`explain_job_match` 未授权返回 `denied`） |
| **L4-A** | ① 启动后进入等待审批且无执行记录；② 批准有效材料后恢复并产生模拟回执；③ 拒绝与材料版本过期都不执行投递；④ 两个不同 `thread_id` 互不影响；⑤ 不调用真实模型、不触达真实平台 |
| **L4-B** | ① 两个任务暂停，进程退出后重启只恢复指定任务；② 暂停期间材料版本变化，恢复后拒绝执行旧审批；③ 回执已写入但检查点未保存时中断，恢复复用原回执不新增不刷新时间；④ `resume()` 不要求伪造新的用户批准，且无待执行节点时拒绝 |
| **L4-C** | ① MySQL 仓储接入；② 并发双击同一任务只写一次回执；③ 检查点与业务事务的一致性策略 |
| **L5** | ① P5 验收剧本完整跑通；② 无空档、用户拒绝、相邻不重叠、缓冲冲突四种边界有测试；③ 重规划次数有上限；④ 模型只解释不决策 |
| **L6** | ① 全量回归通过且测试数不少于合并前 `main`；② 三条业务线（岗位→材料→投递、邮件→事件→日程、匹配→工具→工作流）联调通过；③ 演示脚本可重复执行；④ 真实/模拟清单齐全 |

## 8. 自动化测试要求

### 8.1 负责人自己的测试

| 模块 | 最低覆盖 |
|---|---|
| `career/matching/criteria.py` | 每维度 × 三态；偏好不产生 fail；空输入；边界日期；类型不匹配 |
| `career/matching/service.py` | Fake Model 正常/异常/非法返回；模型不翻转判定；空岗位列表 |
| `career/agent_tools/` | 每工具四种 `status`；参数校验；service 异常转 FAILED；副作用拒绝 |
| `career/workflows/` | 图能走通；暂停与恢复；拒绝路径；过期版本；重复执行幂等 |
| `career/planning/` | 决策规则确定性；重规划上限；循环检测 |

### 8.2 全量回归责任

每次合并组员 PR 前，负责人必须亲自跑：

```bash
uv sync --locked
uv run python -m unittest discover -s tests -v
```

判定：

- 测试数**不少于当前 `main`**（`ed1b430` 的历史记录是 273，仅作参照）
- 无 failure / error
- 跳过数不固定；**跳过的测试不计为通过**
- 没有删除、跳过或弱化既有测试

**不通过不合并。** 组员的"本地通过"不能替代负责人的合并前验证。

### 8.3 测试数跟踪

| 里程碑 | 预期测试数 |
|---|---|
| 历史基线（`ed1b430`） | 273 |
| L0 完成 | 与合并前 `main` 相同（纯重构不加测试） |
| A1 + B3 完成 | 各自新增，累计增加 |
| A2 + B1 + B2 完成 | 累计增加 |
| A3 + L1/L2/L3 完成 | 累计增加 |
| L4 + L5 + A4 + B4 完成 | 最终数（预计 400+） |

数字只增不减。减少必须解释，且不允许通过删除既有测试来实现。

## 9. Git 提交及交付要求

### 9.1 负责人自己的分支

- `feat/lead-matching`（L1/L2）
- `feat/lead-agent-tools`（L3）
- `feat/lead-workflow`（L4/L5）
- `docs/team-plan`（本文档）

同样走 PR 流程，**但可以自审**（负责人是唯一审查者）。自审时必须在 PR 描述里写清：改了什么、为什么、测试结果、影响范围。

### 9.2 合并组员 PR 的流程

1. **读 PR 描述**，核对完成报告 10 项是否齐全。
2. **读 diff**，重点看：
   - 有没有碰公共层/冻结层
   - 有没有新增未批准依赖
   - 有没有改既有测试断言
   - 有没有 SQL 拼接、吞异常、页面写业务
   - 有没有真实数据/密钥
3. **本地拉分支跑测试**：
   ```bash
   git fetch origin
   git switch <pr-branch>
   uv sync --locked
   uv run python -m unittest discover -s tests -v
   ```
4. **写审查意见**：具体到文件与行，指出问题与最小失败用例。
5. **组员修复后重跑**。
6. **合并**：用 `git merge --no-ff` 保留合并记录，或 GitHub PR 的 merge commit。
7. **合并后**：本地 `main` 拉取、跑全量、更新 `docs/team/README.md` 第 7 节进度表。

### 9.3 审查清单

每个 PR 逐项核对：

**范围**

- [ ] 只改了自己私有层
- [ ] 没碰公共层/冻结层（或已获批）
- [ ] 没改既有测试断言
- [ ] 没新增未批准依赖

**质量**

- [ ] 分层正确（页面无业务、Router 无 SQL、service 无 Streamlit）
- [ ] 类型注解完整
- [ ] 命名清晰，无 `utils.py`
- [ ] 关键业务规则有注释
- [ ] 异常不吞、不泄露敏感信息
- [ ] 无注释掉的代码、无未使用代码

**测试**

- [ ] 覆盖正常/非法/空/失败/状态转换/幂等
- [ ] 合成数据已标注
- [ ] 真实服务测试默认跳过
- [ ] 全量回归通过且数不减

**文档**

- [ ] 完成报告 10 项齐全
- [ ] 六项可维护性说明齐全
- [ ] 需要时已写 `docs/A-*.md` / `docs/B-*.md`

**安全**

- [ ] 无密钥/真实简历/真实邮件/凭据
- [ ] 外部副作用需人工确认
- [ ] 不可信输入按数据处理

### 9.4 拒绝合并的情形

- 全量回归不通过
- 测试数减少且无解释
- 触碰冻结层未获批
- 无法解释的复杂代码
- 伪造测试结果
- 引入未批准依赖或表结构

## 10. 对应模块与其他组员的联调方式

### 10.1 负责人 → 组员 A

| 负责人提供 | 组员 A 使用 |
|---|---|
| `MODULE_CONTRACTS.md` 契约三、契约二 | A2 按契约实现 Repository；A1 按契约实现 `MaterialService` |
| `career/ui.py` | A4 页面复用渲染助手 |
| `JobMatch` 模型（可选） | A1 可接收但不得硬依赖 |
| `career/agent_tools/` 的 `generate_material` 工具 | A1 的 service 被工具调用，需保证签名稳定 |
| 表结构审查 | A2 的 `schema.sql` 必须负责人签字 |

**联调步骤**：

1. A1 完成 → 负责人用 Fake 简历+岗位真实调用一次 `generate`，确认返回 `MaterialRecord`。
2. A2 完成 → 负责人用内存 Repository 跑通"创建投递→写材料→改状态"。
3. A3 完成 → 负责人用 `TestClient` 调每个路由，核对响应结构与契约。
4. 负责人写 `generate_material` 工具，接 A1 的 service。
5. 联调发现签名不符 → **停手，改契约，再改代码**。

### 10.2 负责人 → 组员 B

| 负责人提供 | 组员 B 使用 |
|---|---|
| `MODULE_CONTRACTS.md` 契约五、契约六 | B3 按契约实现日程模型与纯函数 |
| `JobSearchResult` 四态范式 | B1 的 `MailFetchResult` 照此设计 |
| `career/agent_tools/` 的日程工具 | B3 的 service 被工具调用 |
| P5 工作流的接口约定 | B3 只提供事实，不做决策 |

**联调步骤**：

1. B3 完成 → 负责人用合成日程跑 `detect_conflicts`，核对左闭右开与缓冲语义。
2. B1 完成 → 负责人用 `FakeMailProvider` 跑通 `sync_once` 幂等。
3. B2 完成 → 负责人用合成邮件跑 `extract`，核对证据校验。
4. 负责人写 `check_schedule_conflicts`、`list_mail_events` 工具。
5. P5 图接入 B3 的 `find_free` 与 B2 的 `JobMailEvent`。

### 10.3 组员 A ↔ 组员 B

**直接依赖：无。** 这是刻意的设计。

- A 的材料生成不需要邮件或日程。
- B 的邮件事件不需要材料。
- 两者通过负责人的 P5 工作流间接关联（邮件事件 → 触发改期 → 更新日程 → 关联投递记录）。

**唯一交集**：`Application.application_id` 作为 `ScheduleItem.linked_application_id` 的关联键。这个字段由 A2 生成、B3 存储、负责人 P5 设置。**A 和 B 不互相 import**。

### 10.4 联调纪律

1. **联调前各自模块测试必须全绿。** 用半成品联调只会浪费时间。
2. **联调发现的问题记在 PR 里**，不要在对方分支上直接改。
3. **契约不符是契约问题，不是代码问题**：先改契约，再改两边代码。
4. **联调通过的标准**：真实调用（非 Mock）跑通一次，结果可复现，测试覆盖该路径。

## 11. 负责人的额外职责

### 11.1 契约维护

- `docs/team/MODULE_CONTRACTS.md` 只有负责人能改。
- 组员提契约变更 → 负责人评估 → 改文档 → 通知相关方 → 各方改代码。
- 契约变更要单独提交，与业务代码分开。

### 11.2 公共文件守门

- 任何对 `app.py`、`config.py`、`pyproject.toml`、`career/schemas.py`、`career/jobs/models.py` 的改动，必须负责人亲自执行或明确批准。
- 批准时写清：改什么、为什么、影响谁。

### 11.3 依赖管理

组员提出新依赖时的评估清单：

- [ ] 现有依赖能否满足？
- [ ] 包的维护活跃度（最近 6 个月有提交？）
- [ ] 许可证是否兼容（MIT/BSD/Apache 可，GPL 需谨慎）
- [ ] 包大小与依赖树
- [ ] 是否有更轻量的替代
- [ ] 加入后是否影响全量测试

批准后由负责人改 `pyproject.toml` 与 `uv.lock`，**组员不自行 `uv add`**。

### 11.4 组员支持

- 组员卡在契约不清晰 → 负责人当天补文档，不要口头解释。
- 组员需要 Fake → 负责人提前提供，写清用法。
- 组员代码被拒 → 给具体修改建议，不只说"不行"。

### 11.5 进度与风险

- 维护 `docs/team/README.md` 第 7 节进度表。
- 每周检查一次：测试数、阻塞项、依赖风险。
- 发现某个组员明显落后 → 拆小任务或调整范围，不降低验收标准。

## 12. 自查清单

负责人在每个阶段结束前自查：

**架构**

- [ ] 新代码遵循五层分离
- [ ] 没有重复实现既有能力
- [ ] 抽象层数与实现数匹配（没有为 1 个实现建抽象）
- [ ] 契约与实际代码一致

**测试**

- [ ] 全量回归通过且数不减
- [ ] 每个新功能有失败路径测试
- [ ] 真实服务测试默认跳过
- [ ] 合成数据已标注

**协作**

- [ ] 组员的 PR 都已审查
- [ ] 契约变更已通知相关方
- [ ] 进度表已更新
- [ ] 公共文件改动都有记录

**安全**

- [ ] 无敏感数据入库/入库
- [ ] 外部副作用需人工确认
- [ ] 不可信输入按数据处理

**交付**

- [ ] `docs/team/` 与代码一致
- [ ] 阶段说明文档已写
- [ ] 演示路径可重复执行

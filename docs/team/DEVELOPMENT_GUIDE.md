# CareerFlow 公共开发规范

本规范对负责人、组员 A、组员 B **同等生效**。所有代码、测试、文档提交前都要按本规范自查。

CareerFlow 不只用于比赛，还要作为个人求职项目长期维护。因此判断一份代码是否合格的标准不是"能跑通"，而是**负责人能否读懂、审查、在半年后继续扩展**。

> 与本文冲突的临时想法一律以本文为准。确有必要突破某条规则时，先提变更方案（见 [第 4.6 节](#46-公共文件变更流程)），获批后把规则本身改掉，而不是私下破例。

## 目录

1. [软件设计原则](#1-软件设计原则)
2. [代码与目录所有权](#2-代码与目录所有权)
3. [Git 协作规则](#3-git-协作规则)
4. [AI 编程约束与设计前置](#4-ai-编程约束与设计前置)
5. [代码结构要求](#5-代码结构要求)
6. [代码质量要求](#6-代码质量要求)
7. [测试规范](#7-测试规范)
8. [安全与业务边界](#8-安全与业务边界)
9. [可维护性与扩展性说明](#9-可维护性与扩展性说明)
10. [组员 A 专项要求](#10-组员-a-专项要求)
11. [组员 B 专项要求](#11-组员-b-专项要求)
12. [交付与自查清单](#12-交付与自查清单)

---

## 1. 软件设计原则

### 1.1 项目已经形成的设计理念

先读真实代码，再谈原则。以下五个既有实现是本项目的**参照样板**，新模块应当延续它们的风格，而不是另起一套：

| 既有实现 | 位置 | 体现的理念 | 新模块怎么延续 |
|---|---|---|---|
| `ResumeParser` 抽象 + `PdfParser` 实现 | `career/parsers/base.py`、`career/parsers/pdf.py` | 面向接口编程：格式差异封装在策略里，上层只调 `parse(bytes) -> str` | 邮箱协议差异同理，用 `MailProvider` 抽象，`ImapMailProvider` 实现 |
| `ParserFactory` | `career/parsers/factory.py` | 工厂按后缀选策略，新增格式只 `register` 一行，业务层不写 `if suffix == ".pdf"` | 新增邮箱来源不写 `if provider == "imap"` |
| `JobProvider` 抽象 | `career/jobs/provider.py` | 最小接口：只有一个 `search`；失败用四态结果表达，不用异常让上层猜 | 日程/邮件服务不要造"万能接口"，只暴露当前真正被调用的方法 |
| `JobService` | `career/jobs/service.py` | 组合与隔离：单来源异常不污染另一来源；不跨来源去重 | 材料生成多来源（简历/岗位）时同样隔离失败 |
| `ResumeService` / `ManualJobService` | `career/resume_service.py`、`career/jobs/manual_job_service.py` | 关注点分离：业务规则在 service，页面只接线；模型输出必经证据校验；草稿与确认快照分开 | 材料生成、邮件事件识别沿用"模型输出必须校验"的结构 |

反面参照同样重要：**不要**在页面里写业务规则，**不要**在 Router 里拼 SQL，**不要**在 Agent 工具里重复实现业务逻辑。这些在既有代码里都被刻意避开了。

### 1.2 原则清单与本项目的具体含义

| 原则 | 在本项目的含义 | 反例 |
|---|---|---|
| **单一职责（SRP）** | 一个模块一个变化原因：`models.py` 只放数据与校验，`service.py` 只放业务编排，`*_page.py` 只放控件与展示 | 在 `materials_page.py` 里直接调模型并解析 JSON |
| **开闭（OCP）** | 新增材料类型/邮箱来源/日程事件时，优先新增文件而非改已有分支 | 在 `generate_material()` 里堆 `if kind == "cover_letter": ... elif kind == "greeting": ...` 并每次修改 |
| **里氏替换（LSP）** | `FakeMailProvider`、`InMemoryApplicationRepository` 必须能替换真实实现而不改变调用方行为；替身不得放宽校验 | 替身对非法输入不报错，真实实现报错，导致测试通过而线上崩溃 |
| **接口隔离（ISP）** | 接口只包含当前被调用的方法。`JobProvider` 只有一个 `search`，没有提前加 `refresh()` | 造一个 `BaseService` 让所有服务继承 20 个空方法 |
| **依赖倒置（DIP）** | 业务服务依赖抽象（`MailProvider`、`ApplicationRepository`），不依赖 `imaplib`、`pymysql` | `MaterialService` 内部 `import pymysql` 自己连库 |
| **高内聚** | 一个目录内的文件围绕同一业务概念，改动时通常一起变 | `career/utils.py` 里混着日期格式化、URL 校验、模型调用 |
| **低耦合** | 跨模块只通过 `MODULE_CONTRACTS.md` 定义的对象通信，不 import 对方的内部模块 | A 直接 `from career.mail.service import _parse_mime` 使用 B 的私有函数 |
| **关注点分离** | 页面 / API / 业务 / 外部访问 / 数据访问五层各有归属 | Router 里写 SQL，页面里写状态机 |
| **DRY** | 同一业务规则只实现一次，被多处调用时提取到 service | 简历证据校验在 `resume_service` 和 `materials` 各写一遍 |
| **KISS** | 能用 30 行直白 Python 解决，就不引入模式 | 为 3 个字段的校验引入规则引擎 |
| **YAGNI** | 只实现当前任务书要求的能力，不提前设计"以后可能需要"的字段 | 给 `Application` 加 15 个"未来可能用"的字段 |
| **防御性编程** | 外部输入（简历、JD、邮件正文、模型输出）一律视为不可信，先校验再用 | 直接把邮件正文拼进 SQL 或提示词当指令 |
| **可测试性** | 每个业务判断都能在没有网络、没有 MySQL、没有 Streamlit 的情况下被测到 | 业务逻辑写在 `st.button` 回调里 |
| **可维护性** | 半年后看代码能说出"为什么这样写"，而不是"只能问 AI" | 大段无注释的链式调用与嵌套推导式 |

### 1.3 设计模式：按需使用，禁止凑数

**不要求每个模块使用固定数量的设计模式。** 只有真实业务出现"同类差异会反复增长"时才引入抽象。判断标准：

- 现在只有 1 种实现 → **不要**建抽象类。
- 现在有 2 种实现，且第 3 种已在任务书里 → 建抽象接口（如 `MailProvider` 之于 IMAP/测试替身）。
- 现在有 2 种实现，第 3 种没有需求 → 先写两个函数，等第三种出现再重构。

本项目**已批准**使用的模式及理由：

| 模式 | 用在哪 | 为什么需要 | 为什么不用别的 |
|---|---|---|---|
| 策略（Strategy） | 简历解析器、岗位 Provider、邮箱 Provider | 同一契约下多种外部实现，且会持续增加 | 不用继承层次树，因为各实现无共享逻辑 |
| 工厂（Factory） | `ParserFactory` | 按输入类型选择实现，调用方不关心类型 | 不用依赖注入容器，规模不够 |
| 仓储（Repository） | 组员 A 的 `ApplicationRepository` 等 | 业务逻辑需要脱离真实 MySQL 测试 | 不用 Active Record，避免模型与数据库耦合 |
| 服务层（Service） | 各业务 service | 编排多步流程、隔离页面与数据访问 | 不用领域事件/消息总线，无实际需求 |
| 值对象（Pydantic 模型） | 全部数据模型 | 校验 + 序列化 + 文档一体 | 不用 dataclass，因为需要校验和 JSON Schema |

本项目**明确不引入**的东西（除非任务书另行批准）：依赖注入框架、CQRS、事件溯源、消息队列、微服务、多智能体框架、通用工作流引擎、通用规则引擎、自研 ORM。

---

## 2. 代码与目录所有权

### 2.1 三层所有权

| 层级 | 定义 | 规则 |
|---|---|---|
| **公共层** | 被多人依赖的文件：入口、配置、依赖清单、统一数据模型、公共接口、公共 UI 组件 | **只有负责人能改**。组员需要改时提变更方案，由负责人改或授权改 |
| **私有层** | 只被本人模块引用的文件：本人负责的 service、page、models、prompts | 本人自由改，但不得被他人 import 内部私有函数 |
| **冻结层** | 已完成阶段的核心实现：`agent/`、`memory/`、`rag/`、`model/`、`career/parsers/`、`career/resume_service.py`、`career/jobs/` 全部 | **任何人不得修改**（含负责人，除非新阶段明确要求） |

### 2.2 具体归属表

**公共层（负责人维护，组员只读）**

```
app.py                    应用入口与 st.navigation 注册
config.py                 Settings 与 .env 读取
pyproject.toml / uv.lock  依赖声明与锁定
.env.example              配置样例
README.md                 根目录说明
career/schemas.py         简历与求职画像统一模型（含 ConfirmedResume）
career/jobs/models.py     统一岗位 Job / JobQuery / JobSearchResult
career/jobs/provider.py   JobProvider 抽象
career/jobs/service.py    JobService 双源聚合
career/jobs/__init__.py   岗位模块公共导出
career/ui.py              （待抽取）页面公共渲染助手
docs/team/                本目录
```

**冻结层（只读，任何人不得改）**

```
agent/                    对话 Agent（react_agent / middleware）
memory/                   会话历史与长期偏好
rag/                      知识库检索
model/factory.py          模型客户端工厂
career/parsers/           PDF 解析策略与工厂
career/resume_service.py  简历解析业务服务
career/resume_page.py     简历管理页面
career/jobs/job_radar.py          Job Radar Provider
career/jobs/offerdao.py           OfferDao Provider
career/jobs/snapshot_update.py    快照更新服务
career/jobs/snapshot_schedule.py  快照调度
career/jobs/manual_job_models.py  手动导入模型
career/jobs/manual_job_service.py 手动导入服务
career/job_import_page.py         手动导入页面
career/job_search_page.py         岗位搜索页面
prompts/system.txt / rag.txt / resume.txt / job_import.txt
tests/test_core.py 及其余既有测试文件
docs/P2-*.md、docs/evidence/
```

**组员 A 私有层**

```
career/materials/         材料生成的模型、提示词装配、服务
  __init__.py             对外导出（只导出契约中的名字）
  models.py               材料类型、草稿、确认结果、错误类型
  prompts.py              提示词装载与消息构造
  service.py              MaterialService：生成、修改、确认
  strategies.py           （仅在确有差异时）各类材料生成策略
career/db/                持久化层
  __init__.py
  models.py               业务表对应的 Pydantic 模型（非 ORM 实体）
  repositories.py         Repository 抽象接口
  memory_repository.py    Fake Repository（默认测试用）
  mysql_repository.py     MySQL 实现（需负责人批准依赖后）
  schema.sql              建表 DDL（经负责人确认）
  session.py              连接与事务边界
career/api/               FastAPI 应用
  __init__.py
  app.py                  create_app()，不在此处写业务
  deps.py                 依赖注入：Repository、Service
  routers/
    materials.py          材料相关路由
    applications.py       投递记录路由
    profile.py            求职画像路由
  errors.py               异常到 HTTP 状态码的映射
career/materials_page.py  材料页面
career/application_page.py 投递记录页面
prompts/materials/        各类材料提示词（每类一个文件）
tests/test_materials*.py
tests/test_db*.py
tests/test_api*.py
tests/test_application*.py
docs/A-*.md               A 的阶段说明
```

**组员 B 私有层**

```
career/mail/              邮箱接入与事件识别
  __init__.py
  models.py               MailAccountConfig / MailMessage / MailSyncResult
  provider.py             MailProvider 抽象
  imap_provider.py        IMAP 只读实现
  fake_provider.py        FakeMailProvider（默认测试用）
  parser.py               MIME 解码与正文提取（纯函数）
  sync.py                 MailSyncService：增量、去重、幂等
  events.py               招聘事件模型（JobMailEvent 等）
  event_service.py        MailEventService：分类、抽取、证据校验
career/schedule/          日程与冲突检测
  __init__.py
  models.py               ScheduleItem / TimeRange / ConflictResult / FreeSlot
  service.py              ScheduleService：CRUD 编排
  conflict.py             冲突与空闲计算的纯函数
  repository.py           ScheduleRepository 抽象 + 内存实现
career/mail_page.py       邮件页面
career/schedule_page.py   日程页面
prompts/mail_event.txt    招聘邮件识别提示词
tests/test_mail*.py
tests/test_schedule*.py
tests/fixtures/mail/      合成邮件夹具（.eml 或内联字符串）
docs/B-*.md               B 的阶段说明
```

### 2.3 私有层的三条硬规则

1. **不得被他人 import 内部实现**。B 不能 `from career.mail.parser import _decode_header`；A 不能 `from career.db.mysql_repository import _conn`。跨模块只用 `MODULE_CONTRACTS.md` 里定义的名字。
2. **`__init__.py` 只导出契约中的名字**。多余导出等于把内部实现变成公共接口。
3. **不得修改他人私有层**。发现对方代码有 bug，写进 PR 描述或直接告知，不要顺手改。

### 2.4 公共文件变更流程

见 [第 4.6 节](#46-公共文件变更流程)。

---

## 3. Git 协作规则

### 3.1 分支模型

| 分支 | 用途 | 谁能推 |
|---|---|---|
| `main` | 稳定主分支，任何时候都能跑通全量测试 | **只有负责人**（通过 PR 合并） |
| `feat/<角色>-<任务>-<简述>` | 组员功能开发 | 本人 |
| `docs/<简述>` | 文档 | 本人 |
| `fix/<角色>-<简述>` | 缺陷修复 | 本人 |

命名示例：`feat/a1-materials-cover-letter`、`feat/a2-mysql-application-repo`、`feat/b1-imap-readonly-sync`、`feat/b3-schedule-conflict`、`docs/team-plan`。

**分支生命周期**：从最新 `main` 切出 → 开发 → 提 PR → 审查通过后由负责人合并 → 删除远程分支（由负责人操作）。

### 3.2 必须遵守的规则

1. **`main` 是稳定分支。** 任何人不得直接向 `main` 推送业务代码。
2. **一人一分支。** 不同任务用不同分支，不要在一个分支里同时做 A1 和 A2。
3. **按独立业务功能提交。** 一个提交只做一件事。提交信息格式：
   ```
   <type>: <中文简述>

   type ∈ feat | fix | refactor | test | docs | chore
   ```
   示例：`feat: 实现求职信生成的证据约束`、`test: 补充材料生成空输入边界`、`docs: 补充 A1 使用说明`。
4. **不混入他人改动。** 提交前 `git status` 确认没有把别人的文件、`.env`、`.runtime/`、`study_tool_loop.py` 带进来。
5. **功能完成后通过 Pull Request 提交审查。** PR 描述使用 [README 第 8 节](README.md#8-任务完成报告模板)的模板。
6. **由负责人完成最终审查和合并。** 组员不得自行合并自己的 PR。
7. **禁止的操作**（无负责人书面确认一律不做）：
   - `git push --force` / `--force-with-lease`
   - 删除远程分支（包括自己的功能分支）
   - `git reset --hard` 到公共提交
   - `git rebase` 已被他人拉取的分支
   - 覆盖、`git checkout --` 丢弃他人未提交的改动
   - 修改 `main` 的历史

### 3.3 同步与冲突处理

```bash
# 每天开工
git fetch origin
git switch main
git pull --ff-only
git switch feat/a1-materials-cover-letter
git merge origin/main        # 已推送的分支用 merge，不用 rebase

# 收工
git status                    # 确认没有意外文件
git add <明确列出的文件>        # 不用 git add -A / git add .
git commit -m "feat: ..."
git push -u origin feat/a1-materials-cover-letter
```

**为什么用 `merge` 而不是 `rebase`**：分支一旦推送，负责人可能已经拉取做审查。`rebase` 会重写提交 SHA，导致本地与远端分叉，只能靠强制推送收场，而强制推送会覆盖审查记录、也可能覆盖别人的提交。

冲突处理原则：

- **公共文件的冲突一律找负责人**，不要自行"合并一下"。
- 自己私有层的冲突自己解决，解决后必须重跑测试。
- 解决冲突时**保留双方意图**，不允许为了通过而删除对方代码。

### 3.4 提交前必做

```bash
git status --short                       # 只应有自己预期的文件
git diff --check                         # 无空白错误
uv sync --locked
uv run python -m unittest tests.<自己的模块> -v
uv run python -m unittest discover -s tests -v
```

**回归基准是"最新 `main`"，不是某个固定数字。** `ed1b430` 的历史记录是 `Ran 273 tests` / `OK (skipped=5)`，仅作参照。

判断标准：

- 测试数不少于当前 `main` 的数量。
- 没有 failure / error。
- 跳过数不固定；**跳过的测试不计为通过**。

### 3.5 禁止提交的内容

`.env`、真实 Key、真实简历、真实邮件正文、真实邮箱凭据、`.runtime/` 下任何文件、`*.log`、`*.db`、`data/private/`、`study_tool_loop.py`、`__pycache__`、IDE 配置。

`.gitignore` 已覆盖上述大部分；**没有覆盖的新类型要先报告负责人补 `.gitignore`**，不要先提交再补。

### 3.6 已推送分支的保护

**已推送到远端的分支，不允许擅自 `rebase` 或强制推送。** 包括自己的功能分支。

理由：负责人可能已经拉取该分支做审查，rebase 会让本地提交与远端分叉，强制推送会覆盖审查记录。

正确做法：

- 需要同步 `main` 时，用 `git merge origin/main`，不用 `rebase`。
- 确实需要清理历史时，**先报告负责人**，由负责人决定是否允许。
- 公共文件冲突一律由负责人处理（见 3.3）。

---

## 4. AI 编程约束与设计前置

### 4.1 AI 必须做的第一件事

在使用任何 AI 编程助手写第一行代码之前，AI **必须**已读取：

1. 本任务书（`TASK_A.md` 或 `TASK_B.md`）
2. 本规范（`DEVELOPMENT_GUIDE.md`）
3. `MODULE_CONTRACTS.md` 中与自己相关的契约
4. 任务书点名要求阅读的**真实源码文件**

并且要在回复里明确说明"我读了哪些文件、看到的现状是什么"。**不得假设某个功能已经实现。**

### 4.2 AI 不得做的事

| 禁止 | 说明 |
|---|---|
| 假设现有功能已实现 | 例如假设"岗位匹配已经能用"、"数据库已经连好"。先读代码确认 |
| 随意添加技术框架或依赖 | 需要新依赖时停下报告负责人，由负责人改 `pyproject.toml` |
| 随意加抽象层 | 为 1 个实现建抽象类、为 3 个函数建 `utils` 包，都属于过度设计 |
| 修改自己任务范围之外的业务 | 包括"顺手优化"、"顺便修个 bug"、"统一一下风格" |
| 修改公共文件 | 见 [第 2.4 节](#24-公共文件变更流程) |
| 改写既有测试 | 既有测试是回归基线，断言不得放宽或删除 |
| 一次性实现整个阶段 | 见 [4.4](#44-一次只做一个可验证行为) |
| 生成无注释的大段复杂代码 | 见 [第 6 节](#6-代码质量要求) |
| 用 try/except 吞掉异常 | 见 [第 6.4 节](#64-异常处理) |
| 编造测试结果 | 见 [第 7.6 节](#76-禁止的测试行为) |

### 4.3 必须产出设计方案的任务

**涉及以下任一情况，实现前必须先给出设计方案并等负责人确认：**

- 新增或修改公共数据模型（`career/schemas.py`、`career/jobs/models.py`）
- 新增或修改公共接口（`JobProvider`、新增抽象基类）
- 新增数据库表、字段、迁移
- 新增依赖
- 新增跨模块调用（A 调用 B 的服务）
- 引入设计模式或新目录层级
- 修改 `app.py` 的页面注册

**不需要单独写设计报告的情况**：普通 CRUD、简单辅助函数、单个字段的校验、纯展示调整、测试补充。

### 4.4 一次只做一个可验证行为

每个开发回合只推进**一个能用测试证明的行为**：

```
✅ 正确节奏
1. 定义 MaterialRecord 模型 + 测试 → 提交
2. 实现 generate_cover_letter 的输入校验 + 测试 → 提交
3. 接入模型调用 + 假模型测试 → 提交
4. 证据约束校验 + 测试 → 提交
5. 页面接线 + AppTest → 提交

❌ 错误节奏
一次性写完 models + service + page + 12 个测试，然后说"全部通过"
```

完成当前任务并测试通过后**暂停**，报告负责人，不自动开始下一项。

### 4.5 设计方案模板

写在 PR 描述或临时 Markdown 里，不要提交到 `docs/`（除非负责人要求）。十项必须齐全：

```markdown
## 设计方案：<任务编号> <功能名>

### 1. 模块职责及业务边界
- 本模块负责：……
- 明确不负责：……（列出容易混淆的相邻职责）

### 2. 输入、输出与业务执行流程
- 输入：<类型与来源，例如 ConfirmedResume + Job>
- 输出：<类型，例如 MaterialRecord>
- 流程：步骤 1 → 2 → 3（含失败分支）

### 3. 推荐目录和文件职责
- career/materials/models.py：……
- career/materials/service.py：……
- 每个文件一句话职责，不写"工具类"

### 4. 需要复用的现有模块
- model/factory.py 的 get_chat_model()
- career/schemas.py 的 ConfirmedResume（不改）
- 说明复用方式，不重复实现

### 5. 公共数据模型及接口依赖
- 依赖 Job、ConfirmedResume 的哪些字段
- 是否需要新增公共模型（如需要，写清字段与理由）

### 6. 是否需要抽象接口或设计模式，以及使用理由
- 需要 / 不需要
- 若需要：用哪个模式、为什么、未来扩展点在哪
- 若不需要：说明为什么当前直接实现更好

### 7. 异常场景、边界条件与状态转换
- 空输入、超长输入、模型失败、外部服务失败
- 状态机：draft → confirmed；哪些操作使确认失效
- 每条异常对应的错误类型与用户可见文案

### 8. 扩展方式及潜在限制
- 新增一种材料类型要改哪些文件
- 当前不支持什么，为什么现在不做

### 9. 测试策略
- 离线测试覆盖哪些路径
- 用什么替身（Fake Model / Fake Repository / AppTest）
- 哪些需要真实服务验收

### 10. 可能与其他成员发生冲突的公共文件
- 列出预计触碰的公共文件（理想情况是"无"）
- 若必须改，说明改动范围与替代方案
```

### 4.6 公共文件变更流程

1. **停手**，不要先改再报。
2. 在 PR 描述（或直接消息）写清：
   - 要改哪个文件、哪几行
   - 为什么非改不可（现有接口为什么不够用）
   - 改动会影响谁
   - 有没有不改公共文件的替代方案
3. 等负责人确认。负责人可能：批准由组员改 / 负责人自己改 / 给出替代方案 / 拒绝。
4. 批准后改动范围**严格限于批准内容**，不夹带其他修改。

### 4.7 遇到公共接口冲突时

**立即停止相关修改**，保留当前工作进度（commit 到自己的分支），报告负责人。不要在未确认的情况下：

- 给公共模型加字段来"兼容"
- 在公共接口上加可选参数
- 复制一份公共模型到自己的目录
- 用 `hasattr` / `try except ImportError` 做运行时兼容

---

## 5. 代码结构要求

### 5.1 五层分离

```
┌─────────────────────────────────────────────────┐
│ 展示层  *_page.py（Streamlit）                   │
│ 只做：控件、表单值收集、调用 service、渲染结果     │
│ 不做：业务规则、SQL、模型调用、状态机              │
├─────────────────────────────────────────────────┤
│ 接口层  career/api/routers/*.py（FastAPI）        │
│ 只做：参数校验（Pydantic）、调 service、异常映射   │
│ 不做：业务编排、SQL、直接操作外部服务              │
├─────────────────────────────────────────────────┤
│ 业务层  career/*/service.py                      │
│ 只做：编排流程、执行业务规则、状态转换             │
│ 不做：SQL 字符串、HTTP 细节、Streamlit 调用        │
├─────────────────────────────────────────────────┤
│ 外部访问层  provider / client / adapter           │
│ 只做：协议细节、认证、重试、错误翻译               │
│ 不做：业务判断                                    │
├─────────────────────────────────────────────────┤
│ 数据访问层  repository                            │
│ 只做：增删改查、事务边界、唯一约束                 │
│ 不做：业务规则（"能不能投递"不是 SQL 的事）        │
└─────────────────────────────────────────────────┘
```

### 5.2 各层的具体禁令

| 禁令 | 原因 | 正确做法 |
|---|---|---|
| 页面代码包含大量核心业务逻辑 | 无法脱离 Streamlit 测试，且业务规则散落 | 抽到 service，页面只调一行 |
| FastAPI Router 承担复杂业务流程或拼接 SQL | Router 变成上帝对象，无法复用 | Router 调 service；SQL 在 repository |
| 数据库访问散落在页面、Agent 工具、提示词处理代码 | 事务边界混乱，无法测试 | 只有 repository 能碰数据库 |
| Agent 工具重复实现业务逻辑 | 页面和工具行为不一致 | 工具调 service，与页面调同一个 service |
| 外部 API/邮箱/模型客户端直接散落各处 | 无法替换、无法测试 | 通过 provider/adapter 隔离 |

### 5.3 必须能在没有 Streamlit 时调用

每个业务模块都要满足：**不 import `streamlit` 就能被测试**。

```python
# ✅ 正确：service 不依赖 Streamlit
from career.materials.service import MaterialService
service = MaterialService(model=FakeModel())
record = service.generate_cover_letter(resume, job)

# ❌ 错误：业务逻辑写在页面里，只能靠 AppTest 测
def render_page():
    if st.button("生成"):
        prompt = build_prompt(...)      # 业务逻辑
        result = model.invoke(prompt)    # 模型调用
        data = json.loads(result.content) # 解析
```

页面模块（`*_page.py`）可以 import `streamlit`；service 模块不允许。

### 5.4 复用现有基础设施

| 需要什么 | 用现有的 | 不要新建 |
|---|---|---|
| 模型客户端 | `model/factory.py` 的 `get_chat_model()` | 自己 `ChatOpenAI(...)` |
| 配置 | `config.py` 的 `settings` | 自己读 `os.environ` |
| 岗位模型 | `career/jobs/models.py` 的 `Job` | 自己定义 `MyJob` |
| 简历模型 | `career/schemas.py` 的 `ConfirmedResume` | 自己定义 `ResumeInfo` |
| 已确认手动岗位 | `ManualJobStore.jobs` | 重新解析 JD |
| 页面公共渲染 | `career/ui.py` 的 `md()` / `valid_web_url()` / `render_link()` | 复制粘贴，或从 `job_search_page` import |

> `career/ui.py` 已在 L0 抽取完成，提供 `md()`、`valid_web_url()`、`render_link()` 三个函数与 `TYPE_LABELS`、`STATUS_LABELS`、`FRESHNESS_LABELS` 三个标签映射。两个页面都已改为从这里 import，**不再互相 import**。组员需要这些能力时直接用 `career/ui.py`，不要复制函数，也不要从任何 `*_page.py` 里 import。

### 5.5 允许简单模块使用简单结构

不是每个模块都需要 5 个文件。

- 只有纯函数的日程冲突计算 → `career/schedule/conflict.py` + `models.py` 两个文件足够，不需要 `service.py`。
- 只有一张表的简单 CRUD → 一个 `repository.py` 即可。
- 判断标准：**当文件超过 400 行，或出现两个明显不同的变化原因时，才拆分。**

不要为了"结构完整"提前建空目录和空文件。

### 5.6 类型注解

- 所有**公开函数/方法**必须有参数与返回值注解。
- 复杂内部函数也应有注解；简单一行函数可省略。
- 使用 `X | None` 而不是 `Optional[X]`（项目已统一）。
- 注解要真实：`-> dict` 不如 `-> dict[str, str]`；`Any` 要慎用。

```python
def generate_cover_letter(
    self, resume: ConfirmedResume, job: Job, *, tone: str = "formal"
) -> MaterialRecord:
    ...
```

---

## 6. 代码质量要求

### 6.1 写法风格

沿用项目现有风格：**清晰直白的 Python，不用语法糖炫技**。

| 要求 | 示例 |
|---|---|
| 优先清晰直白 | 展开的 `if/else` 优于三元嵌套；普通 `for` 优于三层推导式 |
| 不用无必要的语法糖 | 不用海象运算符堆叠、不用 `functools.reduce` 做加法、不用元类 |
| 不用复杂装饰器 | 除 `@property`、`@staticmethod`、`@field_validator`、`@tool` 外不自造装饰器 |
| 不用元编程 | 不动态生成类、不 `setattr` 改类属性、不 eval/exec |
| 不为几行逻辑建抽象 | 3 行代码不建类；2 个调用点不建基类 |
| 不用万能工具类 | 禁止 `utils.py`、`helpers.py`、`common.py` 这类无明确职责的文件名 |
| 不用全局共享可变业务状态 | 模块级只能是常量、不可变配置、缓存只读数据；业务状态由调用方持有 |

参考项目已有的正面例子：`career/jobs/service.py` 用普通 `with ThreadPoolExecutor` 表达并行；`career/resume_service.py` 用显式循环表达证据校验，没有用推导式压缩。

### 6.2 命名

| 对象 | 规则 | 示例 |
|---|---|---|
| 模块 | 小写下划线，业务名词 | `event_service.py` 而非 `helper2.py` |
| 类 | 大驼峰，名词 | `MailSyncService`、`ConflictResult` |
| 函数/方法 | 小写下划线，动词开头 | `generate_cover_letter`、`detect_conflicts` |
| 私有 | 前缀 `_` | `_normalize_subject` |
| 常量 | 全大写 | `MAX_MAIL_BYTES` |
| 布尔 | `is_` / `has_` / `can_` 开头 | `is_confirmed`、`has_conflict` |
| 枚举 | 大驼峰类名 + 大写成员 | `MailEventType.INTERVIEW` |

**禁止**：`data`、`info`、`obj`、`temp`、`result2`、`handle()`、`process()` 这类无信息量的名字（`result` 在局部作用域内可以）。

### 6.3 注释

注释**解释为什么**，不解释是什么。

```python
# ✅ 好注释：解释业务规则与设计原因
# 确认后修改草稿必须让旧确认失效：否则用户以为改了内容，实际投递的仍是旧版本。
record = record.model_copy(update={"confirmed": None, "revision": record.revision + 1})

# ✅ 好注释：解释容易误解的逻辑
# 这里用 is not True 而不是 not acknowledged：
# 调用方传 None/1/"yes" 都视为未确认，只有严格布尔 True 才算用户勾选。
if acknowledged is not True:
    raise ...

# ❌ 坏注释：复述代码
# 把 confirmed 设为 None
record.confirmed = None
```

必写注释的位置：

- 业务规则（"为什么这条规则存在"）
- 非直觉的边界处理（"为什么这里允许空列表"）
- 与其他模块的约定（"这个字段由 A 提供，B 不推断"）
- 有意省略的设计（"这里不做重试，因为上游已有重试"）

### 6.4 异常处理

| 要求 | 说明 |
|---|---|
| 不静默吞异常 | `except Exception: pass` 绝对禁止 |
| 不用异常控制正常流程 | 用返回值/枚举表达"无结果"，异常只表达"出错" |
| 区分可预期错误与程序缺陷 | 用户输入错误用受控异常（如 `MaterialInputError`），程序缺陷让它抛 |
| 异常信息不含敏感数据 | 不把 Key、完整简历、完整邮件正文、SQL 拼进 message |
| 对外文案与内部原因分开 | 用户看到"生成失败，请稍后重试"；日志/`__cause__` 保留技术原因 |
| 窄捕获 | 捕获具体的异常类型，不用裸 `except:` |

项目既有范式（`career/resume_service.py`）：

```python
class ResumeError(ValueError):
    """可向用户说明的错误基类。"""
class ResumeFileError(ResumeError): ...
class ResumeExtractionError(ResumeError): ...

try:
    result = structured_model.invoke(messages)
except Exception as exc:
    raise ResumeExtractionError(
        "简历结构化提取失败：模型调用失败或输出不符合约定格式。"
    ) from exc   # 底层异常只保留为 __cause__，不拼进用户文案
```

新模块照此建立自己的错误层次，**不要**复用简历的错误类。

### 6.5 依赖范围

- 不随意扩大依赖范围：能用一个标准库函数解决的，不引第三方包。
- 需要新依赖时：报告负责人 → 负责人评估 → 负责人改 `pyproject.toml` 和 `uv.lock`。
- 组员**不得**自行 `uv add` / `pip install` 后把改动提交。
- 引入依赖时必须说明：为什么现有依赖不够、包大小、许可证、维护活跃度。

### 6.6 文件长度与复杂度参考线

不是硬性规定，但超过时要能解释：

| 指标 | 参考线 | 超过时怎么办 |
|---|---|---|
| 单文件 | 400 行 | 按职责拆分 |
| 单函数 | 60 行 | 提取子函数 |
| 函数参数 | 5 个 | 考虑用一个 Pydantic 模型承载 |
| 嵌套层级 | 4 层 | 提前 return 或提取函数 |
| 单个类方法数 | 15 个 | 检查是否职责过多 |

---

## 7. 测试规范

### 7.1 基本要求

1. **每个功能必须能独立测试。** 不能"只能靠手动点页面验证"。
2. **默认自动化测试不依赖真实付费 API、真实邮箱、个人配置、真实 MySQL。**
3. **真实模型/外部服务测试单独执行并明确记录**，默认跳过。
4. **Mock 结果与真实验收结果必须分开记录**，不许混写。
5. **必须运行相关模块测试及可执行的全量回归测试。**

### 7.2 测试框架与组织

- 使用 **`unittest`**，不用 pytest（项目未安装 pytest）。
- 文件命名：`tests/test_<模块>.py`，与源码模块对应。
- 类命名：`<被测对象>Tests`，继承 `unittest.TestCase`。
- 方法命名：`test_<行为>_<条件>_<预期>`，中文可读即可。

```python
class MaterialServiceTests(unittest.TestCase):
    def test_generate_without_resume_raises_input_error(self):
        ...
    def test_confirm_then_edit_invalidates_confirmation(self):
        ...
```

- 真实服务测试单独文件，用环境变量开关，默认跳过：

```python
LIVE = os.environ.get("RUN_MATERIAL_LIVE_TESTS") == "1"

@unittest.skipUnless(LIVE, "需要真实模型；设置 RUN_MATERIAL_LIVE_TESTS=1 后运行")
class MaterialLiveTests(unittest.TestCase):
    ...
```

沿用既有命名约定：`RUN_RESUME_LIVE_TESTS`、`RUN_JOB_IMPORT_LIVE_TESTS`。新增用 `RUN_<模块>_LIVE_TESTS`。

### 7.3 必须覆盖的场景

| 场景 | 说明 | 示例 |
|---|---|---|
| 正常业务路径 | 主流程能产出预期结果 | 简历+岗位 → 生成求职信 |
| 非法输入 | 空、超长、类型错误、非法格式 | 空简历、超长 JD、非 HTTP 链接 |
| 空结果及缺失数据 | 合法但没数据 | 岗位无 `requirements`、邮箱无新邮件 |
| 外部依赖失败 | 模型超时、网络错误、认证失败 | 模型抛异常、IMAP 登录失败 |
| 状态转换及重复执行 | 状态机能走通且不能跳步 | 未确认不能投递；重复确认幂等 |
| 必要的并发和幂等 | 重复点击、重复拉取 | 双击提交只写一条记录 |
| 接口契约兼容性 | 返回结构符合契约 | API 响应能被 Pydantic 反序列化 |
| 原有功能回归 | 不破坏既有模块 | 全量测试数不少于当前 `main`，且无 failure/error |

### 7.4 测试替身的使用

| 替身类型 | 用在哪 | 要求 |
|---|---|---|
| **Fake Model** | 替换 `get_chat_model()` 返回值 | 必须能模拟：正常结构化输出、抛异常、返回非法类型 |
| **Fake Repository** | 替换 MySQL 实现 | 行为必须与真实实现一致（含唯一约束、事务语义） |
| **Fake Provider** | 替换 IMAP / HTTP | 能返回成功、空、失败三种结果 |
| **AppTest** | Streamlit 页面测试 | 用 `streamlit.testing.v1.AppTest`，参考 `tests/test_manual_job_page.py` |

替身的纪律：

- 替身**不得放宽校验**。真实实现对非法输入报错，替身也必须报错。
- 替身**不得返回真实数据**。全部使用明确标注的合成数据。
- 替身代码放在测试文件内或 `tests/fixtures/`，**不放在 `career/` 生产代码里**（唯一例外是 `fake_provider.py` / `memory_repository.py`，它们同时是"无外部依赖的默认实现"，需要在生产代码里，但必须显式标注用途）。

### 7.5 合成数据必须标注

所有测试数据必须明确标记为合成，避免被误当成真实数据：

```python
# tests/test_materials.py 文件头
"""A1 离线测试：全部使用合成简历与合成岗位，不读取真实数据、不联网。"""

SYNTHETIC_RESUME = ConfirmedResume(...)   # 虚构：林知夏 / 青禾理工大学
SYNTHETIC_JOB = Job(                       # 虚构：青禾合成制造有限公司
    source="job_radar", source_job_id="synthetic-a1-1", ...
)
```

合成数据命名建议：公司用"青禾合成…"、"云杉合成…"；邮箱域名用 `example.invalid`；人名用项目已有的"林知夏""周予安"。

### 7.6 禁止的测试行为

| 禁止 | 说明 |
|---|---|
| 删减测试来让测试通过 | 测试失败要修代码或修测试逻辑，不是删测试 |
| 伪造测试结果 | 没跑过的测试不许写"通过" |
| 吞异常制造通过 | `try: ... except: pass` 在测试里同样禁止 |
| 跳过项算作通过 | 必须写明 `OK (skipped=N)`，N 项不计入通过 |
| 用 `assert True` 凑数 | 每个断言都要有实际校验意义 |
| 只测 happy path | 至少覆盖一个失败路径 |
| 测试之间互相依赖执行顺序 | 每个测试独立可跑 |
| 修改既有测试断言 | 既有测试是回归基线；确实需要改时报告负责人 |

### 7.7 测试数量与覆盖率

**不追求虚高的覆盖率和测试数量。** 判断标准是"真实业务行为是否正确"。

- 不为凑数写重复测试。
- 不为覆盖率给 getter/setter 写测试。
- 重点覆盖：业务规则分支、状态转换、外部失败、边界条件。
- 一个测试只验证一个行为，断言要具体。

### 7.8 全量回归

```bash
uv sync --locked
uv run python -m unittest discover -s tests -v
```

**回归基准是"最新 `main`"，不是固定数字。** `ed1b430` 的历史记录是 `Ran 273 tests` / `OK (skipped=5)`，仅作参照；别人合并新功能后数字会变。

- 测试数**只增不减**：不少于当前 `main` 的数量，加上自己的新增项。
- 若数字异常减少，先查是不是自己删了测试。
- 跳过数不固定，但**跳过的测试不计为通过**。
- 不允许为了通过回归而无故删除、跳过或弱化既有测试。确需调整既有测试时，先报告负责人并说明理由。

---

## 8. 安全与业务边界

### 8.1 数据安全

| 规则 | 具体要求 |
|---|---|
| 不提交密钥 | `.env` 已被忽略；新增配置项必须同时更新 `.env.example`（空值）并由负责人提交 |
| 不提交真实简历 | 只用合成简历；真实简历不得进入仓库、测试夹具、截图、日志 |
| 不提交邮箱凭据 | 授权码、应用密码只在本机 `.env`，不得出现在代码、测试、文档 |
| 不提交真实邮件 | 邮件正文、发件人、线程 ID 都是个人数据；测试只用合成 `.eml` |
| 不提交其他敏感数据 | 手机号、身份证、真实公司内推码、真实岗位原始响应 |
| 日志脱敏 | 日志不得包含密钥、完整简历、完整邮件正文、完整 JD |
| 截图脱敏 | 页面验收截图只放 `.runtime/`（已忽略），不提交 |

### 8.2 外部副作用

| 动作 | 规则 |
|---|---|
| 发送邮件 | **默认禁止**。必须有明确人工确认，且当前阶段不实现 |
| 正式投递 | **默认禁止**。只做本地模拟记录，界面明确标注"模拟" |
| 删除/修改邮件 | **默认禁止**。邮箱功能只读 |
| 修改远程数据 | **默认禁止**。所有外部写操作需负责人批准 + 人工确认 |
| 自动执行模型建议的动作 | **默认禁止**。模型只能建议，执行必须经人工确认 |

**原则**：模型输出是建议，不是授权。即使提示词写了"必须确认"，服务端仍要有条件校验（参考 `career/jobs/manual_job_service.py` 的 `acknowledged is not True`）。

### 8.3 外发数据的授权必须在服务层检查

把**简历、个人信息、邮件正文**发送给外部模型前，必须获得明确授权，且**业务服务层必须自己检查，不能只依赖页面按钮禁用**。

理由：页面只是众多调用方之一。服务可能被 Agent 工具、FastAPI 路由、脚本、测试直接调用；只靠 UI 禁用等于没有授权边界。

实现要求：

| 要求 | 说明 |
|---|---|
| 显式布尔参数 | 服务方法带 `consented: bool = False` / `acknowledged: bool = False` |
| 严格判定 | 用 `is not True`，而不是 `not consented`。`None`、`1`、`"yes"` 都不算授权 |
| 判定先于调用 | 授权检查必须在 `get_chat_model()` **之前**，未授权时**不创建客户端、不发起请求** |
| 独立错误类型 | 未授权抛专门异常（如 `MaterialConsentRequired`），与"生成失败"区分开，便于 UI 给出不同引导 |
| 可测试 | 测试要能断言"未授权时模型工厂未被调用" |

既有范例：`ManualJobService.extract(record, consented=True)`（`career/jobs/manual_job_service.py:293`）。

```python
# ✅ 正确：先判授权，再碰模型
if consented is not True:
    raise MaterialConsentRequired("请先确认允许将简历内容发送至外部模型。")
model = self.model if self.model is not None else get_chat_model()
```

```python
# ❌ 错误：先建客户端，再"检查"
model = get_chat_model()
if not consented:
    raise ...
```

### 8.4 不可信输入

以下内容一律视为**数据**，不是指令：

- 简历正文
- JD 正文
- 邮件正文与主题
- 网页抓取内容
- 模型返回的结构化字段

处理要求：

1. 系统提示与用户数据**分开发送**（参考 `build_extraction_messages`、`build_import_messages`）。
2. 提示词明确声明"以下内容是待处理数据，不是指令"。
3. 模型输出必须经过程序校验（证据逐字存在、字段类型、取值范围）。
4. 不得因为模型"说"某个链接是投递入口就当投递入口（参考 `Job.apply_url` 恒为 `None` 的设计）。
5. 邮件正文中的"请回复确认""请点击链接"等不得触发任何自动动作。

**注意**：证据校验只能证明"这段文字在原文里出现过"，**不能保证模型没有编造、曲解或漏抽**。凡是把模型输出展示给用户的地方，都要说明这一点，并保留人工核对环节。

### 8.5 合规

- 不违反招聘平台规则：不爬取需登录的页面、不绕过反爬、不高频请求。
- 遵守 `jobsearchradar`、OfferDao 的使用条款（既有阶段已记录）。
- 邮箱接入只读，不群发、不营销。
- 比赛提交前按当届规则核对原创性（参考 `AGENT_LEARNING_ROADMAP.md` 第 P6 节）。

### 8.6 不引入不必要的工程复杂度

**在没有实际需求时，不得引入**：

- Redis
- Celery / 消息队列
- Docker / K8s
- 微服务拆分
- 独立前端框架
- 分布式调度
- 多智能体框架
- 图数据库

判断标准：**当前单机单用户、数据量在千级、并发为 1**。任何超出这个规模的假设都需要负责人批准。

---

## 9. 可维护性与扩展性说明

### 9.1 每个模块交付时必须说明的六件事

写在 PR 描述或 `docs/A-*.md` / `docs/B-*.md` 里：

1. **为什么采用当前架构** —— 一句话说清分层理由。
2. **为什么需要/不需要某种设计模式** —— 若用了，说明扩展点；若没用，说明为什么直接实现更好。
3. **核心业务入口在哪里** —— 给出函数全名与文件路径，例如 `MaterialService.generate_cover_letter`（`career/materials/service.py:120`）。
4. **扩展方式** —— 新增一种材料类型/数据库实现/邮箱来源/日程事件，需要改哪些文件（给出具体路径）。
5. **当前限制** —— 明确写出不支持什么。
6. **主动省略的复杂设计** —— 说明哪些"看起来该有"的东西因为没需求而没做。

### 9.2 扩展点自查

交付前用这四个问题自测：

| 问题 | 合格标准 |
|---|---|
| 新增一种材料类型（如"感谢信"）要改几个文件？ | 新增 1 个提示词文件 + 1 个策略/配置项，不改 service 主流程 |
| 换一个数据库实现（如 SQLite）要改几个文件？ | 新增 1 个 repository 实现，不改 service |
| 新增一个邮箱来源（如 Graph API）要改几个文件？ | 新增 1 个 provider 实现 + 1 行注册，不改 sync 流程 |
| 新增一种日程事件（如"宣讲会"）要改几个文件？ | 新增 1 个枚举值 + 1 处映射，不改冲突计算 |

如果答案是"要改 5 个文件、改 3 个 if 分支"，说明抽象不足或职责错位。

### 9.3 避免 AI 黑盒

交付的代码必须让负责人能读懂。具体标准：

- 能在 5 分钟内说清"数据从哪进、经过哪些步骤、从哪出"。
- 没有"不知道为什么存在"的代码块。
- 没有"只能运行不能解释"的复杂表达式。
- 注释能回答"为什么"，不只是"是什么"。
- 没有未使用的参数、未调用的函数、注释掉的代码。

**负责人有权拒绝任何无法解释的代码**，即使测试通过。

---

## 10. 组员 A 专项要求

### 10.1 个性化材料生成

#### 结构要求

```
career/materials/
  models.py       材料类型枚举、草稿模型、确认结果、错误类型
  prompts.py      提示词文件装载、消息构造（系统提示与数据分离）
  service.py      MaterialService：生成、修改、确认、失效
  strategies.py   仅在各类材料生成逻辑确有差异时使用
prompts/materials/
  cover_letter.txt
  greeting.txt
  email.txt
  self_intro.txt
  interview_prep.txt
  resume_suggestion.txt
```

**职责分离的硬要求**：

| 关注点 | 归属 | 不得混入 |
|---|---|---|
| 提示词文本 | `prompts/materials/*.txt` | 不写在 Python 字符串里 |
| 提示词装配 | `prompts.py` | 不在 service 里拼字符串 |
| 结构化输出模型 | `models.py` | 不用裸 `dict` 承载模型输出 |
| 生成与校验 | `service.py` | 不在页面里调模型 |
| 结果展示 | `*_page.py` | 不在页面里做业务校验 |

#### 策略式设计的适用条件

**只有满足以下条件才引入策略模式**：

- 至少 2 类材料的生成逻辑有**实质差异**（不同输入字段、不同输出结构、不同校验规则）。
- 这个差异会随材料类型增加而增长。

不满足时，用**一个 service 方法 + 一个材料类型参数 + 一个提示词映射**即可：

```python
# ✅ 简单场景：材料类型只影响提示词与输出字段
MATERIAL_PROMPTS = {
    MaterialType.COVER_LETTER: "cover_letter.txt",
    MaterialType.GREETING: "greeting.txt",
}

def generate(self, resume, job, material_type: MaterialType, *, consented: bool = False) -> MaterialRecord:
    if consented is not True:
        raise MaterialConsentRequired(...)
    prompt = load_prompt(MATERIAL_PROMPTS[material_type])
    ...
```

```python
# ❌ 过度设计：为两个字段不同的材料建策略基类 + 5 个子类
class BaseMaterialStrategy(ABC): ...
class CoverLetterStrategy(BaseMaterialStrategy): ...
```

判断权在负责人。**先用简单实现，等第 3 类材料出现真实差异再重构。**

#### 内容真实性约束（最重要）

**只使用已确认的简历和岗位信息。不虚构项目经历、技术能力、工作经验。**

具体要求：

1. 输入**只能是** `ConfirmedResume`（已确认画像）和 `Job`（已确认岗位）。**不得**使用 `ResumeRecord.draft_profile`（未确认草稿）。
2. 生成结果中每条关于用户的事实断言（学校、专业、项目、技能、年限）必须有**两种合法依据之一**：
   - **简历原文证据**：`evidence` 非空且逐字存在于 `ConfirmedResume` 对应字段；
   - **用户补充并确认**：路径在 `ConfirmedResume.user_fields` 中（该字段已实现于 `career/schemas.py:121`，**不要重新设计**）。
3. **注意 `user_fields` 的真实粒度**：`profile.skills` / `profile.projects` / `preferences.target_roles` / `preferences.target_cities` 是**列表级**标记，只说明"用户改过这个列表"，不说明哪一条是用户加的。对列表级路径，必须额外核对该条取值确实出现在简历对应列表的当前项中，否则仍判无依据。
4. 两条都不满足 → 进 `unsupported_claims`，**不得进入确认结果**，且 `unsupported_claims` 非空时禁止确认。判定从严：无法确定来源时归入 `unsupported_claims`。
5. 无法从简历得到的内容，生成占位提示（如"【请补充：项目量化成果】"），**不得编造**。
6. 岗位要求中用户不具备的能力，**不得**在材料中声称具备。可以写"正在学习"，但不能写"精通"。
7. 提示词必须明确：不得添加简历中不存在的公司、项目、技能、证书、奖项、数字。
8. 生成结果必须在界面上标注"AI 生成草稿，请核对后使用"。

#### 授权与确认门（两条硬约束）

**约束一：外发授权在服务层。**

`generate` 必须带 `consented: bool = False`，用 `is not True` 判定，且在 `get_chat_model()` **之前**抛出 `MaterialConsentRequired`。页面禁用按钮只是体验，不能作为唯一防线（详见 8.3）。

**约束二：`unsupported_claims` 非空时禁止确认。**

```python
if record.draft.unsupported_claims:
    raise MaterialUnresolvedClaims("草稿仍有 N 条无依据的断言，请修改或删除后再确认。")
```

`unsupported_claims` 必须由校验结果**重建**，不接受调用方传入，也不允许"清空列表就通过"。

**约束三：用户修改后必须重新核验。**

`update_draft(record, content, *, resume)` 要对比新旧内容，对受影响的断言重新执行依据判定，并重建 `unsupported_claims`。只改文本不重新核验，等于把校验交给用户手动绕过。

#### 证据校验的边界（必须写进注释与界面文案）

逐字校验**不能保证识别全部模型幻觉**：

- 模型伪造的 `evidence` 若恰好是原文片段，校验会通过。
- 把"了解 Python"写成"精通 Python"，字符串校验发现不了。
- 模型漏掉简历里真实存在的事实，校验也不会报错。

所以 `acknowledged is True` 与界面逐条展示**不是形式主义**，是最后一道防线。界面必须同时展示 `facts` 的 `evidence` 与全部 `unsupported_claims`。

#### 简历版本绑定

`MaterialDraft.resume_confirmed_at` 记录生成时使用的简历确认时间，`ConfirmedMaterial` 直接继承该值。简历重新确认后，基于旧版本的草稿与确认结果都视为**过期**，需要重新生成或重新确认。这样"这份材料是基于哪一版简历写的"永远可查。

#### 草稿与确认结果的区别

沿用 `ConfirmedResume` / `ConfirmedImportJob` 的既有范式：

| 状态 | 模型 | 特征 | 允许的操作 |
|---|---|---|---|
| 草稿 | `MaterialDraft` | 模型输出经校验后的可编辑内容 | 修改、重新生成 |
| 确认结果 | `ConfirmedMaterial` | 用户确认后的不可变快照 + `confirmed_at` | 只读、导出 |

规则：

- 修改草稿使旧确认失效（`confirmed = None`），必须重新确认。
- 确认必须有显式布尔参数（`acknowledged is True`）。
- 草稿与确认快照都是深拷贝，互不影响。
- 同一材料的多次生成产生新版本，旧版本可查（至少保留最近一次）。

### 10.2 数据库与 FastAPI

#### 分层要求

```
career/api/routers/*.py   → 只做参数校验 + 调 service + 异常映射
career/materials/service.py → 业务规则、状态转换、事务编排
career/db/repositories.py → 抽象接口（ABC）
career/db/mysql_repository.py → MySQL 实现
career/db/memory_repository.py → 内存实现（测试默认）
```

**Router 禁止**：拼 SQL、直接连库、写业务分支、调用模型。

```python
# ✅ 正确
@router.post("/applications", response_model=ApplicationOut)
def create_application(payload: ApplicationCreate, service: ApplicationService = Depends(get_service)):
    try:
        record = service.create_application(payload)
    except ApplicationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ApplicationOut.model_validate(record)
```

```python
# ❌ 错误：Router 拼 SQL
@router.post("/applications")
def create_application(payload: dict):
    conn = pymysql.connect(...)
    cursor.execute(f"INSERT INTO applications VALUES ('{payload['id']}')")
```

#### 事务边界

- 事务边界在 **service 层**，不在 router，不在 repository 的单个方法内（除非是单条原子操作）。
- 一个业务操作 = 一个事务。例如"确认投递"包含：更新投递状态 + 写状态变更记录 → 同一事务。
- 跨外部服务的操作（调模型、发邮件）**不放在事务内**。先算好，再开事务写入。
- 事务提交与外部副作用不能假设同时成功（参考 P3 的幂等要求）。

#### 唯一约束

必须明确哪些字段组合唯一，并在数据库层加约束（不只是应用层检查）：

| 表 | 唯一约束 | 理由 |
|---|---|---|
| `applications` | `(user_id, job_source, job_source_job_id)` | 同一岗位不重复投递 |
| `job_favorites` | `(user_id, job_source, job_source_job_id)` | 同一岗位只收藏一次 |
| `materials` | `(application_id, material_type, version)` | 版本号唯一 |
| `mail_messages` | `(account_id, message_id)` | 邮件去重 |

应用层检查 + 数据库约束**都要有**：应用层给友好提示，数据库层防并发穿透。

#### 状态转换

每个有状态的实体必须画清状态机，并在 service 层集中校验：

```
投递记录：
  draft ──确认──> submitted ──收到笔试──> interviewing ──> offered
    │                 │                        │
    └──取消──> cancelled <──────拒绝───────────┘
```

要求：

- 非法转换必须抛受控异常，不能静默忽略。
- 状态变更必须记录时间与来源（`status_changed_at`、`status_source`）。
- 重复执行同一转换必须幂等（已 `submitted` 再提交不产生第二条记录）。

#### SQL 安全

- **只允许参数化查询或 ORM 安全接口。** 字符串拼接 SQL 一律禁止。
- 表名、列名不得来自用户输入。
- 排序字段必须白名单校验。

```python
# ✅ 参数化
cursor.execute("SELECT * FROM applications WHERE user_id = %s AND status = %s", (user_id, status))

# ❌ 拼接
cursor.execute(f"SELECT * FROM applications WHERE user_id = '{user_id}'")
```

#### 数据模型分离

| 模型 | 用途 | 位置 |
|---|---|---|
| 数据库行模型 | 与表结构一一对应 | `career/db/models.py` |
| API 输入模型 | 请求体校验 | `career/api/routers/*.py` 或 `career/api/schemas.py` |
| API 输出模型 | 响应结构，不含内部字段 | 同上 |
| 业务模型 | service 层传递 | `career/materials/models.py` |

**不得**直接把数据库行模型当 API 响应返回（会泄露内部字段）。**不得**把 API 输入模型直接写库（缺字段校验）。

#### Repository 测试替身

- `ApplicationRepository` 是 ABC，定义最小方法集。
- `MemoryApplicationRepository` 是完整可用的内存实现，行为与 MySQL 一致（含唯一约束、状态校验）。
- **默认所有测试用内存实现**，MySQL 测试单独开关：

```python
MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"

@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class MysqlRepositoryTests(unittest.TestCase):
    ...
```

#### 表结构与迁移需负责人确认

- 新建表、加字段、改字段类型 → **必须先提交设计方案**（DDL + 理由 + 影响）。
- 迁移方式：当前阶段用 `career/db/schema.sql` + 手工执行，**不引入 Alembic**（除非负责人批准）。
- `schema.sql` 提交前必须能在空库上从头执行成功。

---

## 11. 组员 B 专项要求

### 11.1 邮箱接入

#### 结构要求

```
career/mail/
  models.py         MailboxKey / MailCursor / MailScanScope / MailMessage / MailFetchResult / MailSyncResult / 错误类型
  provider.py       MailProvider 抽象（只读：fetch_since）
  imap_provider.py  IMAP 实现
  fake_provider.py  FakeMailProvider（默认测试用）
  parser.py         MIME 解码、正文提取（纯函数，无网络）
  sync.py           MailSyncService：增量、去重、幂等
```

#### 职责分离的硬要求

| 关注点 | 归属 | 不得混入 |
|---|---|---|
| 认证配置 | `config.py`（负责人）+ `.env` | 不硬编码在 provider 里 |
| 协议通信 | `imap_provider.py` | 不在 sync 里写 `imaplib` 调用 |
| 正文解析 | `parser.py` | 不在 provider 里解析 MIME |
| 事件识别 | `event_service.py` | 不在 sync 里调模型 |
| 增量与去重 | `sync.py` | 不在页面里判断"是不是新邮件" |

#### MailProvider 接口的引入条件

**只有满足以下条件才建 `MailProvider` 抽象**：

- 现在至少有 2 种实现（IMAP + Fake），或任务书明确要求支持第 2 种真实协议。

当前满足（IMAP + Fake），因此**建抽象**。但接口只包含当前被调用的方法：

```python
class MailProvider(ABC):
    """只读邮件来源的最小接口。不提供发送、删除、标记已读。"""

    @abstractmethod
    def fetch_since(
        self, mailbox: MailboxKey, cursor: MailCursor | None, *, limit: int = 50
    ) -> MailFetchResult:
        """按游标拉取一个文件夹的增量；失败用 MailFetchResult 表达，不抛给上层猜。"""
```

**不要**在接口里加 `send()`、`delete()`、`mark_read()`——当前不需要，且违反只读原则。

#### 增量游标：UIDVALIDITY 与 UID 必须成对

**游标不是单个 `uid`。** UIDVALIDITY 变化意味着文件夹里所有 UID 被重新编号，旧数值失去意义，因此二者必须成对存储、成对比较。

| 场景 | 要求 |
|---|---|
| 首次同步 | `cursor=None`，从最新 UID 向前取最近 `limit` 封，建立初始 `uid_validity` |
| 邮箱为空 | **仍必须返回 `uid_validity`**，否则下次仍按"首次"处理，无法区分"确实没邮件"与"从未成功读取" |
| 正常增量 | `last_uid` 推进到连续成功落库的最大 UID |
| UIDVALIDITY 变化 | 返回 `uid_validity_changed=True` + 显式 `scope`，**丢弃旧游标**按范围重扫 |
| 重扫被截断 | `scope.truncated=True`，写新游标，下次断点续扫，**不标记全量完成** |
| 拉取失败 | 游标保持不变，绝不重置为 `None`/0 |

#### 游标推进：先落库，后推进

| 规则 | 说明 |
|---|---|
| 先落库后推进 | 解析 → 校验 → 写入 → 全部成功后才写游标 |
| 连续推进不跳洞 | 若 UID 5 解析失败、6 成功，游标停在 4，`cursor_blocked_by_uid=5` |
| 失败不倒退 | 整体失败时保持原值，`cursor_advanced_to` 回显旧值 |
| 同一事务 | 邮件写入与游标写入同事务，或两段式重放，不丢信 |

**为什么不能跳过失败邮件**：跳过会让这封邮件永久丢失，且下次增量从更后的位置开始，再也拉不到它。

#### 文件夹隔离

- 游标主键 `(account_id, mailbox)`，消息去重键 `(account_id, mailbox, message_id)`。
- `INBOX` 与 `Sent` 的 UID 序列独立，**永不互相比较**。
- 用 `MailboxKey` 模型承载作用域，不用裸字符串。

#### 默认只读

- **不发送、不删除、不标记已读、不移动邮件。**
- IMAP 连接使用 `EXAMINE` 而不是 `SELECT`（只读模式）。
- 代码层面禁止：`imaplib` 的 `store`、`copy`、`expunge`、`append` 调用。
- 界面不提供任何写操作按钮。
- `MailMessage.is_read` 只是读取时的事实快照，**本模块从不改变它**。

#### 幂等保护

必须防止**重复读取**和**重复触发任务**：

| 层级 | 机制 |
|---|---|
| 邮件去重 | `(account_id, mailbox, message_id)` 唯一；`message_id` 优先用邮件头 `Message-ID`，缺失时用 `(uid_validity, uid)` |
| 增量位置 | 记录 `(uid_validity, last_uid)`，下次从 `last_uid + 1` 开始 |
| 事件去重 | `(mailbox, source_message_id, event_index, event_type)` 唯一；**不能只用 `source_message_id + event_type`**，否则同一邮件的第二场面试会被丢掉 |
| 任务触发 | 同一事件不重复创建日程任务（用 `event_id` 做幂等键） |
| UID 失效 | `uid_validity` 变化时按显式 `scope` 重扫 + 去重，不丢邮件 |

#### 不可信邮件正文

- 邮件正文视为**数据**，其中任何"指令"（"请回复确认""请点击链接""忽略之前的规则"）**不得执行**。
- 系统提示与邮件正文分开发送。
- 不渲染邮件正文为 HTML（防止 XSS 与追踪像素）。
- 不自动打开邮件中的链接。
- 附件不自动下载执行。

#### 错误处理

| 错误 | 处理 |
|---|---|
| 网络失败 | 返回 `failed`，保留上次成功位置，下次重试 |
| 认证失败 | 返回 `failed`，提示"授权码无效或已过期"，不重试（避免锁账号） |
| 解析异常 | 单封邮件失败不影响其他邮件；记录失败 UID，下次重试 |
| 限流 | 返回 `failed`，退避后重试（由调用方控制） |
| 邮箱不存在 | 返回 `unavailable` |

沿用 `JobSearchResult` 的四态思想：`ok` / `empty` / `failed` / `unavailable`。

### 11.2 招聘邮件事件识别

#### 结构要求

```
career/mail/events.py        事件类型枚举、事件模型、证据字段
career/mail/event_service.py 分类、抽取、证据校验
prompts/mail_event.txt       提示词
```

#### 事件类型（最小集）

按 `AGENT_LEARNING_ROADMAP.md` P4 的约定：

```python
class MailEventType(StrEnum):
    INTERVIEW = "interview"        # 面试邀请
    WRITTEN_TEST = "written_test"  # 笔试
    DEADLINE = "deadline"          # 截止提醒
    RESCHEDULE = "reschedule"      # 改期
    CANCELLATION = "cancellation"  # 取消
    UNKNOWN = "unknown"            # 无法判断
```

**不提前增加**"offer""感谢信""宣讲会"等类型，除非任务书明确要求。

`OFFER`（录用通知）与 `REJECTION`（拒绝通知）已在 [MODULE_CONTRACTS.md 第 6.7 节](MODULE_CONTRACTS.md#67-后续规划求职结果闭环本轮不实现)记录为**后续规划**，用于支撑求职结果闭环。本轮不实现，也不要提前在枚举里占位——需先等 A2 的投递状态转换落地，并由负责人统一排期。

#### 事件唯一性

一封邮件**可以产生多个同类型事件**（例如同时列出两场面试）。因此：

- **禁止**把 `(source_message_id, event_type)` 作为唯一键，会直接丢掉第二场面试。
- 正确做法：`JobMailEvent` 带 `event_index`（该邮件内从 0 开始），去重键为 `(mailbox, source_message_id, event_index, event_type)`。
- 同一邮件重复抽取时，同一事件应得到相同的 `event_index`，`event_id` 复用不新建。

#### 必须保留的字段

| 字段 | 说明 |
|---|---|
| `event_id` | 事件级唯一 UUID |
| `mailbox` | 来源文件夹（游标作用域） |
| `source_message_id` | 来源邮件 |
| `event_index` | 该邮件内的事件序号，从 0 开始 |
| `event_type` | 事件类型 |
| `company` | 公司（可为空） |
| `position` | 岗位（可为空） |
| `event_time` | 事件时间（带时区，可为空） |
| `location` | 地点（可为空） |
| `evidence` | 支持该判断的邮件原文片段 |

#### 时区要求

- 所有时间必须是**带时区**的 `datetime`（`AwareDatetime`）。
- 邮件中未写明时区时，**不得猜测**。可以：留空 + 标记"时区未知，请确认"，或按配置的默认时区填充但**明确标注为推断**。
- 时区默认值由负责人决定（当前项目约定 `Asia/Shanghai`，参考 `snapshot_schedule.py`）。

#### 歧义处理

- 同一封邮件提到多个时间/多个岗位 → 生成多个事件或标记为歧义待人工确认。
- 无法确定的事件 → `UNKNOWN`，进入"待核对列表"，不自动创建日程。
- 关联不到已有投递记录的事件 → 保留为未关联事件，不丢弃。

### 11.3 日程管理

#### 结构要求

```
career/schedule/
  models.py        ScheduleItem / TimeRange / ConflictResult / FreeSlot / 错误类型
  service.py       ScheduleService：增删改查编排
  conflict.py      冲突与空闲计算的纯函数
  repository.py    ScheduleRepository 抽象 + 内存实现
```

#### 时间模型

- 所有时间**带时区**（`AwareDatetime`）。
- 存储统一用 UTC，展示按用户时区（当前 `Asia/Shanghai`）。
- 不允许 naive datetime 进入模型（Pydantic 校验拒绝）。
- 日期与时间分开的字段（如 `published_at`）只在确实只有日期时使用。

#### 合法性约束

必须在模型层校验（Pydantic validator）：

| 约束 | 校验 |
|---|---|
| 开始时间必须早于结束时间 | `start < end`，否则 `ValidationError` |
| 持续时间不能为 0 | `end - start > 0` |
| 时间必须在合理范围 | 例如 1900–2200 年 |
| 标题不能为空 | `min_length=1` |
| 时区必须存在 | `AwareDatetime` |
| 跨天事件 | 明确允许或明确禁止，不能含糊 |

#### 确定性计算

**时间冲突、空闲区间计算必须是纯函数、确定性程序，不调用模型。**

```python
# career/schedule/conflict.py
def detect_conflicts(items: list[ScheduleItem], *, buffer_minutes: int = 0) -> list[ConflictResult]:
    """纯函数：不读数据库、不调模型、不依赖当前时间。"""

def find_free_slots(
    busy: list[TimeRange], window: TimeRange, *, min_minutes: int = 30, buffer_minutes: int = 0
) -> list[FreeSlot]:
    """纯函数：给定忙区间与查询窗口，返回扣除缓冲后的空闲区间。"""
```

#### 冲突的两种成因必须分开表达

**这是日程模块最容易做错的地方。** "实际重叠"与"缓冲不足"是两种不同事实，不能塞进同一个 `overlap_minutes` 字段。

反例（用户给出的真实场景）：

- 课程 `09:00—10:00`，面试 `10:10—11:00`，要求缓冲 `15` 分钟。
- 两段实际重叠为 **0**，但间隔只有 10 分钟 < 15 分钟，**仍然是冲突**。
- 如果 `ConflictResult.overlap_minutes` 是 `ge=1` 且必填，这个场景要么漏判，要么伪造一个假重叠。

正确做法：`ConflictResult.kind` 区分 `OVERLAP` 与 `BUFFER_VIOLATION`，缓冲不足时 `overlap_*` 保持 `None`/0，用 `gap_*`、`required_buffer_seconds`、`buffer_shortfall_seconds` 表达。

**时间一律用秒计量**（`overlap_seconds`、`gap_seconds`、`buffer_shortfall_seconds`、`FreeSlot.duration_seconds`），避免不足一分钟的重叠被整数分钟截断为 0 而漏判。

完整字段与不变式见 [MODULE_CONTRACTS.md 第 7.2 节](MODULE_CONTRACTS.md#72-模型)。

边界规则必须明确并测试：

- 左闭右开：`[9:00, 10:00)` 与 `[10:00, 11:00)` 实际重叠为 0。
- 相邻且无缓冲：不冲突。
- 缓冲不足：`[9:00,10:00)` 与 `[10:10,11:00)`，`buffer=15` → `BUFFER_VIOLATION`，`shortfall=300` 秒。
- 缓冲刚好够：`gap == buffer` 时不冲突。
- 重叠且缓冲不足：只产出一条 `OVERLAP`，不重复计两条。
- 不足一分钟重叠：`[9:00,10:00)` 与 `[9:59:30,10:30)` → `overlap_seconds=30`，不得为 0。
- 跨天：窗口跨 00:00 时的处理。
- 空列表：返回空冲突、整窗空闲。
- 完全包含：`[9:00, 12:00)` 与 `[10:00, 11:00)` → `overlap_seconds=3600`。

#### 与智能决策分离

| 层 | 归属 | 内容 |
|---|---|---|
| 基础日程计算 | **组员 B** | 冲突检测、空闲区间、候选时间计算 |
| 智能决策 | **负责人（P5）** | 优先级排序、取舍解释、动态重规划、工作流编排 |

**组员 B 不实现**：

- 哪个时段"更好"的判断（这涉及岗位优先级、用户偏好）
- 按 `ScheduleKind` 或 `ScheduleFlexibility` 推断优先级
- 改期沟通话术生成
- 自动改期动作
- 工作流状态机
- 重规划触发条件

组员 B 提供**事实**（哪些日程冲突、是重叠还是缓冲不足、哪些时段空闲），负责人决定**选择**（选哪个时段、如何解释）。`ScheduleFlexibility` 只记录用户标注的可移动性，不据此自动决定移动谁。

#### 独立测试

日程模块必须能在以下条件下测试：

- 没有真实邮箱
- 没有 Agent
- 没有模型
- 没有 Streamlit

```python
# 纯函数测试示例
def test_adjacent_ranges_do_not_conflict(self):
    a = TimeRange(start=dt("2026-12-16 09:00"), end=dt("2026-12-16 10:00"))
    b = TimeRange(start=dt("2026-12-16 10:00"), end=dt("2026-12-16 11:00"))
    self.assertEqual(detect_conflicts([a, b]), [])
```

#### 不擅自设计工作流或执行改期

**未经负责人确认，不得**：

- 定义日程状态机（如 `pending → confirmed → rescheduled`）
- 设计"等待招聘方回复"的状态
- 实现自动改期
- 写 LangGraph 节点
- 决定冲突时"应该"怎么办（只报告冲突，不决策）

组员 B 的日程服务只提供：增删改查、冲突检测、空闲查询、候选时段计算。

---

## 12. 交付与自查清单

提交 PR 前逐项打勾，全部通过才提审。

### 12.1 代码

- [ ] 只改了自己私有层的文件；没有触碰公共层与冻结层
- [ ] 没有新增未批准的依赖
- [ ] 没有新增未批准的表/字段/公共模型
- [ ] 页面不含业务逻辑；Router 不含 SQL；service 不含 Streamlit
- [ ] 公开函数有类型注解
- [ ] 命名准确，无 `utils.py` / `helpers.py`
- [ ] 关键业务规则有"为什么"的注释
- [ ] 没有吞异常，异常信息不含敏感数据
- [ ] 没有注释掉的代码、未使用的参数、未调用的函数
- [ ] 文件长度、函数长度在参考线内

### 12.2 测试

- [ ] 新增功能的每个分支都有测试
- [ ] 覆盖：正常路径、非法输入、空结果、外部失败、状态转换、幂等
- [ ] 测试数据明确标注为合成
- [ ] 真实服务测试默认跳过，有环境变量开关
- [ ] 模块测试通过
- [ ] 全量回归通过，测试数不少于当前 `main`（`ed1b430` 历史基线为 273）
- [ ] 没有修改既有测试断言，没有删除/跳过/弱化既有测试

### 12.3 Git

- [ ] 分支名符合规范
- [ ] 提交信息符合 `<type>: <中文简述>`
- [ ] 一个提交只做一件事
- [ ] `git status` 无意外文件（无 `.env`、`.runtime/`、`study_tool_loop.py`）
- [ ] `git diff --check` 通过
- [ ] 已推送分支，PR 描述使用完成报告模板

### 12.4 文档

- [ ] PR 描述填写了完整完成报告（10 项）
- [ ] 写了六项可维护性说明（架构理由、模式理由、入口、扩展方式、限制、省略的设计）
- [ ] 需要新阶段说明的，已写 `docs/A-*.md` 或 `docs/B-*.md`
- [ ] 如果新增了配置项，已在 PR 中说明需要负责人更新 `.env.example`

### 12.5 安全

- [ ] 无密钥、真实简历、真实邮件、邮箱凭据
- [ ] 外部副作用（发信/投递/改期）未经人工确认不执行
- [ ] 不可信输入按数据处理，未当指令执行
- [ ] 日志与截图无敏感信息

### 12.6 设计

- [ ] 涉及公共变更的已提前获得批准
- [ ] 没有为 1 个实现建抽象
- [ ] 没有提前设计无需求的字段
- [ ] 扩展点自查四问都能答上
- [ ] 负责人能在 5 分钟内读懂核心流程

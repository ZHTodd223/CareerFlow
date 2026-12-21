# CareerFlow 三人并行开发手册

本目录是 CareerFlow 从「单人顺序开发」转为「三人并行开发」后的唯一协作入口。它只回答三件事：**谁负责什么、现在做到哪、下一步做什么**。具体规则、接口和任务细节在另外五份文档里，本文不重复。

> 本目录的所有内容都是**规划文档**，不包含业务实现。文档描述的行为只有在对应源码和测试提交后才算生效。

## 1. 开发基线（写文档时已核对真实仓库）

| 项目 | 事实 |
|---|---|
| 基线分支 | `main` |
| 基线提交 | `ed1b430`（P2-02-F 最终验收文档）；功能提交 `4ddde52`（P2-02-F 手动导入 JD） |
| 远端 | `https://github.com/ZHTodd223/CareerFlow.git`，`origin/main` 与本地一致 |
| 语言与工具 | Python 3.12.13、`uv`、`unittest`（**不是 pytest**） |
| 全量测试 | `ed1b430` 上为 `Ran 273 tests` → 268 通过、5 项跳过（`test_resume_live` 2 项、`test_manual_job_live` 3 项，均为可选真实模型测试）。**这是历史记录，不是永久基线**：回归基准始终是最新 `main` |
| 最新全量回归 | P6-B 分支 `feat/p6b-feedback-review`（基线 `origin/main @ 775d813`）上为 `Ran 905 tests` → 全部通过、26 项跳过（可选真实模型测试、真实 MySQL 专项测试）。**这是历史记录，不是永久基线**：回归基准始终是最新 `main` |
| 页面 | `app.py` 注册 4 个 `st.Page`：对话、岗位搜索、导入岗位、简历管理 |
| 已装依赖 | `langchain 1.3.14`、`langchain-core 1.5.3`、`langchain-openai 1.4.2`、`pydantic 2.13.4`、`pydantic-settings 2.15.0`、`streamlit 1.61.1`、`httpx 0.28.1`、`apscheduler 3.11.3`、`jobsearchradar 3.0.0`、`pypdf 6.15.0`、`langgraph 1.2.10`（**传递依赖，未在 `pyproject.toml` 声明**） |
| **未装依赖** | `fastapi`、`sqlalchemy`、`pymysql`、`langgraph-checkpoint-sqlite`、`pytest`。`uvicorn 0.52.1` 仅作为 `chromadb` 的传递依赖出现在锁文件里，`pyproject.toml` 未声明。组员 A 的 FastAPI/MySQL 任务必须先由负责人批准并加入依赖，不能自行 `pip install` 后提交 |
| 工作区残留 | 根目录未跟踪的 `study_tool_loop.py` 属于历史学习实验，**不是任何人的任务产物，任何人不得删除或提交它** |

任何人开始开发前，先在本机执行一次基线确认：

```bash
git switch main
git pull --ff-only
uv sync --locked
uv run python -m unittest discover -s tests -v
```

`ed1b430` 上应看到 `Ran 273 tests` / `OK (skipped=5)`。但这只是历史记录：**回归基准始终是最新 `main`**，别人合并新功能后数字会变。

判断标准：测试数不少于当前 `main`、无 failure/error、**跳过的测试不计为通过**。数字对不上就先停下来说明，不要在自己的分支上"顺手修好"。

## 2. 角色与职责边界

| 角色 | 一句话定位 | 核心产出 | 不做什么 |
|---|---|---|---|
| **负责人（我）** | 架构与 Agent 核心的唯一决策者 | 公共数据模型、模块契约、P2-03 岗位匹配、P2-05 Agent 工具、P3 工作流、P5 智能日程决策、代码审查与合并、最终联调 | 不替组员写业务 CRUD；不在组员分支上直接改代码 |
| **组员 A** | 后端业务开发 | 个性化求职材料生成、MySQL 持久化、FastAPI 接口、对应页面与接口测试 | 不决定 LangGraph 状态结构、工作流逻辑、人工确认执行机制；不改公共模型 |
| **组员 B** | 邮件与日程基础服务 | 邮箱只读接入、招聘邮件事件识别、确定性日程计算、对应页面与测试数据 | 不做 Agent 核心决策、动态重规划、自动发送外部邮件；不改公共模型 |

**判断边界的一句话规则**：凡是"需要跨模块协调、会影响别人正在写的代码、或决定状态机怎么走"的事情，都归负责人；凡是"输入明确、输出明确、可独立测试"的业务能力，归组员。

## 3. 文档地图

| 文档 | 谁必须读 | 什么时候读 |
|---|---|---|
| [README.md](README.md)（本文） | 全部 | 第一次进入、每次同步进度 |
| [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md) | 全部 | **开始任何编码前必读**，写代码时随时回查 |
| [MODULE_CONTRACTS.md](MODULE_CONTRACTS.md) | 全部 | 定义输入输出、写测试替身、联调前 |
| [TASK_LEAD.md](TASK_LEAD.md) | 负责人 | 规划与审查 |
| [TASK_A.md](TASK_A.md) | 组员 A + 负责人 | A 开发全程 |
| [TASK_B.md](TASK_B.md) | 组员 B + 负责人 | B 开发全程 |

**组员的最小阅读集**：`README.md` → `DEVELOPMENT_GUIDE.md` → `MODULE_CONTRACTS.md` 中与自己相关的章节 → 自己的任务书 → 任务书点名要求阅读的源码文件。读完这五份就能独立开工，不需要等负责人讲解。

已有阶段文档继续作为事实来源，**不复制、不改写**，只在需要时引用：

- [AGENT_LEARNING_ROADMAP.md](../../AGENT_LEARNING_ROADMAP.md)：P1–P6 的阶段目标、预算与验收剧本（P3/P5 的验收剧本在这里）
- [README.md](../../README.md)：启动方式与各阶段一句话说明
- `docs/P2-01.md` … `docs/P2-02-F.md`：已交付阶段的设计、测试与限制
- `docs/evidence/P2-02-A/`：数据源预研的脱敏证据

本目录与上述文档冲突时，**以本目录的协作规则为准，以既有阶段文档的技术事实为准**；发现事实性冲突，报告负责人修订。

## 4. 目录所有权速查表

完整规则见 [DEVELOPMENT_GUIDE.md 第 2 节](DEVELOPMENT_GUIDE.md#2-代码与目录所有权)。速查：

| 路径 | 所有者 | 组员能否直接改 |
|---|---|---|
| `app.py`、`config.py`、`pyproject.toml`、`uv.lock`、`.env.example` | 负责人 | ❌ 只能提变更方案 |
| `career/schemas.py`、`career/jobs/models.py`、`career/jobs/provider.py`、`career/jobs/service.py`、`career/jobs/__init__.py` | 负责人 | ❌ 只能提变更方案 |
| `career/jobs/job_radar.py`、`offerdao.py`、`snapshot_*.py`、`manual_job_*.py`、`career/parsers/`、`career/resume_service.py` | 负责人（已冻结） | ❌ 只读 |
| `career/resume_page.py`、`career/job_import_page.py`、`career/job_search_page.py` | 负责人（已冻结） | ❌ 只读 |
| `agent/`、`memory/`、`rag/`、`model/`、`prompts/system.txt`、`prompts/resume.txt`、`prompts/rag.txt`、`prompts/job_import.txt` | 负责人 | ❌ 只读 |
| `career/matching/`、`career/agent_tools/`、`career/workflows/`、`career/ui.py` | 负责人 | ❌ 只读 |
| `career/materials/`、`career/db/`、`career/api/`、`career/materials_page.py`、`career/application_page.py`、`prompts/materials/` | 组员 A | ✅ 自己范围内 |
| `career/mail/`、`career/schedule/`、`career/mail_page.py`、`career/schedule_page.py` | 组员 B | ✅ 自己范围内 |
| `tests/test_materials*.py`、`test_db*.py`、`test_api*.py`、`test_application*.py` | 组员 A | ✅ |
| `tests/test_mail*.py`、`test_schedule*.py` | 组员 B | ✅ |
| 其他既有 `tests/test_*.py` | 负责人 | ❌ 不得修改既有断言 |
| `docs/team/` | 负责人 | ❌ 只读；需要修订时提方案 |
| `docs/P2-*.md`、`docs/evidence/` | 负责人 | ❌ 只读（A/B 的新阶段说明写到 `docs/A-*.md`、`docs/B-*.md`） |
| `README.md`（根目录） | 负责人 | ❌ 只读 |

**新增文件前先查这张表**。表里没有的路径，默认归负责人；先问再建。

## 5. 依赖图与并行波次

```
                       ┌──────────────────────────────┐
                       │ 公共契约（负责人，W0 冻结）    │
                       │ Job / ConfirmedResume 复用约定 │
                       │ 匹配结果 / 材料 / 投递 / 事件  │
                       │ 日程 / 工具结果 七类契约       │
                       └───────┬──────────────┬───────┘
                               │              │
              ┌────────────────┘              └───────────────┐
              ▼                                               ▼
   ┌──────────────────────┐                        ┌──────────────────────┐
   │ A1 求职材料生成       │                        │ B1 邮箱只读接入       │
   │ （仅依赖已有模型）     │                        │ （FakeMailProvider）  │
   └──────────┬───────────┘                        └──────────┬───────────┘
              │                                               │
              ▼                                               ▼
   ┌──────────────────────┐                        ┌──────────────────────┐
   │ A2 持久化 + Repository│                        │ B2 招聘邮件事件识别   │
   │ （先 Fake，后 MySQL）  │                        │ （合成邮件夹具）      │
   └──────────┬───────────┘                        └──────────┬───────────┘
              │                                               │
              ▼                                               ▼
   ┌──────────────────────┐                        ┌──────────────────────┐
   │ A3 FastAPI 接口       │                        │ B3 日程与冲突检测     │
   │ （TestClient）        │                        │ （纯函数，无依赖）    │
   └──────────┬───────────┘                        └──────────┬───────────┘
              │                                               │
              └───────────────┬───────────────────────────────┘
                              ▼
                ┌─────────────────────────────────┐
                │ 负责人：P2-03 匹配 → P2-05 工具  │
                │ → P3 工作流 → P5 动态重规划      │
                └─────────────────────────────────┘
```

**关键结论：三个人可以第一天就并行开工。** A 的 A1 和 B 的 B3 完全不依赖任何未完成模块；B1 用 `FakeMailProvider` 起步；A2 先用 `Repository` 接口 + 内存实现起步。负责人同步写 P2-03 匹配（只依赖已完成的 `ConfirmedResume` 与 `Job`）。

**波次是参考节奏，不是硬性同步点。** 真正的推进规则见下一节的依赖驱动机制。

| 波次 | 组员 A | 组员 B | 负责人 |
|---|---|---|---|
| W0 契约期 | 读文档、写 A1 设计方案、建分支 | 读文档、写 B3 设计方案、建分支 | 冻结七类契约、抽出 `career/ui.py`、发布契约变更公告 |
| W1 独立期 | A1 材料生成（离线可测） | B3 日程确定性计算 + B1 Fake 链路 | P2-03 匹配模型与硬约束筛选 |
| W2 依赖期 | A2 Repository + Fake → MySQL | B1 真实 IMAP 只读 + B2 事件识别 | P2-03 模型解释与不确定性、P2-05 工具契约 |
| W3 接口期 | A3 FastAPI + 页面 | B2 结构化输出校准 + 邮件页面 | P2-05 工具实现、P3 工作流骨架 |
| W4 联调期 | 后端联调、接口测试 | 日程页面、测试数据 | P3 中断恢复与幂等、P5 冲突决策 |
| W5 收口 | 回归、使用说明 | 回归、验收数据 | 全量回归、合并、演示串联 |

## 6. 里程碑与验收门（依赖驱动）

**采用依赖驱动机制，不采用"全队同步"机制。**

规则：**各组员通过自身任务验收，并满足下一阶段的依赖条件后，即可继续开发，不必等待其他组员完成同一波次。**

例如：A 完成 A1 并通过验收后，可以直接开始 A2（A2 只依赖自己的 Repository 接口，不依赖 B 的任何产出），不需要等 B 的 B1 完成。

| 门 | 判定条件（全部满足） | 谁能通过后继续 |
|---|---|---|
| G0 契约门 | 七类契约在 `MODULE_CONTRACTS.md` 定稿；三份任务书无职责重叠；每人能说清自己的第一个可测行为 | 全体（一次性） |
| G1 独立门 | 该组员的第一个独立任务（A1 或 B3）离线测试通过；不依赖对方代码；全量回归通过且数不减 | **该组员单独通过即可推进**，不等另一人 |
| G2 持久门 | A2 的 Repository 接口 + Fake 有测试；MySQL 实现有真实库验收记录；表结构经负责人签字 | 组员 A 单独通过即可进入 A3 |
| G3 接口门 | A3 每个路由有参数校验与异常映射测试；`/docs` 可打开；接口契约与 `MODULE_CONTRACTS.md` 一致 | 组员 A 单独通过即可进入 A4 |
| G4 联调门 | 跨模块调用使用真实服务而非 Mock 跑通一次；差异记录在案 | 涉及双方；由负责人组织 |
| G5 收口门 | 全量回归通过且测试数不少于当前 `main`；无新增未跟踪文件；README 与阶段文档已更新 | 全体 |

**唯一的强制同步点**是 G4 联调门与 G5 收口门，因为它们本质上需要多方产物同时存在。其余门都是"自己过自己那道"。

**门不过怎么办**：自己修，不要等。若门的条件依赖他人产物（例如 G4），报告负责人协调，同时继续做自己范围内不依赖的部分。

## 7. 任务进度表

维护规则：**只由负责人更新本表**。组员在 PR 描述和完成报告里写自己的状态，不改这里，避免并发编辑冲突。

状态取值：`未开始` / `设计中` / `开发中` / `自测通过` / `待审查` / `已合并` / `阻塞`。

| 编号 | 任务 | 负责人 | 开发状态 | 审查状态 | 依赖阻塞 |
|---|---|---|---|---|---|
| L0 | 公共契约冻结与 `career/ui.py` 抽取 | 负责人 | 已合并 | 已合并（PR #2） | 无 |
| L1 | P2-03 匹配结果模型与硬约束筛选 | 负责人 | 已合并 | 已合并（PR #3） | 无（依赖已有 `ConfirmedResume`/`Job`） |
| L2 | P2-03 模型解释与不确定性标注 | 负责人 | 已合并 | 已合并（PR #4） | L1（已满足） |
| L3-A | P2-05 Agent 工具（search_jobs / match_jobs / explain_job_match） | 负责人 | 已合并（PR #6） | — | 无（只用已实现的 L1/L2） |
| L3-B1 | 日程只读工具（check_schedule_conflicts / find_free_slots） | 负责人 | 已合并（PR #14） | — | B3（已合并） |
| L3-B2 | 材料草稿生成工具（generate_material） | 负责人 | 已合并（PR #18） | — | A1（已合并）、L3-A |
| L3-B3 | 招聘邮件事件查询工具（list_mail_events） | 负责人 | 已合并（PR #21） | — | B2（已合并） |
| L3-B4 | 其余工具（list_applications 投递记录只读查询） | 负责人 | 已合并（PR #25） | — | A2、I2（已合并） |
| I1 | 应用层集成：邮件/日程页面导航与共享日程仓储 | 负责人 | 已合并（PR #19） | — | B3、B4（已合并） |
| I2 | 业务数据、材料/投递页面集成与统一业务服务装配 | 负责人 | 已合并（PR #24） | — | A2、A3、A4（已合并） |
| L4-A | P3-01 审批图骨架（interrupt / Command / 内存检查点） | 负责人 | 已合并（PR #7） | — | L3-A |
| L4-B | P3-02 跨进程恢复（SQLite 检查点 + 演示业务仓储） | 负责人 | 已合并（PR #8） | — | L4-A |
| L4-C | P3-03 正式模拟投递审批、MySQL 业务事务与幂等执行 | 负责人 | 已合并（PR #26） | — | L4-B、A2、I2（已合并） |
| L5-A | P5 确定性冲突决策与候选方案 | 负责人 | 已合并（PR #10） | — | 无（只依赖已合并的 B3） |
| L5-B1 | P5 日程规划工作流骨架与多阶段人工确认 | 负责人 | 已合并（PR #11） | — | L5-A（已合并） |
| L5-B2 | P5 招聘方回复处理、动态重规划与受控日程登记 | 负责人 | 已合并（PR #12） | — | L5-B1（已合并） |
| L5-B3 | 招聘邮件事件与动态重规划工作流集成 | 负责人 | 已合并（PR #22） | — | L5-B2、B2、I1（已合并） |
| L5-C | P5-L5C 日程与动态规划持久化、事务幂等及重启恢复 | 负责人 | 待审查（PR #27） | — | L5-B3、I1、I2、L4-C（已合并） |
| P6-A | 真实环境补验与可重复演示准备 | 负责人 | 已合并（PR #29） | — | L5-C（已合并） |
| P6-B | 反馈、AI 复盘、搜索建议预填与只读提醒 | 负责人 | 待审查（P6-B 分支） | — | P6-A（已合并） |
| A1 | 个性化求职材料生成 | 组员 A | 已合并（PR #5） | 已通过（真实模型验收 2026-12-18） | 无 |
| A2 | 业务数据持久化（Repository + MySQL） | 组员 A | 已合并（PR #17） | — | 无 |
| A3 | FastAPI 接口开发 | 组员 A | 已合并（PR #20） | — | A2（已合并） |
| A4 | 材料/投递页面与后端联调 | 组员 A | 已合并（PR #23） | — | A1、A2、A3（已合并） |
| B1 | 邮箱只读接入与增量去重 | 组员 B | 已合并（PR #13） | — | 无 |
| B2 | 招聘邮件事件识别 | 组员 B | 已合并（PR #15） | — | B1（已合并） |
| B3 | 基础日程与冲突检测 | 组员 B | 已合并（PR #9） | — | 无 |
| B4 | 邮件/日程页面、测试数据、验收 | 组员 B | 已合并（PR #16） | — | B1、B2、B3（已合并） |

## 8. 任务完成报告模板

每次交付（一个 PR）必须在本人的 PR 描述里填写，**不要另建文档**。负责人按此逐项审查。

```markdown
## 任务完成报告

### 1. 任务编号
A1-2（求职信生成）/ 对应 PR #12

### 2. Git
- 分支：feat/a1-materials-cover-letter
- 提交 SHA：3f9c2ab
- 基线：main @ ed1b430

### 3. 实际新增和修改的文件
- 新增：career/materials/prompts.py、career/materials/service.py
- 修改：career/materials/models.py（仅新增 CoverLetterDraft 字段，已在设计说明中获批）
- 未修改任何公共文件

### 4. 已实现功能
- 输入 ConfirmedResume + Job，生成求职信草稿
- 草稿与用户确认结果分开保存
- 生成内容中的每条经历断言都能回指简历原文

### 5. 核心代码及接口
- MaterialService.generate_cover_letter(resume: ConfirmedResume, job: Job) -> MaterialRecord
- 异常：MaterialInputError（输入不足）、MaterialGenerationError（模型失败）

### 6. 自动化测试结果
命令：uv run python -m unittest tests.test_materials tests.test_materials_page -v
结果：Ran 18 tests / OK
全量回归：uv run python -m unittest discover -s tests -v
       → Ran N tests / OK (skipped=M)；N 不少于当前 main，M 项不计为通过

### 7. 真实验收结果
- 真实模型（deepseek-flash）合成简历 + 合成岗位：生成 1 封求职信，未出现简历外的公司/项目
- 未提交任何真实简历或真实岗位正文

### 8. Mock 依赖及待联调内容
- 岗位匹配结果用合成 Job，未接 P2-03
- 待联调：负责人 P2-05 工具需要 generate_cover_letter 的稳定返回

### 9. 已知问题
- 长 JD（>8000 字）时模型偶发截断，已在提示词中限制引用长度，未做分片

### 10. 是否满足阶段验收标准
满足 A1 验收项 1–4；验收项 5（页面）在 A4 完成
```

**报告纪律**：

- 没有真实执行过的测试不许写"通过"。
- 跳过项要写明"跳过"及原因，**跳过的测试不计为通过**。
- Mock 结果与真实验收结果必须分栏，不得混写。

## 9. 同步节奏

不引入 Jira/飞书项目等额外系统，只用 GitHub + 本目录 Markdown。

| 频率 | 形式 | 内容 |
|---|---|---|
| 每天开工前 | 分支内 `git fetch origin`，看 `docs/team/README.md` 第 7 节 | 确认自己没有被别人阻塞 |
| 每天收工前 | PR 描述追加一行进度 | 今天完成什么、明天做什么、卡在哪 |
| 通过自己的验收门后 | 直接在 PR 里说明，继续下一项任务 | **不需要等同一波次的其他人** |
| G4 联调门 / G5 收口门 | 负责人组织，在 PR 上给出 `Gx 通过 / 不通过` | 不通过要写明缺哪一项 |
| 遇到契约冲突 | **立即停手**，在 PR 里写清冲突点并 @ 负责人 | 不自行"先兼容一下" |

**阻塞的处理顺序**：先查 `MODULE_CONTRACTS.md` 有没有 Mock 方案 → 没有就按任务书的 Mock 方案自己造替身 → 仍然阻塞才找负责人。不允许用"等对方写完"作为停工理由。

## 10. Git 协作要点

完整规则见 [DEVELOPMENT_GUIDE.md 第 3 节](DEVELOPMENT_GUIDE.md#3-git-协作规则)，这里只列四条最容易违反的：

1. **一个任务一个分支**，完成后提 PR，负责人审查合并。
2. **已推送的分支不允许擅自 `rebase` 或强制推送**，包括自己的功能分支。需要同步 `main` 时用 `git merge origin/main`。
3. **公共文件冲突由负责人处理**，组员不自行"合并一下"。
4. **组员不得自行合并自己的 PR**，也不得直接推 `main`。

## 11. 与既有文档的关系

- 本目录**不重复**记录已完成阶段的技术细节。要了解 `Job`、`ConfirmedResume`、`ManualJobStore` 的真实字段和行为，读 `career/jobs/models.py`、`career/schemas.py` 和 `docs/P2-01.md`、`docs/P2-02-F.md`。
- 本目录**只新增**三件东西：协作规则、跨模块契约、三个人的任务书。
- 阶段验收剧本（例如 P5 的"周三 14–16 点必修课"剧本）已在 [AGENT_LEARNING_ROADMAP.md](../../AGENT_LEARNING_ROADMAP.md) 中，任务书只引用不重写。
- 新增阶段说明文档的命名：组员写 `docs/A-<任务号>.md`、`docs/B-<任务号>.md`；负责人沿用 `docs/P3.md`、`docs/P5.md`。

## 12. 出问题时的第一反应

| 症状 | 先做什么 |
|---|---|
| 想改的文件在别人名下 | 停手，提变更方案（模板见 DEVELOPMENT_GUIDE 第 4.6 节） |
| 两个人都改了同一个文件 | 谁先合并谁保留；后合并者 `git merge` 解决，**不许强推覆盖** |
| 测试数与预期不符 | 先查是不是自己新增/删除了测试；不是自己造成的就报告负责人 |
| 想 rebase 已推送的分支 | 停手，改用 `git merge`；确需清理历史先问负责人 |
| 契约字段不够用 | 提契约变更，不许私自给公共模型加字段 |
| 依赖装不上 / 需要新依赖 | 报告负责人，由负责人改 `pyproject.toml` 与 `uv.lock` |
| 真实服务（邮箱/模型/MySQL）不可用 | 退回 Mock 继续开发，把真实验收标记为"待验"，不许伪造通过 |

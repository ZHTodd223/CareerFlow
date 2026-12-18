# P5 / L5-A：确定性冲突决策与候选方案生成

**阶段**：L5-A（P5 第一部分）。**分支**：`feat/l5a-planning`。
**基线**：`main @ 69c7021`（PR #8 / L4-B、PR #9 / B3 均已合并）。

本轮只做**确定性决策**：给定一条待安排的面试/笔试、当前日程快照、允许协商的候选窗口、
缓冲与用户明确偏好，算出「是否冲突 / 保留谁 / 有哪些可行候选 / 是否转人工」。
不写日程、不发邮件、不调用模型、不实现 LangGraph 重规划图（那是 L5-B）。

---

## 1. 前置核对结果

| 来源 | 结论 |
|---|---|
| `career/schedule/models.py` | `ScheduleItem` / `TimeRange` / `ConflictResult` / `FreeSlot` / `ScheduleFlexibility` 均已存在，直接复用，未改一个字段 |
| `career/schedule/conflict.py` | `detect_conflicts`（重叠 + 缓冲不足）、`find_free_slots`（按缓冲扩张后求补集）、`suggest_candidate_slots` 均为纯函数，本轮只调用前两个 |
| `career/schedule/service.py` | `check_conflicts` 是**窗口视角**、`find_free` 依赖 Repository；规划需要「目标视角」且不碰存储，因此不用 Service，直接用纯函数 |
| `docs/B-B3.md` | 左闭右开、缓冲扩张、`FreeSlot` 返回完整空闲区间（不裁剪成固定长度）—— 裁剪由本层负责 |
| `AGENT_LEARNING_ROADMAP.md` P5 | 验收剧本：周三 14–16 必修课、16–17 笔试、14:30–15:30 面试邀请；「先排除不可行方案，再按用户偏好与时间排序」；「无解时请用户决定」 |
| `docs/team/TASK_LEAD.md` §5.6 / §4.1 | L5 归 `career/planning/`；时间计算用 B3 纯函数，决策规则用确定性代码，模型只解释 |
| `docs/team/MODULE_CONTRACTS.md` §7.5 | B3 只回答事实，不回答选择；`flexibility` 只记录，不据此决定移动谁 |

**契约变更：无。** 本轮只新增 `career/planning/` 私有层与 `tests/test_planning_decision.py`，
未修改 `career/schemas.py`、`career/jobs/**`、`career/matching/**`、`career/agent_tools/**`、
`career/schedule/**`、`career/workflows/**`、`app.py`、`pyproject.toml`。未新增任何依赖。

## 2. 实际文件结构

| 文件 | 职责 | 行数量级 |
|---|---|---|
| `career/planning/__init__.py` | 公共导出（输入输出模型 + 服务入口） | 小 |
| `career/planning/models.py` | 决策输入与输出模型：`TargetSchedule`、`PlanningRequest`、`PlanningPreference`、`PlanningDecision`、`RelatedConflict`、`PreservedSchedule`、`CandidateProposal`、`DecisionRule` / `DecisionOutcome` / `DecisionScope` | 中 |
| `career/planning/rules.py` | 确定性规则：保留原因、冲突筛选、候选计算与排序（**只写规则，不做时间算术**） | 中 |
| `career/planning/service.py` | `ConflictDecisionService.plan()` 与函数式入口 `decide()` | 中 |
| `career/planning/demo.py` | 五个可重复的合成场景演示 | 中 |
| `tests/test_planning_decision.py` | 47 项离线测试 | 中 |
| `docs/P5-L5A.md` | 本文档 | — |

**为什么是三个模块而不是更多**：模型、规则、编排三件事的变化原因不同，各一个文件已经够用；
没有为「只有一种实现」的东西建抽象（无策略类、无工厂、无规则引擎、无 Repository 接口）。

## 3. 决策规则

### 3.1 三条不可让步的语义

| 语义 | 实现位置 | 效果 |
|---|---|---|
| `FIXED` 永不由系统自动移动 | `rules.flexibility_reason` + `DecisionRule.FIXED_SCHEDULE_PRESERVED` | 只进 `preserved`，不产生任何「移动它」的输出 |
| `NEGOTIABLE` 只表示**允许协商** | `DecisionRule.NEGOTIABLE_NOT_AGREED` | 原时段照常占用；候选计算里绝不排除它（只有显式改期目标才排除） |
| `PREFERRED` 是偏好，仍然占用时间 | `DecisionRule.PREFERRED_STILL_OCCUPIED` | 不能被静默忽略；`ConflictResult` 照常报告 |

### 3.2 客观冲突 vs 用户偏好

- **客观冲突**只来自 B3 的 `ConflictResult`：重叠多少秒、缓冲差多少秒。规划层不改写这些数字。
- **用户偏好**只来自 `PlanningPreference`（方向 / 偏好窗口），**只影响排序**，不影响可行性。
- 没有提供偏好时，一律按开始时间升序；不生成岗位优先级、评分或权重。

### 3.3 只处理与本次目标相关的冲突

冲突检测的输入是「快照 + 待安排的那一条」，输出经 `rules.related_conflicts` 过滤，只保留
目标参与的那一条配对。快照里其他两条日程互相冲突时：

- 不进入 `conflicts`，不影响 `outcome`；
- 只在 `notes` 里追加一条 `UNRELATED_CONFLICT_IGNORED` 说明，提示用户另行处理。

### 3.4 候选必须同时满足三个约束

候选来自 `find_free_slots(busy, window, min_minutes=目标时长, buffer_minutes=缓冲)`：

1. **时长**：`min_minutes` 直接传目标分钟数，短于它的空档不会返回；
2. **全部现有日程**：`busy` 是快照中除「显式改期目标自身原区间」之外的全部日程；
3. **缓冲**：B3 会把每个忙区间向两侧各扩张 `buffer_minutes`，返回的空档已预留缓冲。

**B3 返回的是完整空闲区间，不是固定长度的安排。** 本层用 `rules.trim_slot` 裁出具体时段：
结束时间在 **UTC 真实时刻**上由 `slot.start` 加目标时长得到（与 B3 时间语义一致，跨夏令时
不按墙钟误算），再换回该空闲区间的输出时区；同时核对裁剪结果不超过原 `FreeSlot` 的结束
时刻、实际经过秒数等于 `duration_minutes × 60`。`slot.duration_seconds` 原样放进
`CandidateProposal.available_seconds`，让调用方看得见「这个空档其实有多长」；
`CandidateProposal` 的模型校验也会拒绝实际时长不等于目标、或 `duration_minutes × 60`
大于 `available_seconds` 的候选。

### 3.5 改期：只排除自身原区间

`reschedule_item_id` 存在时：

- **改期目标校验**（`PlanningRequest` 模型校验）：必须指向快照中真实存在的日程；必须是
  允许协商的 `NEGOTIABLE`（`FIXED` 不可移动，`PREFERRED` 只是偏好，均拒绝）；其 `kind`
  必须与 `TargetSchedule.kind` 一致，避免把课程/个人事务误当成面试改期。`TargetSchedule.kind`
  只支持面试或笔试。
- **冲突检测**把这条日程的区间替换为目标提出的新时间（`rules.detection_items`），
  所以不会与自己原区间互相冲突，也不会让任何无关日程从计算中消失；
- **候选计算**只把它从 `busy` 中排除（`rules.occupied_items`）；
- 输出固定追加 `RESCHEDULE_NEEDS_AGREEMENT`（`rules.reschedule_notice`）：原日程仍然有效，
  新时段需要用户与对方确认，确认前不会移动或取消任何已有安排。**无冲突的改期建议同样
  附带这条说明**，不会因为“无冲突”就把建议说成已经改期。

### 3.6 排序口径

`rules.sort_candidates` 的键是四元组，全部来自用户明确给出的信息：

```
1. 是否落在用户给出的偏好窗口内（在 → 前）
2. 用户明确的方向：EARLIER 按开始时间升序 / LATER 按开始时间降序
3. 开始时间升序（无方向偏好时的唯一时间口径）
4. 命中的候选窗口下标（只用于稳定排序，不参与语义）
```

排序结果按 `1..n` 连续编号写入 `CandidateProposal.rank`；模型层校验名次必须连续。

### 3.7 无解时转人工

一个可行时段都没有时：`outcome = MANUAL_REQUIRED`、`candidates = []`、`manual_reasons` 非空
（逐窗口说明为什么没有空档 + 一条 `MANUAL_REVIEW_REQUIRED`）。模型层校验「转人工不得同时给候选」，
从类型层面禁止编造空档。

## 4. 核心方法

| 入口 | 位置 | 说明 |
|---|---|---|
| `ConflictDecisionService(clock=None).plan(request) -> PlanningDecision` | `career/planning/service.py` | 唯一主入口；`clock` 只提供 `planned_at`，不参与判定 |
| `decide(request, clock=None)` | 同上 | 不持有服务对象时的函数式入口，行为完全一致 |
| `rules.detection_items(request)` | `career/planning/rules.py` | 组装冲突检测输入（新安排 / 改期两种口径），并返回「待安排那一条」的 id 与标题 |
| `rules.related_conflicts(...)` | 同上 | 过滤出目标参与的冲突，并把 `FIXED/NEGOTIABLE/PREFERRED` 翻译成保留原因 |
| `rules.preserved_schedules(...)` | 同上 | 输出「应保留的日程及原因」，不修改任何日程 |
| `rules.build_candidates(...)` | 同上 | 逐窗口调 `find_free_slots`、裁剪、去重、排序 |
| `rules.trim_slot(slot, duration_minutes)` | 同上 | 按 UTC 真实时刻把完整空闲区间裁剪为目标时长，并核对不越过原区间 |
| `rules.reschedule_notice(request)` | 同上 | 改期建议统一附带「原日程仍有效、新时段需用户与对方确认」说明 |
| `rules.sort_candidates(...)` | 同上 | 稳定排序 + 连续名次 |

## 5. 完整业务流程

```
调用方（L5-B 工作流 / 页面 / 测试）
  │  读取当前真实日程快照（只读，不经过本模块）
  ▼
PlanningRequest(target, snapshot, candidate_windows, buffer_minutes, preferences?, reschedule_item_id?)
  │
  ▼  ConflictDecisionService.plan()
  │
  ├─ 1. detection_items()       快照 + 目标（改期时替换目标区间）
  ├─ 2. detect_conflicts(...)   ← B3 纯函数，buffer 与候选计算完全一致
  ├─ 3. related_conflicts()     只留目标参与的那一条；无关冲突 → notes
  ├─ 4. preserved_schedules()   FIXED / NEGOTIABLE / PREFERRED 各自的保留原因
  │
  ├─ 无冲突 → NO_CONFLICT：给出 1 条建议（新安排：可直接按对方时段安排；改期：同样附带需用户与对方确认的说明）
  │
  └─ 有冲突
       ├─ build_candidates()  find_free_slots → 按目标时长裁剪 → 去重 → 排序
       ├─ 有候选 → CANDIDATES_FOUND（+ 排序口径说明 + 改期需协商说明）
       └─ 无候选 → MANUAL_REQUIRED（逐窗口说明 + 人工处理提示，不编造空档）
  ▼
PlanningDecision（纯数据；不写日程、不发邮件、不代表招聘方已接受改期）
```

## 6. 演示命令

在项目根目录：

```powershell
# 五个场景依次跑完
.venv\Scripts\python.exe -m career.planning.demo

# 单独跑某个场景
.venv\Scripts\python.exe -m career.planning.demo conflict    # 验收剧本：周三冲突 → 周四候选
.venv\Scripts\python.exe -m career.planning.demo free        # 无冲突 → 直接建议
.venv\Scripts\python.exe -m career.planning.demo manual      # 无可行空档 → 转人工
.venv\Scripts\python.exe -m career.planning.demo buffer      # 缓冲不足 → 判冲突
.venv\Scripts\python.exe -m career.planning.demo reschedule  # 改期：只排除自身原区间
```

验收剧本（`conflict`）的实际输出：

```
  目标      : B 公司技术面试（60 分钟）
  对方时段  : 12-16 14:30 – 12-16 15:30
  缓冲要求  : 15 分钟
  结论      : 有冲突，已给出可行候选
  冲突      :
    - 与「数据库系统（必修课）」重叠 3600 秒
  保留日程  :
    - 数据库系统（必修课） 12-16 14:00 – 12-16 16:00（fixed）
        · 「数据库系统（必修课）」标注为不可移动，系统不会自动改动它。
        · 与「B 公司技术面试」实际重叠 3600 秒。
  候选方案  :
    1. 12-17 09:00 – 12-17 10:00
    2. 12-17 14:00 – 12-17 15:00
```

注意系统**没有**把面试挪到 16:00（那是笔试），也没有动 14:00–16:00 的必修课。

## 7. 关键测试

命令：`.venv\Scripts\python.exe -m unittest tests.test_planning_decision -v`
结果：`Ran 47 tests` → `OK`。不重复 B3 已验证的底层算术（重叠、缓冲、空闲、时区、夏令时），
只测本层规则。四类必测项：

| 要求 | 测试 |
|---|---|
| 固定课程与笔试不被移动，候选无冲突 | `AcceptanceScenarioTests`：冲突只指向课程（笔试在 16:00，间隔 30 分钟不冲突）；`preserved` 只有课程且区间不变；两个候选都满足「与全部日程间隔 ≥ 15 分钟」 |
| 无冲突时返回可直接安排的建议 | `NoConflictTests.test_direct_suggestion_when_target_is_free`：`NO_CONFLICT` + 恰好 1 条建议 + `NO_CONFLICT_FOUND` 原因 |
| 没有可行空档时转人工 | `ManualRequiredTests`：`MANUAL_REQUIRED`、`candidates == []`、`manual_reasons` 非空、保留日程仍在 |
| 缓冲不足的候选不能通过 | `BufferRuleTests.test_short_buffer_candidate_is_rejected`：同一窗口 `buffer=0` 可行、`buffer=15` 转人工；`test_candidate_respects_buffer_on_both_sides` 双向缓冲 |

另有：`NEGOTIABLE` 不被移动、`PREFERRED` 仍占用时间、无关冲突不阻断、偏好只影响排序、
改期只排除自身原区间、快照不被修改、同输入同输出、非法输入明确报错、
以及「逐窗口说明不可行原因」（有候选时保留为说明，无候选时作为转人工理由）。

小范围修复补充的关键回归（8 项）：

- `RescheduleTargetValidationTests`：`FIXED` 不能作为改期目标；`PREFERRED` 非 `NEGOTIABLE`
  不能作为改期目标；改期日程 `kind` 与目标不一致被拒绝；目标类型只支持面试/笔试。
- `RescheduleScopeTests.test_no_conflict_reschedule_still_states_original_valid_and_needs_confirmation`：
  无冲突改期建议仍带 `RESCHEDULE_NEEDS_AGREEMENT`，且明确写出「原日程仍然有效」「用户与对方确认」。
- `CandidateDurationTests`：跨春季夏令时跳变时，候选在 UTC 真实时刻上精确 60 分钟、不越过
  B3 原空闲区间且 `available_seconds` 一致；模型拒绝墙钟时长与真实时长不符的候选；模型拒绝
  超过所在空闲区间可用时长的候选。

**全量回归**（修复后执行一次）：`Ran 650 tests` → `OK (skipped=6)`。
合并前 `main` 为 603 项，新增 47 项，无 failure / error，未删除或跳过任何既有测试。

## 8. 已知限制

1. **不写日程、不发邮件、不调用模型。** 输出是建议；改期必须由用户与对方确认后才可能落到 L5-B。
2. **快照由调用方读取。** 本模块不访问 Repository，因此不保证「读快照」与「写回」之间的并发一致性；版本校验属于 L5-B。
3. **只处理单条目标。** 一次决策一个面试/笔试；批量或连带影响范围不在本轮。
4. **候选只取空档起点。** 一个空闲区间只给出一条建议（从空档起点开始），不枚举区间内的所有滑动位置；区间长度通过 `available_seconds` 如实展示。
5. **偏好只有两个维度**：方向（更早/更晚）与偏好窗口。没有岗位优先级、变动成本、通勤时间建模——这些当前没有可辩护的数据支撑。
6. **不做重规划、不做循环检测、不做重排次数上限。** 那是 L5-B 的图与状态机职责。
7. 冲突检测为 `O(n²)`（沿用 B3），面向单用户个人日程规模。

## 9. 六项可维护性说明

1. **为什么采用当前架构**：按变化原因分层——`models.py` 只承载结构与不变式；`rules.py` 集中全部「谁保留、为什么、怎么排」的规则；`service.py` 只做顺序编排；`demo.py` 只做展示。时间算术**一行都没有重写**，全部委托 `career.schedule.conflict`。
2. **为什么需要/不需要设计模式**：沿用项目既有的 Pydantic 值对象 + 纯函数 + 服务门面。没有引入策略模式（只有一套规则）、没有规则引擎（规则是十几行 if 与一个排序键）、没有为单一实现建 Repository 抽象。`DecisionRule` 枚举让每条判断可被测试与检索，是唯一新增的「机制」。
3. **核心入口**：`ConflictDecisionService.plan`（`career/planning/service.py`）、`decide`（同文件）、`detection_items` / `related_conflicts` / `preserved_schedules` / `build_candidates` / `sort_candidates`（`career/planning/rules.py`）、`PlanningDecision`（`career/planning/models.py`）。
4. **扩展方式**：新增决策规则 → 加一个 `DecisionRule` 取值并在 `rules.py` 的对应函数里加分支，`service.py` 一般不用改；新增偏好维度 → 加 `PlanningPreference` 字段并在 `sort_candidates` 的键里体现，**不得**改成权重打分；接入 L5-B → 直接调 `plan()`，把 `PlanningDecision` 当作图节点的输出即可，不需要改本模块。
5. **当前限制**：见第 8 节，核心是不落库、单目标、候选只取空档起点、偏好维度有限、无重规划状态机。
6. **主动省略的复杂设计**：没有模型调用、没有邮件、没有数据库、没有缓存、没有配置系统、没有优先级权重、没有评分、没有枚举滑动候选、没有提前实现 LangGraph 重规划图。

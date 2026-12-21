# P6-B：反馈、复盘、搜索建议预填与轻量提醒

> 分支：`feat/p6b-feedback-review`，从负责人合并 PR #29 后的 `origin/main @ 775d813` 创建。
> 本阶段不进入 P6-C，不合并 PR。文档不记录任何真实密钥、邮箱地址或个人绝对路径；
> 所有测试与示例数据均为合成数据。

## 1. 本阶段做了什么

| 编号 | 能力 | 交付物 |
|---|---|---|
| P6-B1 | 记录真实反馈，并把"状态变化"与"反馈"合成只读时间线 | `career/feedback/`、`career/db/feedback_schema.sql`、投递记录页新增三块只读/补录区域 |
| P6-B2 | 对选中的投递记录做一次带证据的 AI 复盘，事实与假设分区 | `career/review/`、`prompts/job_review.txt`、`career/review_page.py` |
| P6-B3 | 把复盘给出的搜索建议**预填**进岗位搜索表单（用户手动确认后才查询） | `career/review/search_prefill.py`、`career/job_search_page.py` |
| P6-B4 | 只读的待办提醒汇总（面试/笔试、待审批、待确认规划、等回复、需人工介入） | `career/reminders/`、`career/reminders_page.py`、投递记录页顶部 |

四条能力的共同约束：**不新增存储引擎、不新增工作流、不新增后台任务、不自动执行任何业务动作**。
反馈写库是唯一的新增写入路径，且它不改变投递状态机。

## 2. 实际文件结构与职责

```
career/feedback/
  models.py       ApplicationFeedback、FeedbackSource、长度上限与异常
  repository.py   FeedbackRepository（抽象）、Memory / MySQL 实现、build_feedback_id()
  service.py      ApplicationFeedbackService：record / list_by_application /
                  status_events / timeline / list_applications / get_application
career/review/
  models.py       ReviewStatus、ReviewEvidenceRef、ReviewFinding、ReviewHypothesis、
                  ResumeAdvice、SearchSuggestion、ReviewAnalysis、ReviewStatistics、
                  JobSearchReview 与三类异常
  prompts.py      读取 prompts/job_review.txt，拼装 [System, Human] 消息
  rules.py        统计计算、证据索引、证据核对、结果清洗（ReviewInput 等）
  service.py      JobSearchReviewService.review(...)：唯一的模型调用点
  search_prefill.py  建议 → 表单参数的转换与校验（SearchPrefill）
career/reminders/
  models.py       ReminderKind / ReminderSeverity / ReminderItem / ReminderGroup /
                  ReminderSummary
  service.py      ReminderService.summarize(...)：只读汇总五类提醒
career/review_page.py      求职复盘页（导航新增“求职复盘”）
career/reminders_page.py   提醒汇总渲染组件（被投递记录页调用）
career/db/feedback_schema.sql  新表 application_feedback
prompts/job_review.txt         复盘提示词（10 条硬约束）
```

修改的既有文件（均为最小接线，未改动原有逻辑分支）：

- `career/db/repositories.py`：新增抽象方法 `ApplicationRepository.list_status_events`。
- `career/db/memory_repository.py` / `career/db/mysql_repository.py`：实现该方法（只读）。
- `career/business_services.py`：`BusinessServices` 增加 `feedbacks`，仓储装配从 3 个变 4 个。
- `career/application_page.py`：状态历史、已记录反馈、补录表单、时间线与提醒汇总。
- `career/job_search_page.py`：`_apply_review_prefill_once()` 与预填提示。
- `career/demo_seed.py`：演示库建表清单加入 `feedback_schema.sql`。
- `app.py`：导航注册“求职复盘”一页。

## 3. 完整业务流程

### 3.1 反馈（P6-B1）

1. 在“投递记录”页展开某条投递卡片，填写反馈来源（招聘方反馈 / 自我复盘 / 不确定）、
   可选关联状态、反馈正文，点击“保存反馈（不改变投递状态）”。
2. `ApplicationFeedbackService.record` 校验正文非空且不超过 2000 字，写入反馈仓储。
   **不检查投递当前状态**：终态（rejected / offered / cancelled）同样可以补录真实反馈，
   也不需要、不允许重新推进状态。
3. 页面重绘三块内容：投递状态历史（来自状态事件）、已记录的反馈、二者合并的时间线。
4. 状态机、状态事件、`updated_at` 全部不变（测试有前后逐字段比对）。

### 3.2 复盘（P6-B2）

1. 在“求职复盘”页多选投递记录，勾选授权“把所选投递记录、反馈与当前已确认简历的相关字段
   发送给外部模型”，点击“开始 AI 复盘”。
2. `JobSearchReviewService.review` 的执行顺序是固定的：

   1. 加载可信输入（投递、状态历史、反馈、岗位快照、可选简历）；
   2. **程序**计算客观统计 `ReviewStatistics`（与模型无关，失败时也返回）；
   3. 证据不足 → 直接返回 `insufficient_data`，**不调用模型**（判定口径见 3.2.1）；
   4. 未授权 → 抛 `ReviewConsentRequired`，**在创建模型客户端之前**；
   5. 输入超长（> 60000 字符）→ 抛 `ReviewInputError`，不调用模型；
   6. 单次 `with_structured_output(ReviewAnalysis)` 调用；
   7. 模型异常 / 结构非法 → 返回 `failed`（不抛异常，页面可继续使用）；
   8. `validate_analysis` 逐条核对证据：引用对不上的 finding 被剔除并记入 `issues`；
      参数为空的搜索建议被剔除；假设不携带 evidence 字段；
      **只要发生剔除，模型原始 `summary` 就弃用，改由程序重建**（见 3.2.2）；
   9. 有剔除或存在未证实内容 → `needs_review`，否则 `ok`；
      没有任何结论类内容 → `failed`。

3. 页面分区展示：客观统计 → 简历版本说明 → 有依据的发现 → **尚未证实的可能原因（假设）**
   → 简历建议 → 需补充的信息 → 搜索建议。
4. 复盘不写任何表：投递、反馈、简历、偏好都不变（测试有前后比对）。

#### 3.2.1 证据引用标识：每条投递的记录互不覆盖

引用标识必须**全局唯一**。复盘多条投递时，如果继续用"状态历史下标""岗位字段名"
"note"这类裸键，后一条投递的记录会覆盖前一条，导致模型引用了 A 的文本却通过 B 的核对。
现在的取值规则是：

| 来源 | reference 形式 | 示例 |
|---|---|---|
| `feedback` | 该条反馈的 `feedback_id`（本来就全局唯一） | `635731f1-…` |
| `status_history` | `<application_id>#status-<该投递内下标>` | `352a2f43-…​#status-0` |
| `job` | `<application_id>#job.<字段名>` | `352a2f43-…​#job.title` |
| `application` | `<application_id>#note` | `352a2f43-…​#note` |
| `resume` | 标准字段路径（简历只有一份，天然唯一） | `profile.skills` |

投递 ID 是 UUID，不含 `#`，因此分隔符不会与局部键冲突。模型不需要自己拼接：
提示词里直接给出每条记录对应的 `reference` / `note_reference` / `job.references`，
模型照抄即可，**程序核对的就是它实际看到的那条记录**。页面展示时拆成"哪条投递 /
哪个字段"，完整标识放在括号里便于核对。

#### 3.2.2 摘要不能绕过依据校验

`summary` 是自由文本，没有可核对的依据。如果发现被剔除后仍保留模型原始 summary，
被剔除的虚构结论就能借摘要继续呈现给用户。因此：

- 只要 `issues` 非空（发生了任何剔除），就**弃用**模型原始 summary，由程序按
  "通过核对后还剩多少条"重建，并把"模型总结可能引用被剔除的内容，已由程序重建"
  计入 `issues`（与 L2 匹配解释同一处理思想）；
- `has_usable_content` 只看 `findings` / `hypotheses` / `resume_advice` /
  `search_suggestions` 这些**结论类字段**，不看 `summary`，也不靠 `missing_information`
  单独撑起成功；
- 结论类字段全空 → `failed`，而不是把空分析当成功；
- **不增加第二次模型审查调用**：重建完全由程序完成。

需要明确：结构化输出与逐字引用核对只能保证"格式合法""这段文字确实在输入里出现过"，
**不能保证模型推理正确**，也不能消除曲解、遗漏或把"了解"说成"精通"。页面仍要求人工核对。

#### 3.2.3 数据不足的判定口径

系统自动写入的状态原因**不是**招聘方反馈，也不是用户自己的复盘：

- `页面手动推进（本地模拟）`（投递页状态推进按钮）；
- `本地模拟投递审批通过（task_id=…）`（正式模拟投递审批）。

`is_system_status_reason` 精确匹配这两个已知前缀（不做模糊包含判断，避免误伤用户
自己写的真实原因）。这类事件：

- **仍然**进入确定性统计（`status_change_count`、`status_counts`）与页面状态历史展示；
- **不进入**证据索引（模型无法引用它当依据），发送时标 `usable_as_evidence=false`；
- **不计入** `_count_evidence`。

因此"只有流程日志、没有真实反馈"时返回 `insufficient_data` 且不调用模型。补一条真实反馈
后即可正常复盘——判断的是"有没有真实素材"，不是"有没有记录"。

### 3.3 搜索建议预填（P6-B3）

1. 复盘结果的每条建议可**部分采纳**：关键词、城市、招聘类型三个开关各自独立，
   采纳后仍可编辑具体值。
2. 点击“采纳并填入岗位搜索表单”只做一件事：把参数写入
   `st.session_state[JOB_SEARCH_PREFILL_KEY]`，然后提示用户切到岗位搜索页。
3. 岗位搜索页在渲染表单时调用 `_apply_review_prefill_once()`：
   `pop` 该键 → 校验 → 写入三个 widget 的 `session_state` 值 → 渲染一次提示。
   **只消费一次**，因此后续 rerun 与用户编辑都不会被旧参数覆盖。
4. **不发起查询**：`JobService.search` 不会被调用，用户必须自己点“搜索”。
   不消耗 OfferDao 额度，不修改已确认简历，也不写入长期偏好。
5. 一个都不采纳时 `build_prefill` 直接报错，避免"悄悄带入全部参数"。

### 3.4 提醒（P6-B4）

1. 投递记录页顶部渲染一个折叠区，展示五组提醒：

   | 组 | 来源 | 判定 |
   |---|---|---|
   | 未来 24 小时内的面试与笔试 | `ScheduleService.list_between` | kind ∈ {interview, exam} 且 start ∈ [now, now+24h) |
   | 等待人工审批的模拟投递 | `ApplicationApprovalService.list_task_views` | stage = awaiting_approval 且无决定、无回执 |
   | 等待你确认的日程规划 | `PlanningStore.list_task_records` + `inspect` | waiting_type ∈ {registration_confirmation, candidate_selection, communication_confirmation} |
   | 等待招聘方回复 | 同上 | waiting_type = recruiter_reply |
   | 需要人工介入 | 同上 | outcome ∈ {manual_review, invalid} |

2. 每次渲染即时计算，不缓存、不轮询、不写库、不发通知、不调用模型。
3. 每个数据源独立 try/except：失败时该组 `available=False` 并显示"数据源不可用 + 原因"，
   **绝不显示成"没有待办"**。
4. 已决定、已登记、已取消的事项不会出现在提醒里（它们不在等待/终态集合中）。
5. **规划类优先使用当前 `run.target`**：重规划后目标标题与时段可能已更新，用原始任务目标
   会显示过期信息；只有 `run.target` 缺失时才回退到 `task.target`。
6. **扫描范围要如实说明**：审批与规划各最多扫描 50 条（`APPROVAL_SCAN_LIMIT` /
   `PLANNING_SCAN_LIMIT`）。命中上限时该组 `message` 明确写"本次只扫描了最近 N 条，
   更早的任务未纳入汇总，列表可能不完整"，**不把有限扫描结果描述成全部待办**。
7. **部分失败同时展示**：单个规划任务 `inspect` 失败时，已成功读取的条目照常列出，
   同时该组 `available=False` 并显示"另有 N 条任务读取进度失败，未计入本组；这不代表
   它们没有待办"。页面用 warning 呈现部分不可用，不会因为"有内容"就把失败掩盖掉。

## 4. 核心接口

```python
# 反馈
ApplicationFeedbackService.record(application_id, *, content, source=FeedbackSource.UNKNOWN,
                                  related_status=None, occurred_at=None, user_id="local")
    -> ApplicationFeedback            # 正文为空/超长 → FeedbackValidationError
ApplicationFeedbackService.list_by_application(application_id, *, user_id="local")
    -> list[ApplicationFeedback]
ApplicationFeedbackService.timeline(application_id, *, user_id="local")
    -> list[TimelineEntry]            # 状态变化与反馈合并，只读

# 复盘
JobSearchReviewService.review(application_ids, *, resume=None, consented=False, user_id="local")
    -> JobSearchReview                # status ∈ {ok, needs_review, insufficient_data, failed}
                                      # 未授权 → ReviewConsentRequired；输入非法 → ReviewInputError

# 预填
build_prefill(suggestion, *, adopt_keyword, adopt_cities, adopt_recruit_types,
              keyword_override=None, cities_override=None, recruit_types_override=None)
    -> SearchPrefill                  # as_query() 用真实 JobQuery 校验
prefill_payload(prefill) -> dict      # 写入 st.session_state[JOB_SEARCH_PREFILL_KEY]

# 提醒
ReminderService.summarize(*, window_hours=24) -> ReminderSummary
```

## 5. 数据存取与授权边界

- **新增表**：`application_feedback`（`career/db/feedback_schema.sql`）。
  主键 `feedback_id`，外键指向 `applications(application_id)`，`CHECK` 约束 source 与
  `related_status` 的取值；`seq` 自增列只用于同秒写入时的稳定排序，
  与内存实现的插入顺序对齐。
- **Memory 与 MySQL 行为一致**：两者都按 `occurred_at` 升序、同刻保持写入顺序返回；
  都属于"投递记录不存在时返回空列表"。
- **授权边界**：复盘是唯一会把数据发给外部模型的路径，且必须显式 `consented is True`；
  授权检查发生在 `get_chat_model()` 之前，未授权时连模型客户端都不会创建。
  授权只对单次调用有效，不写 session、不写库。
- **不越界**：本阶段没有新增任何自动化动作 —— 不发邮件、不投递、不写日程、
  不确认审批、不执行提醒里列出的动作。

## 6. 测试

新增 `tests/test_p6b_feedback_review.py`（首轮 14 项 + 整改轮 6 项 = 20 项，全部合成数据 + Fake Model）：

| 测试 | 验证点 |
|---|---|
| `test_feedback_is_recorded_and_never_touches_status_or_history` | 终态补录 3 条不同来源反馈；状态、`updated_at`、状态事件、转移表均不变；空反馈被拒 |
| `test_review_without_consent_makes_zero_model_calls` | `False/None/1/"yes"` 四种取值都被拒；模型调用 0 次；模型工厂未被调用 |
| `test_review_separates_facts_hypotheses_and_drops_unsupported_findings` | 无依据 finding 被剔除并记入 issues；假设无 evidence 字段；统计由程序计算 |
| `test_insufficient_data_skips_model_and_explains_why` | 证据不足时 0 次调用并给出说明 |
| `test_model_failure_keeps_application_and_feedback_untouched` | 模型异常 → `failed`，投递/事件/反馈前后完全一致 |
| `test_partial_adoption_builds_valid_query_without_searching` | 部分采纳生成合法 `JobQuery`；全不采纳报错 |
| `test_job_search_page_prefills_once_and_never_auto_searches` | 预填生效且 `search` 调用 0 次；提示只出现一次；用户手动搜索用的是改后的值 |
| `test_application_page_records_feedback_without_advancing_status` | 真实页面补录反馈成功且状态不变；空内容被页面拒绝 |
| `test_review_page_requires_consent_and_renders_separated_sections` | 未勾选授权按钮禁用；结果分区渲染；复盘不改投递 |
| `test_review_without_confirmed_resume_does_not_fake_a_version` | 没有已确认简历时不编造版本时间戳，复盘本身照常进行 |
| `test_reminders_read_live_state_without_writing` | 只出 24h 内的面试/笔试；未接入的数据源标为不可用；日程仓储前后一致 |
| `test_reminders_read_pending_approvals_and_planning_tasks` | 待确认/等回复/需人工介入三类规划提醒；已登记任务不再提醒 |
| `test_reminders_list_only_undecided_approval_tasks` | 已批准/已拒绝的审批任务不再算待审批；提醒不触发任何决定 |
| `test_reminder_failure_is_reported_not_hidden` | 数据源异常显示为不可用 + 原因 |

MySQL 侧新增 1 项持久化验证（`tests/test_db_mysql.py`，
`test_feedback_persistence_is_independent_of_status_machine`，`RUN_MYSQL_TESTS=1` 门控）：
反馈落库、来源可区分、不写状态事件、外键拒绝不存在的投递。

全量回归：`uv run python -m unittest discover -s tests` →
`Ran 905 tests / OK (skipped=26)`（整改轮基线 899 → +6；跳过项为可选真实模型测试
与需真实库的 MySQL 专项测试）。

### 6.1 整改轮补充的关键回归（+6 项，共 20 项）

| 测试 | 验证点 |
|---|---|
| `test_two_applications_have_distinct_evidence_records` | 同时复盘两条不同岗位/备注/状态的投递：状态历史、岗位字段、备注的引用键全部唯一；各自能独立核对通过；跨记录引用被拒绝；旧的裸键（`note`、`title`）不再被接受 |
| `test_evidence_index_matches_what_the_model_actually_sees` | 索引内容与实际外发内容一致；超长反馈被截断后，原记录尾部（模型没看到）不能通过核对，原记录本身不被截断 |
| `test_summary_is_rebuilt_when_findings_are_dropped` | 发生剔除后不采用模型原始 summary，改由程序重建；只剩 `missing_information` 不算有有效内容 |
| `test_review_fails_when_only_summary_survives` | 模型只给摘要 + 一条被剔除的发现 → `failed`，不把空分析当成功 |
| `test_only_system_reasons_returns_insufficient_data_without_model` | 只有"页面手动推进""审批通过"这类流程日志 → `insufficient_data` 且 0 次模型调用；状态历史仍计入统计；补真实反馈后可复盘 |
| `test_planning_reminders_prefer_current_target_and_flag_scan_limits` | 规划提醒优先用 `run.target`、缺失才回退；命中扫描上限提示"可能不完整"；部分失败时同时展示已读条目与不可用警告 |

### 6.2 真实 MySQL 验收（2026-12-21，Asia/Shanghai）

使用**隔离测试实例**（独立 data 目录、端口 3399、`--initialize-insecure` 新建），不触碰任何既有业务库：

1. **专用测试库**：新建 `careerflow_p6b_test`，只运行本次新增的
   `tests.test_db_mysql.MySQLRepositoryTests.test_feedback_persistence_is_independent_of_status_machine`，
   结果 `Ran 1 test / OK`。验证了建表（`application_feedback` 出现在 `SHOW TABLES` 中）、
   反馈写入与读取、来源可区分（`recruiter` / `self_review`）、顺序稳定、
   投递状态与状态事件数量在写入反馈前后完全不变、外键拒绝不存在的投递。
   未重复运行历史全部 MySQL 专项测试。
2. **既有库接入不丢数据**：另建一次性库 `careerflow_p6b_migration_test`，先只执行原有
   `schema.sql` 并写入既有业务记录（1 条投递 + 1 条状态事件），再执行
   `feedback_schema.sql`（**连续执行两次**验证幂等）。结果：
   - 表集合只新增 `application_feedback`，其余四张表不变；
   - `applications` 1 条、`application_status_events` 1 条，前后一致；
   - 升级后补录反馈成功，投递状态仍为 `submitted`，事件数不变；
   - 验证完成后只删除本次创建的临时库。
3. 验收结束已关闭隔离实例（端口 3399 不再监听）。真实业务数据库未被清理或修改。

## 7. 已知限制

- 复盘只基于本地记录；**本地模拟投递不代表真实招聘结果**，页面与结果里都有这句声明。
- 复盘质量取决于反馈与状态历史的丰富程度；数据少时会明确返回"数据不足"而不是编造。
- **逐字核对不等于推理正确**：结构化输出与引用核对只能证明"这段文字在给定记录里出现过"，
  不能证明结论正确，也不能消除曲解、遗漏或把"了解"说成"精通"；界面保留人工核对。
- 提醒窗口固定为 24 小时（服务支持 1–168，页面用默认值），不做长期待办管理、不做提醒去重与已读状态。
- 提醒不覆盖"邮件里尚未处理的新邮件"：本阶段没有把邮件模块接进提醒，避免与 B 组件的识别授权耦合。
- 提醒的审批/规划扫描各有 50 条上限；命中上限时只提示"可能不完整"，不做分页或全量扫描。
- 搜索建议只映射岗位搜索页已有的三个字段（关键词、城市、招聘类型），
  不写长期偏好、不记忆"排除项"（一次拒绝不等于永久排除）。
- 系统流程日志的识别依赖两个已知前缀（页面手动推进、审批通过）。若将来新增其它
  自动写入原因，需要同步补充到 `SYSTEM_STATUS_REASON_PREFIXES`。
- MySQL 专项测试需要真实库，默认回归中跳过；本轮已在隔离实例上单独验收（见 6.2），
  但未在本机常驻 MySQL 服务上长期验证。

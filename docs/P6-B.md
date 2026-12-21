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
   3. 证据不足（少于 1 条可核对依据）→ 直接返回 `insufficient_data`，**不调用模型**；
   4. 未授权 → 抛 `ReviewConsentRequired`，**在创建模型客户端之前**；
   5. 输入超长（> 60000 字符）→ 抛 `ReviewInputError`，不调用模型；
   6. 单次 `with_structured_output(ReviewAnalysis)` 调用；
   7. 模型异常 / 结构非法 → 返回 `failed`（不抛异常，页面可继续使用）；
   8. `validate_analysis` 逐条核对证据：引用对不上的 finding 被剔除并记入 `issues`；
      参数为空的搜索建议被剔除；假设不携带 evidence 字段；
   9. 有剔除或存在未证实内容 → `needs_review`，否则 `ok`。

3. 页面分区展示：客观统计 → 简历版本说明 → 有依据的发现 → **尚未证实的可能原因（假设）**
   → 简历建议 → 需补充的信息 → 搜索建议。
4. 复盘不写任何表：投递、反馈、简历、偏好都不变（测试有前后比对）。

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
   **绝不显示成"没有待办"**；单个规划任务读不到进度时，该组标记为部分不可用并说明条数。
4. 已决定、已登记、已取消的事项不会出现在提醒里（它们不在等待/终态集合中）。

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

新增 `tests/test_p6b_feedback_review.py`（14 项，全部合成数据 + Fake Model）：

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

全量回归：`uv run python -m unittest discover -s tests`。

## 7. 已知限制

- 复盘只基于本地记录；**本地模拟投递不代表真实招聘结果**，页面与结果里都有这句声明。
- 复盘质量取决于反馈与状态历史的丰富程度；数据少时会明确返回"数据不足"而不是编造。
- 提醒窗口固定为 24 小时（服务支持 1–168，页面用默认值），不做长期待办管理、不做提醒去重与已读状态。
- 提醒不覆盖"邮件里尚未处理的新邮件"：本阶段没有把邮件模块接进提醒，避免与 B 组件的识别授权耦合。
- 搜索建议只映射岗位搜索页已有的三个字段（关键词、城市、招聘类型），
  不写长期偏好、不记忆"排除项"（一次拒绝不等于永久排除）。
- MySQL 专项测试需要真实库，本机 MySQL 服务未启动，该项在默认回归中跳过。

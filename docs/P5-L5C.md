# P5 / L5-C：日程与动态规划持久化、事务幂等及重启恢复

> 阶段：L5-C（最后一个主要功能阶段）。基线：`main @ c221e0a`（PR #26 / L4-C 已由负责人合并）。
> 分支：`feat/l5c-planning-persistence`。本轮停止在 L5-C，不进入 L6。

## 1. 开发前源码核对与复用

| 实际源码/接口 | 本轮用法 |
|---|---|
| `career/schedule/models.py`、`repository.py`、`service.py` | 保留 `ScheduleItem`、`TimeRange`、`ScheduleRepository` 契约与 B3 校验/冲突/空闲算法；新增 MySQL 实现只负责持久化。 |
| `career/schedule_page.py` | 共享仓储入口 `get_schedule_repository()` 改为按 I2 配置装配 Memory/MySQL；不再以 `MemoryScheduleRepository` 具体类型判断；日程页/Agent/规划共用同一入口。 |
| `career/planning_page.py` | 保留 L5-B3 全部人工核对/回复关联/模拟沟通/登记交互；任务表/回复关联从会话内存接到 `PlanningStore`；增加已有任务选择器与待处理回复受控恢复。 |
| `career/workflows/planning_stores.py`、`planning_state.py`、`planning_nodes.py`、`schedule_planning.py` | 复用 L5-A 决策、L5-B2 图与节点；仅增加可选 `registrations` 业务登记记录和 `checkpoint_error`，不重写状态机/算法。 |
| `career/workflows/checkpoint.py` | 复用 `sqlite_checkpointer` 与 `planning:{task_id}` thread_id；MySQL 模式每次操作打开并关闭连接。 |
| `career/mail_page.py` | 保留直接填入日程草稿和进入规划两个入口；草稿携带结构化来源事件，两个入口在 UI 与业务写入层互斥。 |
| `career/business_services.py`、`career/db/session.py` | 复用 `CAREERFLOW_STORAGE_BACKEND`、`MySQLConfig`、`MySQLDatabase` 及配置读取口径；未新增依赖。 |
| L5-A、L5-B1/B2/B3、I1、I2、L4-C 文档 | 沿用既有业务规则、恢复参数与检查点/业务分离原则；L4-C 的“业务回执优先于旧检查点”模式用于最终登记记录。 |

## 2. 实际架构

```text
Streamlit 日程页 / 规划页 / Agent 日程工具
            │
            ▼
   get_schedule_repository()  ← 会话内同一 ScheduleRepository 接口实例
            │ build_schedule_repository()
     memory: MemoryScheduleRepository
     mysql : MySQLScheduleRepository(MySQLDatabase)
            │
            ▼
   ScheduleService（B3 原样）
            │
   schedules 表（UTC 时刻 + 原始时区元数据）

Streamlit 规划页 / mail_page
            │
            ▼
   get_planning_store() → MemoryPlanningStore / MySQLPlanningStore
            │
            ├─ planning_tasks（任务 JSON + 来源邮件关联）
            ├─ planning_reply_consumptions（唯一事件消费记录）
            ├─ planning_registrations（最终登记事实）
            └─ schedule_mail_sources（直接邮件日程结构化来源）
            │
            ▼
   SchedulePlanningWorkflow（L5-B 原图，可选 registrations=store）
            │
   mysql 模式：PlanningWorkflowService 每次操作 with sqlite_checkpointer(...)
              thread_id = planning:{task_id}（与投递审批隔离）
```

- `memory` 模式仍是离线单会话：任务/回复/登记/日程仅在当前内存仓储，重启丢失（与既有 I1/L5-B3 一致）。
- `mysql` 模式使用真实持久化仓储；连接/查询失败抛 `RepositoryError`/`RepositoryUnavailableError`，页面 `st.error`，**不静默回退内存**。
- 没有 Redis、Celery、消息队列、ORM、分布式锁框架或通用工作流引擎；没有新增依赖。

## 3. MySQL 日程仓储

新增 `career/schedule/mysql_repository.py`（`MySQLScheduleRepository`）和 `career/schedule/repository.py` 的 `build_schedule_repository()`。

- 实现现有 `ScheduleRepository` 的 `create / update / delete / get / list_all`，返回 `ScheduleItem`，保留重复 ID 抛 `ScheduleConflictError`、更新不存在抛 `KeyError` 等契约。
- `schedules` 表以 `DATETIME(6)` 保存 UTC 时刻，并保存 `start_tz`/`end_tz` 的原始时区表示（IANA key 或固定偏移）；读取时恢复原表示，因此 `ScheduleItem` 往返与 B3 的“同一时区规则”校验保持兼容。
- 所有写操作在同一事务中先锁 `schedule_write_locks` 单例行（`create/update/delete/create_mail_schedule/register_planned_schedule` 都遵守）；读操作不加写锁。`career/db/schedule_lock.py` 的 `acquire_schedule_write_lock(cursor)` 是唯一锁实现，MySQL 规划仓储的邮件来源绑定写入口（`add_task`、`set_task_link`、`record_direct_schedule`、`remove_direct_schedule_source`）也在各自事务中先调用它，再执行互斥检查和业务写入，保持同一加锁顺序。
- 空闲计算/冲突检测仍调用 B3 原有纯函数与 `ScheduleService`，没有修改算法。
- `get_schedule_repository()` 仅判断 `isinstance(repository, ScheduleRepository)` 并复用同一实例；`app.py` 的 Agent 注入、日程页、规划运行时均通过该入口。

## 4. 规划任务、来源邮件与回复消费

新增 `career/db/planning_repository.py`（`MemoryPlanningStore` / `MySQLPlanningStore` / `build_planning_store()`）和 `career/db/planning_schema.sql`。

| 表 | 必要业务事实 |
|---|---|
| `planning_tasks` | `task_id`、完整 `PlanningTask` JSON（原始目标、候选窗口、缓冲、配置/preferences）、来源邮箱账户/文件夹/事件 ID、来源 message ID、event_index/event_type、时间戳；事件来源唯一键。 |
| `planning_reply_consumptions` | `operation_id`（稳定内容指纹）、`content_fingerprint`、`task_id`、`plan_version`、`communication_id`、来源账户/文件夹/事件 ID、回复类型、提议新时段 JSON、状态（pending/applied/manual_review）、结果阶段/版本/等待类型/结局、时间戳；`UNIQUE(source_account_id, source_mailbox, source_event_id)`。 |
| `planning_registrations` | `task_id`、`schedule_item_id`（稳定日程 ID）、`plan_version`、`registration_source`、`slot_json`、`registered_at`、`created_at`；`task_id` PK、`schedule_item_id` 唯一。 |
| `schedule_mail_sources` | 直接邮件草稿创建的日程 ID、来源账户/文件夹/事件 ID/message ID、created_at；`item_id` PK/FK→schedules ON DELETE CASCADE、事件唯一键。 |

- 不持久化 Streamlit 控件/session 状态；任务 ID 继续使用稳定的 `mailplan:{account}:{mailbox}:{event}`。
- `planning_schema.sql` 仅 `CREATE TABLE IF NOT EXISTS`，不清空/修改 A2 或 L4-C 表；部署时在 `schema.sql`、`approval_schema.sql` 之后手工执行一次。
- 来源关联通过表字段/`PlanningTaskLink` 读写，不通过 `note` 文本匹配。

### 4.1 回复消费与检查点一致性

1. 页面/业务入口先完成原有校验：`confirmed=True`、回复类型、任务来源邮箱一致、不是原始邀请、当前等待 `recruiter_reply`、`plan_version`/`communication_id` 与当前模拟沟通一致、人工确认指纹匹配；全部在写入前拒绝旧版/错误关联/未确认回复。
2. 校验通过后先在 MySQL 写入 `pending` 消费记录（`operation_id=confirmation_token`；事件唯一约束保证同一邮件事件不能用于其他任务/方案版本），再调用既有 L5-B `submit_recruiter_reply` 推进工作流。
3. 推进成功后记录状态改为 `applied` 及结果阶段/版本；若此时失败，记录仍为 pending，但工作流已推进。
4. `recover_confirmed_reply_with(store, workflow, operation_id)` 仅当当前仍为 `AWAITING_INPUT/RECRUITER_REPLY` 且 `plan_version`/`communication_id` 与原记录匹配时，才用记录里的回复载荷继续处理并标 `applied`；工作流已推进（等待点/版本/沟通记录不匹配）时标 `manual_review` 并抛 `PlanningRecruiterReplyRejectedError`，绝不再次投递、不用于新方案。
5. 规划页显示 pending 记录；匹配原等待点时提供“继续处理已确认回复”，不匹配时明确警告需人工核对；已有 pending 记录时不再展示新回复表单。

## 5. 最终登记事务、幂等与检查点优先级

- `MySQLScheduleRepository.register_planned_schedule` 在一个事务内：锁日程写锁单例行 → 查 `planning_registrations` → 重读全部日程 → 复用 B3 `ScheduleService._validate_stored_state` 与 `detect_conflicts` → 有目标相关冲突返回 `conflict`（由原图 `replan` 路由继续动态重规划，不写日程/登记）→ 无冲突写入 `schedules` 和 `planning_registrations`（唯一键）。
- 其他日程写入口（`create/update/delete/create_mail_schedule`）也先取同一写锁，所以冲突检查到写入之间没有未受保护的新增日程竞争窗口；未新增 Redis/分布式锁。
- 稳定日程 ID 仍为 `planning-schedule:{task_id}`；已有登记记录直接返回已登记，不重复写。日程被用户主动修改或删除后登记记录仍保留：`inspect` 报 `REGISTERED` + `registration_recorded=True`，`schedule_written=False`（若已删），旧检查点重跑不会重建/覆盖。
- `SchedulePlanningWorkflow.inspect` 先查 `planning_registrations`：有登记记录即 `FINISHED/REGISTERED`，即使 SQLite 检查点缺失或仍停留在旧等待/待执行状态也不会降级为未开始/等待审批；`PlanningRun.checkpoint_error` 明确标记检查点异常，`resume_execution` 抛 `PlanningCheckpointAnomalyError`，`start/decide_registration/submit_recruiter_reply` 返回既有登记，不重新开启审批。
- 注入 `_insert_registration` 失败时事务回滚：日程与登记记录均不写入；故障排除后按原检查点的已批准状态 `resume_execution`/重试只登记一次。

## 6. 两个邮件日程入口互斥

- 邮件页“填入日程草稿”在草稿中携带结构化 `source_mail_event`（账户/文件夹/事件 ID/message ID）；日程页确认添加时调用 `career.schedule.mail_service.create_mail_schedule`。
- 业务写入层（非仅 UI）检查：该事件已有规划任务/规划登记记录则拒绝直接登记；已有直接登记来源则拒绝重复直接登记；MySQL 中同一事务写日程与 `schedule_mail_sources`；内存实现同样先检查后写并在失败时尽力撤销日程。
- 反向：`create_planning_task_from_event` / `MemoryPlanningStore.add_task` / `MySQLPlanningStore.add_task` 检查该事件是否已有直接登记来源，有则拒绝创建规划任务。MySQL 的 `add_task`/`set_task_link` 先取得与 `create_mail_schedule` 相同的 `schedule_write_locks` 行锁，避免双方在各自检查后才写入、同时占用同一事件。
- 页面同时禁用冲突入口并说明原因。
- 手动删除直接登记的日程会删除来源关联（MySQL FK CASCADE；内存页显式清理），之后事件可重新进入；**规划登记记录不随日程删除**，所以规划已登记事件不会因旧检查点被重新创建。

## 7. 页面集成

- 保留已有邮件页、日程页、规划页和 Agent 界面；没有重做 UI 或增加 Agent 写入工具。
- 规划页顶部新增“选择已有规划任务（重启后也可从这里继续）”下拉：读取 `PlanningStore.list_task_records`，新浏览器会话/重启后无需之前的 `session_state` 即可找到待处理任务。
- `_render_task_panel` 不再在普通页面重跑时自动启动未启动任务；只显示显式“启动规划任务”按钮。已启动的等待点继续由原有人工控件推进。
- MySQL 模式：`PlanningWorkflowService` 每次操作 `with sqlite_checkpointer(...)` 打开并关闭 SQLite 连接；不长期持有连接；memory 模式使用会话内 InMemorySaver。
- 保留所有人工确认、回复关联、模拟沟通及登记边界；不自动消费真实邮件、不发送真实邮件、不自动改期。

## 8. 关键测试与验收证据

### 8.1 默认内存测试（`tests.test_l5c_planning.MemoryL5CPersistenceTests`，4 项）

1. `test_shared_repository_builder_mail_entry_exclusion_and_no_fallback`：统一 builder、直接登记/规划互斥、手动删除后释放、MySQL 配置不可连接时抛 `RepositoryUnavailableError` 不回退。
2. `test_checkpoint_restart_registration_priority_and_manual_delete`：`PlanningWorkflowService` 关闭/重开 SQLite 后仍可读取；登记后新检查点缺失仍报 `REGISTERED` + `checkpoint_error`，`resume_execution` 抛 `PlanningCheckpointAnomalyError`；手动删除日程后旧检查点不重建。
3. `test_reply_consumption_recovery_and_mismatch_requires_manual_review`：pending 消费记录可受控恢复并标 `applied`；工作流已推进而记录仍 pending 时标 `manual_review`、不再次投递、不改变当前等待点。
4. `test_planning_page_lists_existing_tasks_without_selected_event`：无选中邮件事件时规划页可从已有任务列表找到任务，选中不会自动启动/推进，只显示显式启动按钮。

执行：`tests.test_l5c_planning.MemoryL5CPersistenceTests -v` → **Ran 4 tests in 4.336s / OK**。

### 8.2 真实 MySQL 测试（`tests.test_l5c_planning.MySQLPlanningPersistenceTests`，5 项）

环境：本机 MySQL Server **8.0.44** 用户态隔离实例，`127.0.0.1:33306`，专用 `_test` 库 `careerflow_l4c_test` 与临时账号（验收后停服/清理）；只重建 L5-C 表（`planning_schema.sql`）；合成数据，无真实模型/邮箱。

1. `test_mysql_schedule_crud_and_shared_repository_persistence`：真实 MySQL 日程 CRUD、更新/删除、新 Repository/新 Service 读回、统一 builder 与规划仓储读回；MySQL 直接邮件日程互斥/唯一与 FK CASCADE 删除释放。
2. `test_mysql_planning_cross_process_restart_and_checkpoint_priority`：**实际启动两个新的 Python 进程**（`tests/fixtures/l5c_mysql_worker.py`）：进程 A 从任务/邮件关联创建任务、候选选择、模拟沟通确认到等待招聘方回复；进程 A 退出后，进程 B 仅凭 MySQL 任务/检查点继续接受回复、最终确认并登记；之后检查点缺失仍以登记记录报 `REGISTERED`，删除日程后不重建。
3. `test_mysql_reply_consumption_unique_and_replan_blocks_old_plan`：同一回复事件幂等返回同一记录；不同方案版本/其他任务再次 reserve 均被事件唯一约束拒绝；等待期新增冲突后最终确认进入重规划、不登记旧方案、旧回复不能再消费。
4. `test_mysql_registration_transaction_rollback_checkpoint_priority_and_manual_delete`：在 `_insert_registration` 注入失败（日程已插入后）→ 事务回滚，日程/登记记录均为空；重试恢复只登记一次；检查点缺失仍报已登记；手动删除日程不重建。
5. `test_mysql_concurrent_mail_entry_uses_shared_schedule_write_lock`（PR #27 审查整改新增）：两个线程各自使用独立 `MySQLDatabase` 连接/事务，对同一邮件事件并发执行直接登记（`create_mail_schedule`）与规划创建（`add_task`/`set_task_link`）；覆盖 `add_task` 3 轮、`set_task_link` 2 轮，每轮都只允许一方成功，且最终数据库只存在直接来源或规划任务来源之一。

执行：`tests.test_l5c_planning.MySQLPlanningPersistenceTests -v` → **Ran 5 tests in 22.262s / OK**。

上一版合并执行（审查整改前，供参考）：`tests.test_db_mysql tests.test_i2_integration.I2MySQLIntegrationTests tests.test_l4c_approval.FormalApprovalMySQLTests tests.test_l5c_planning.MySQLPlanningPersistenceTests` → Ran 15 tests in 74.128s / OK。审查整改后按范围要求未重复全部真实 MySQL 测试，只重跑 L5-C 真实 MySQL 5 项。

### 8.3 全量默认回归

`.venv\Scripts\python.exe -m unittest discover -s tests` → **Ran 867 tests in 53.458s / OK (skipped=25)**。

`skipped=25` = 16 项真实 MySQL（A2 7 + I2 1 + L4-C 3 + L5-C 5，默认未设置 `RUN_MYSQL_TESTS`）+ 9 项既有真实模型/外部服务开关项；跳过项不计为通过。基线（`main @ c221e0a`）858 项；本轮新增 9 项（4 默认内存 + 5 真实 MySQL，含 PR #27 审查整改新增 1 项真实 MySQL 并发回归）。

### 8.4 验证范围说明

- 跨进程验证：本轮有**顺序的独立 Python 进程**重启恢复证据（进程 A 退出后进程 B 继续），不是多个进程同时审批/登记。
- 并发：最终登记及邮件来源绑定采用 MySQL `schedule_write_locks` 单行锁事务。PR #27 审查整改新增**同进程两线程 + 两个独立 MySQLDatabase 连接**的真实 MySQL 并发回归（直接登记 vs 规划 `add_task`/`set_task_link`，只允许一方成功）；仍**未做多个操作系统进程同时执行的跨进程并发压力测试**，不把顺序重启恢复或同进程并发结论外推为跨进程并发验证。
- 未调用真实模型；未使用真实邮箱数据；未连接招聘平台。

## 9. 已知限制

- MySQL 需先手工执行 `schema.sql`、`approval_schema.sql`、`planning_schema.sql`；应用不自动建表/迁移/清空。
- `memory` 模式的任务、回复、登记与日程仅在当前进程/会话；重启后不保留（这是离线演示模式，不宣称持久化）。
- 实际跨进程并发（多进程同时操作同一任务/日程）未做压力验证；同进程 SQLite 通过 `PlanningWorkflowService` 每次打开/关闭连接并加进程内任务 RLock，MySQL 写入口（含规划邮件来源绑定）用 `schedule_write_locks` 单行锁串行。
- 仅本地模拟沟通/登记；不发送真实邮件、不自动改期、不自动消费真实邮箱，不新增 Agent 写入工具。
- 旧规划任务无删除/重新打开 UI；手动从数据库删除任务/记录不在本轮 UI 支持范围。直接邮件日程的手动删除通过页面完成并清理来源关联。
- 规划页对已有任务只做最小列表/选择与显式启动；不新增完整任务管理、分页、搜索或历史归档。
- 未进入 L6；未重构 L5-A 决策、L5-B 状态机、B3 冲突/空闲算法。

## 10. 主要文件

- 新增：`career/db/planning_repository.py`、`career/db/planning_schema.sql`、`career/db/schedule_lock.py`、`career/schedule/mysql_repository.py`、`career/schedule/mail_models.py`、`career/schedule/mail_service.py`、`career/workflows/planning_service.py`、`career/workflows/planning_ids.py`、`tests/test_l5c_planning.py`、`tests/fixtures/l5c_mysql_worker.py`。
- 修改：`career/schedule/repository.py`、`career/schedule_page.py`、`career/planning_page.py`、`career/mail_page.py`、`career/workflows/planning_state.py`、`career/workflows/planning_errors.py`、`career/workflows/planning_nodes.py`、`career/workflows/schedule_planning.py`、`README.md`、`docs/team/MODULE_CONTRACTS.md`、`docs/team/README.md`。
- 未修改：A2 四表结构、L4-C 审批表/事务逻辑、L5-A 决策、B3 冲突/空闲算法、Agent 工具；未跟踪的 `study_tool_loop.py` 保持不动。

## 11. PR #27 审查整改（共享 MySQL 邮件来源写锁）

- 审查问题：`MySQLScheduleRepository.create_mail_schedule()` 已使用 `schedule_write_locks`，但 `MySQLPlanningStore.add_task()`/`set_task_link()` 在检查邮件来源互斥时未取得同一行锁，直接登记与规划创建并发可能同时通过检查并各自写入。
- 修复：新增小型公共辅助模块 `career/db/schedule_lock.py`，提供 `acquire_schedule_write_lock(cursor)`（锁名仍为 `schedules`，复用现有 `schedule_write_locks` 表，不新增表结构）；`MySQLScheduleRepository` 与 `MySQLPlanningStore` 共用它，避免循环依赖。
- 加锁入口：`MySQLPlanningStore.add_task`（进入事务后先锁，再检查直接来源/已有任务/登记记录并写任务）、`set_task_link`（先锁，再检查并绑定来源）、`record_direct_schedule`、`remove_direct_schedule_source` 均先取得同一行锁；`create_mail_schedule`、最终登记、普通日程 CRUD 保持同一加锁顺序（单行锁，事务结束释放）。
- 新增真实 MySQL 并发回归：`test_mysql_concurrent_mail_entry_uses_shared_schedule_write_lock`，两个线程各自独立数据库连接/事务，对同一事件并发直接登记与规划绑定（`add_task` 与 `set_task_link` 两种路径），每轮只允许一方成功；验证数据库最终只存在直接来源或规划来源之一。
- 未修改状态机、B3 时间算法、数据库表结构、无关功能；未新增依赖。
- 复验：L5-C 默认内存 4 tests 4.336s OK；L5-C 真实 MySQL 5 tests 22.262s OK；全量默认 867 tests 53.458s OK (skipped=25)。

# 架构说明

本文描述当前源码的真实分层、模块边界、设计模式使用位置与关键业务链路。文档与源码冲突时以源码为准。

## 1. 分层与依赖方向

```
展示层     frontend/src/**（Vue 3）           app.py / career/pages/（Streamlit）
接口层     career/api/routers/*.py            career/api/app.py（装配与异常映射）
业务层     career/*/service.py、career/*_service.py、career/applications/workspace.py 等
外部适配   career/parsers、career/jobs、career/mail、model/、career/materials/fact 校验等
数据访问   career/db、career/schedule/*repository*、career/feedback/repository.py、
           career/review/*repository*、career/resume/store.py 等
```

- 依赖方向自上而下；业务服务不依赖 Streamlit / FastAPI / SQL 字符串。页面只做控件与展示，Router 只做参数校验、调用服务与异常映射。
- 装配入口集中：
  - `career/business_services.py`：业务服务与仓储（含日程、课程、规划）的统一装配，负责按 `CAREERFLOW_STORAGE_BACKEND` 选择 memory/MySQL，失败直接抛出、不静默降级。
  - `career/pages/state.py`：Streamlit 会话级共享入口（`get_business_services`、`get_schedule_repository`、`get_schedule_service`、`get_planning_store`）。日程、规划、提醒页面和 `app.py` 共用同一会话实例。
  - `career/api/app.py`：`create_app(...)` 依赖注入入口，测试可注入替身服务、仓储或模型。检测到本地向量索引时，后台预加载 Chroma 依赖，设置页读取时再查询实际状态。
- 日程核心（`career/schedule/service.py`、`repository.py`、`mysql_repository.py`、`course_repository.py`、`course_service.py`、`mail_service.py`）不反向依赖页面、API 或 `business_services`。共享校验纯函数位于 `career/schedule/conflict.py` 的 `validate_schedule_items`，Service 与仓储共用，不再调用 Service 私有方法。
- 上层通过业务装配显式获得仓储（如 `BusinessServices.application_repository` / `feedback_repository`），不穿透 `_repository` 私有属性。

## 2. 设计模式：实际使用位置

只在出现真实多实现或装配复杂度时使用，不强行铺开。

| 模式 | 实际位置 | 说明 |
|---|---|---|
| 策略（Strategy） | `career/parsers/base.py` + `pdf.py` + `factory.py`；`career/jobs/provider.py` + `job_radar.py` / `offerdao.py`；`career/mail/provider.py` + `imap_provider.py` / `fake_provider.py` | 简历解析、岗位来源、邮箱来源各有统一契约与多实现，便于替换与离线测试 |
| 工厂（Factory） | `career/parsers/factory.py` 的 `ParserFactory`；`model/factory.py` 的 `get_chat_model` / `get_embedding_model` | 按输入类型/配置按需创建实现，调用方不关心构造细节 |
| 适配器（Adapter） | `JobRadarProvider`、`OfferDaoProvider`、`ImapMailProvider`、`FakeMailProvider` | 把官方 SDK / HTTP / IMAP 协议适配为内部 `JobProvider` / `MailProvider` 契约；`FakeMailProvider` 仅用于离线测试 |
| 仓储（Repository） | `career/db/repositories.py` + `memory_repository.py` / `mysql_repository.py`；`career/schedule/repository.py` / `mysql_repository.py`；`career/schedule/course_repository.py`；`career/mail/event_repository.py`；`career/db/planning_repository.py`；`career/feedback/repository.py`；`career/review/repository.py`；`career/resume/store.py`；助手 `career/assistant/store.py` | 业务逻辑与存储解耦；memory 与 MySQL 共享状态机/唯一约束/UTC 语义 |
| 依赖注入（手动装配） | `career/business_services.py`、`career/pages/state.py`、`career/api/app.py`、各 Service 构造函数（repository/provider/model/clock 可注入） | 不引入 DI 容器；测试通过构造函数或 `create_app(...)` 注入 Fake |
| 状态机（显式转移表） | 投递状态机：`career/applications/rules.py` 的 `ALLOWED_TRANSITIONS`，MySQL 仓储与审批仓储复用；同步状态机：`career/mail/sync.py`；工作流审批/规划状态：`career/workflows/application_approval.py`、`state.py`、`planning_state.py` | 转移规则集中声明，非法转移抛领域错误；反馈不写状态事件 |
| 工作流（LangGraph） | `career/workflows/application_approval.py`（模拟投递审批与恢复）、`career/workflows/planning_graph.py` + `planning_nodes.py` + `planning_service.py`（日程规划、模拟沟通、登记） | 检查点持久化 SQLite；恢复时重新校验版本/授权/幂等回执 |
| 服务层（Service） | `career/*/service.py`、`career/*_service.py`、`career/applications/workspace.py`、`career/dashboard/service.py`、`career/review/workspace_service.py` | 编排多步业务，隔离页面/接口与存储/模型 |
| 值对象（Pydantic 模型） | `career/schemas.py`、`career/jobs/models.py`、`career/db/models.py`、`career/schedule/models.py`、`career/workflows/*state.py` 等 | 校验、序列化、错误边界统一 |

明确不引入：DI 框架、CQRS、事件溯源、消息队列、微服务、多智能体框架、通用规则引擎、自研 ORM。

## 3. 后端模块地图

| 模块 | 位置 | 职责与边界 |
|---|---|---|
| 基础 Agent / 记忆 / RAG | `agent/`、`memory/`、`rag/`、`model/` | ReactAgent、中间件观测、会话 JSONL 与偏好向量、知识库集合、模型工厂 |
| 简历 | `career/parsers/`、`career/resume/service.py`、`career/pages/resume.py`、`career/resume/`（工作区/SQLite/PDF 存档）、`career/api/routers/resumes.py` | 解析、授权提取、人工核验、不可变确认快照、版本与源文件读取 |
| 岗位探索 | `career/jobs/`、`career/pages/job_search.py`、`career/pages/job_import.py`、`career/api/routers/jobs_exploration.py` | 双源搜索、规则匹配、可信岗位登记、手动 JD 草稿与确认、快照更新/调度 |
| 业务核心（A2/A3） | `career/applications/`、`career/db/`、`career/materials/`、`career/pages/application.py`、`career/pages/materials.py`、`career/api/routers/applications.py` / `materials.py` / `favorites.py` | 投递状态机、材料草稿/事实校验/确认快照、收藏幂等、MySQL/内存仓储 |
| 投递管理工作区 | `career/applications/workspace.py`、`career/api/routers/applications.py` | 统计/筛选/排序、详情聚合、下一步行动、可信岗位创建、助手交接 |
| 人工审批 | `career/db/approval_repository.py`、`career/workflows/application_approval.py`、`career/api/routers/approvals.py` | 审批任务、首次决定生效、唯一模拟回执、检查点恢复、幂等与并发 |
| 邮箱与招聘事件 | `career/mail/`、`career/pages/mail.py`、`career/schedule/mail_service.py`、`career/api/routers/schedule.py` | 只读 IMAP 同步、逐封授权提取、事件仓储与派生状态、直接登记写锁 |
| 日程与课程表 | `career/schedule/`、`career/pages/schedule.py`、`career/pages/planning.py`、`career/api/routers/schedule.py` | 时区/冲突/空闲纯函数、醒目仓储、课程草稿修订与确认、截图视觉能力边界、工作区聚合 |
| 日程规划工作流 | `career/planning/`、`career/workflows/planning_*`、`career/schedule/planning_workspace_service.py`、`career/db/planning_repository.py` | 确定性决策规则、LangGraph 断点恢复、模拟沟通/回复版本绑定、最终登记 |
| 求职复盘与提醒 | `career/review/`、`career/feedback/`、`career/reminders/`、`career/pages/review.py`、`career/pages/reminders.py`、`career/api/routers/review.py` | 投递统计、反馈记录、授权复盘与证据核对、只读待办聚合 |
| 求职工作台 | `career/dashboard/`、`career/api/routers/dashboard.py` | 统计、只读待办、月历、进度聚合；列表读取上限与不可用均显式提示，不暴露内部审计明细 |
| 助手会话与工具 | `career/assistant/`、`career/agent_tools/`、`career/api/routers/assistant.py`、`career/api/trusted_inputs.py` | 会话/消息/SSE、实时授权、工具权限校验、可信简历/岗位上下文、人工审批发起 |
| 系统设置 | `career/settings/service.py`、`career/settings/store.py`、`career/api/routers/settings.py` | 受保护配置中心：密钥不回显、候选检测、原子持久化、环境覆盖与生效状态 |
| 演示隔离 | `career/demo_seed.py`、`demo/demo_app.py` | 独立 MySQL 演示库 + 独立运行目录 + 合成数据，启动前校验归属/版本 |

## 4. 关键业务链路

### 4.1 简历 → 助手可信上下文 → 材料

1. 上传/解析只产生逐页原文；提取必须 `consented is True`，检查先于模型客户端创建。
2. 确认必须 `acknowledged is True` 且 `expected_revision` 匹配，事务内切换唯一生效快照并保存历史版本。
3. 确认成功由服务端同步到助手各会话上下文，并撤销旧 `resume` / `material_generation` 授权、通过 `context_version` 在模型/工具边界停止旧任务。
4. 材料生成复用已确认简历与岗位；生成请求必须携带用户所见的 `expected_resume_confirmed_at` 与 `expected_job_snapshot_hash`，后端在模型调用前核对已确认简历版本、可信岗位快照与投递快照一致，不符返回 409 `material_context_conflict` 且模型零调用；事实校验要求陈述与原文逐字一致，修改后确定性重核验，仅标点不同的重复事实/断言会按归一化键合并；确认时再次校验版本与确认状态，冲突返回 409。

### 4.2 投递 → 审批 → 模拟投递

- 投递状态机：`DRAFT → SUBMITTED | CANCELLED`；`SUBMITTED → INTERVIEWING | REJECTED | CANCELLED`；`INTERVIEWING → OFFERED | REJECTED | CANCELLED`；`OFFERED/REJECTED/CANCELLED` 终态。
- 普通业务 `ApplicationService.transition/submit` 禁止进入 `submitted`（同状态幂等读取除外）：`submitted` 只能由 `ApplicationApprovalService` 的人工审批模拟投递执行事务写入：用户显式选择已确认材料并批准，事务内检查版本/确认快照指纹，写唯一模拟回执（`channel=simulated`）。兼容 HTTP 写入创建投递固定 `source=manual`，旧收藏只保留未受信快照，不能绕过可信岗位登记。
- 重复决定/恢复以首次决定与既有回执为准；即使检查点落后也不会二次提交；并发创建同一审批在锁内复用。

### 4.3 邮件 → 招聘事件 → 规划

- 邮件同步只读 IMAP；事件提取必须由用户逐封授权后调用模型，模型输出保留逐字证据，不可信正文只作为数据。
- 事件有派生态（待核对/待规划/等待人工确认/已完成/已过期/无需处理/状态不可用）；过期、已关联、已消费回复或已结束任务不会重复进入待处理，服务端拦截绕过页面的旧版本操作。
- 规划工作流使用 `planning:{task_id}` SQLite 检查点；模拟回复必须携带页面看到的 `plan_version` 与 `communication_id`，不匹配返回 409；最终登记在日程写锁事务内复查冲突并幂等写入。

### 4.4 日程/课程表

- 写入门槛统一由 `validate_schedule_items` 校验整组区间与时区规则；冲突/空闲由纯函数计算，MySQL 仓储在事务内复查；普通日程更新带 `expected_updated_at`，内存写锁或 MySQL 事务行锁内比较版本，同版本并发仅一个成功、另一个 409，成功更新后的版本标识可靠变化。
- 课程表导入（xlsx/csv/手动/截图）只生成草稿；确认、替换、移除均校验 `expected_revision` 与写锁；只清理课程表归属的日程，不影响面试/笔试/准备/个人日程。
- 视觉识别按当前配置模型保守判定；不支持时明确禁用，不换模型、不伪造结果。

### 4.5 复盘、提醒与工作台

- 复盘授权在服务层检查，未授权不创建模型客户端；引用无法核对的发现被剔除，发生剔除时弃用模型原始总结并由程序重建。
- 提醒为即时只读聚合，不写库、不轮询、不发通知；数据源不可用与列表达到读取上限均显式提示，不伪装为 0 条。
- 工作台只读聚合统计、待办、月历与进度；不向浏览器返回 `audit_detail` 等内部审计明细，`source` 使用面向用户的来源名称。

## 5. 前端架构

- `frontend/src/views/`：工作台、助手、简历、岗位、投递、日程、复盘、设置页面；`components/` 按领域拆分；`composables/useReal*.ts` 负责真实 API 状态与错误处理，`mocks/` 仅用于显式 Mock 模式。
- 模式解析集中在 `frontend/src/config/mode.ts`：`parseMode` / `resolvePageMode`。`assistantMode.ts` 读取 `VITE_ASSISTANT_MODE`（默认 `real`），其余页面配置（resume/jobs/applications/schedule/review/dashboard/settings）未显式设置时继承助手模式；非法值构建期报错。
- 真实模式请求失败只展示错误并可重试，不回退 Mock；Mock 模式（`.env.mock` / `npm run dev:mock` / `build:mock`）不请求 `/api`、不调用外部模型，页面明显标注演示模式，仅使用合成数据。
- 旧占位页与占位定义已移除，路由只保留已实现的真实页面；未知路径走既有回退处理。
- 列表截断：复盘概览下游标（`feedbacks_truncated` / `applications_truncated`）与日程工作区 `notices` 会驱动页面提示与计数文案，避免在截断时仍显示“全部”。

## 6. 持久化与运行数据

| 存储 | 内容 | 位置/配置 |
|---|---|---|
| 业务 MySQL（可选） | 投递、状态事件、材料、收藏、审批任务/回执、反馈、日程、课程草稿/课程表/归属、规划任务/回复/登记 | `CAREERFLOW_STORAGE_BACKEND=mysql` + `CAREERFLOW_MYSQL_*`；脚本 `career/db/{schema,approval_schema,planning_schema,feedback_schema,course_schema}.sql` |
| 内存仓储（默认） | 同上，仅当前进程/会话 | `CAREERFLOW_STORAGE_BACKEND=memory` |
| 助手 SQLite | 会话、消息、请求事件、实时授权（授权默认不跨重启恢复） | `.runtime/assistant.db` / `CAREERFLOW_ASSISTANT_DB` |
| 简历 SQLite | 草稿、PDF 原件、逐页文本、不可变确认快照 | `.runtime/resume.db` / `CAREERFLOW_RESUME_DB` |
| 邮件 SQLite | 只读同步邮件、事件与来源关联 | `.runtime/mail.db` / `MAIL_DB_PATH`（其余邮件变量见 `career/mail/settings.py`） |
| 工作流检查点 | 审批与规划的 LangGraph 检查点 | `.runtime/workflows/checkpoint.db` / `CAREERFLOW_WORKFLOW_CHECKPOINT_FILE` |
| 信任/设置/对话 | 可信岗位登记、页面持久化设置、会话历史 | `.runtime/` 下独立文件，均被 Git 忽略 |

应用启动与页面重跑不执行 DDL、不清空数据；MySQL 连接或查询失败明确报错（API 映射 503），不会降级到内存或 Mock。

## 7. 授权与安全边界

- 无多用户登录/鉴权，仅本机单用户使用；`/trusted-resume`、`/trusted-jobs` 受 `CAREERFLOW_HOST_TOKEN` 保护，未配置即 403。
- 所有外发模型前的授权（简历/材料/岗位抽取/复盘/邮件事件）在服务层使用严格 `is True` 判断，且检查先于模型客户端创建。
- 助手授权按「会话 × 5 个 scope」隔离：`resume`、`applications`、`recruitment_emails`、`schedule`、`material_generation`；`resume` / `material_generation` 绑定当前 `ConfirmedResume.confirmed_at`，重新确认或撤销后失效；`recruitment_emails` 绑定邮箱账户 + 文件夹 + 配置来源版本（`mail_source_scope`），切换邮箱配置后旧授权失效、旧模型历史经 revision 隔离、在途任务在下一模型/工具边界停止；逐封邮件提取也绑定相同来源作用域，旧请求 409 `mail_source_scope_conflict`；工具执行前由后端再次校验，不信任前端布尔值。
- Agent 工具只能调用业务服务，无审批决定、授权变更、可信上下文写入、真实投递/发信/自动改期权限。
- 页面、日志与接口不泄露密钥；设置中心密钥不回显；Dashboard 不下发内部审计明细；错误响应使用受控 `{detail:{code,message}}`。
- 证据校验只能证明文字在原文中出现过，不能保证模型未曲解或漏抽，因此所有模型产出保留人工核对与确认环节。

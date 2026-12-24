# 职序 · CareerFlow

从 [agent_demo](https://github.com/ZHTodd223/agent_demo/tree/db9a8bd) 精简的单用户本地学习版。保留对话、工具调用、会话恢复、长期偏好和知识库。简历匹配、投递、邮箱和日程规划将由学习者实现。

## 运行

使用 Python 3.12 和 uv，在仓库根目录执行。离线测试无需 API Key，使用脚本模型、确定性测试向量和本地 Chroma。

```powershell
uv sync --locked
uv run python -m unittest discover -s tests -v
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

填写 .env 中三项 CHAT 参数。沿用原项目的 OpenAI 兼容服务即可，模型名也要填写。基础对话可留空所有 EMBEDDING 项。

```powershell
uv run python main.py --session demo
uv run streamlit run app.py --server.address 127.0.0.1
```

命令行空行退出。同一会话 ID 可恢复历史。两个入口共享 local 用户，避免同时写同一会话。仅供本机学习，无鉴权。若要指定临时目录，请先将 TEMP、TMP 和 uv 缓存指向允许写入的工作盘。

## OfferPilot 前端（P6-C1 / P6-C2B / P6-C3 / P6-C4 / P6-C5 / P6-C6）

独立前端工程位于 [`frontend/`](frontend/README.md)，包含公共导航布局、Mock 版求职工作台首页，以及已接入真实服务的 AI 助手、我的简历、岗位探索、投递管理与智能日程页（各页面的 Mock 演示模式仍可显式启用）。

```powershell
cd frontend
npm install
npm run dev
```

默认访问 `http://127.0.0.1:5173`，开发态 `/api` 代理到 `http://127.0.0.1:8000`。路由、模式隔离与目录说明见[前端说明](frontend/README.md)。

## 智能日程与课程表导入（P6-C6）

新增 `/schedule` 真实页面与 `/api/schedule/*` 接口：统一侧边栏入口“智能日程 / Schedule / 06”，周视图按真实起止分钟排布周一至周日 24 小时时间轴，支持月视图、上一周/下一周、返回今天、分类筛选、重叠并排、冲突标记与空白时段新建。页面四张统计卡、右侧事务中心以及新建/编辑/删除均读取后端真实日程，不使用前端模拟冲突或空闲计算。

- **课程表导入**：支持标准 `.xlsx` / `.csv`（可从页面或 `GET /api/schedule/course-template?format=xlsx|csv` 下载不含示例课程的模板）、手动录入与截图识别。所有方式只创建可编辑草稿；`PATCH /api/schedule/course-import/{draft_id}` 携带 `expected_revision` 做乐观并发，用户必须填写学期、第一教学周（周一）、时区、真实起止时间或节次映射，逐项修正后以 `acknowledged: true` 确认。确认事务重新校验全部字段，在既有 `schedule_write_locks` 写锁内生成固定课程日程并检测与面试/笔试等日程的冲突；确认结果绑定 `confirmed_table_revision`，旧草稿重复确认只会幂等返回其确认过的版本，课程表被后续替换后返回 409 冲突，旧版本兼容仅在 revision=1 未替换时生效。取消草稿不改动正式课程表，重新导入仅替换旧课程表归属的日程，绝不影响面试、笔试、准备任务或个人日程。移除课程表必须提交 `expected_revision`，写锁事务内比较当前版本后才清理；旧页面不能用旧 revision 删除已替换的新版本。
- **截图识别边界**：启动时按当前配置模型名保守判定视觉能力；当前 `deepseek-flash` 不支持图片输入，页面显示真实限制并禁用提交，不发送截图、不换模型、不伪造结果。仅当当前模型已知支持视觉且用户显式同意后，才将截图交给模型生成待核验草稿。
- **邮件与规划**：复用现有只读 IMAP 同步与 SQLite 邮件/事件仓储；`POST /api/schedule/mail/sync` 仅拉取，`POST /api/schedule/mail/extract` 必须先由用户针对邮件勾选授权。页面展示同步状态、原始逐字证据、警告与待确认招聘事件。工作区为每个事件返回派生态 `event_states`（待核对、待规划、等待人工确认、已完成、已过期、无需处理、状态不可用）：过期、已关联、已直接登记、已消费回复与已结束任务不重复计入待处理；旧事件在服务端同样不能绕过限制新建规划任务。规划任务或邮件读取异常时明确报错/标记状态不可用，不显示为 0 条。`/api/schedule/planning/tasks/*` 封装既有 `PlanningWorkflowService` / LangGraph 工作流：从事件创建并启动任务、查看候选与冲突原因、选择候选、确认模拟沟通、记录招聘方模拟回复、确认最终登记、恢复执行中断。模拟回复请求必须携带页面看到的 `plan_version` 与 `communication_id`，服务端严格核对；目标被替换或重规划后返回 409 `planning_reply_version_conflict`，不绑定新一轮沟通，仍由原工作流检查重复/过期回复。没有真实发信、自动接受或自动改期；登记最终仍由 `register_planned_schedule` 在写锁内重查并写入真实日程。
- **准备建议与空闲时间**：`POST /api/schedule/free-slots` 复用 `ScheduleService.find_free`；`POST /api/schedule/preparation-plan` 基于同一空闲算法只返回未来的面试/笔试准备任务建议，不自动写入，用户点击“创建准备任务”后才走普通日程创建接口并再次检测冲突。
- **AI 助手交接**：`POST /api/schedule/assistant-handoff` 只从服务端日程/规划任务生成不超过 300 字的提示词；Vue 把提示词填入 AI 助手输入框并跳转，不自动发送消息、不注入授权、不暴露宿主令牌。真正发送仍由用户点击，日程工具仍需会话级 `schedule` 独立授权。
- **持久化**：MySQL 模式新增 `course_drafts`、`course_tables`、`course_table_schedules`，部署需按上文「业务数据持久化」的新库/升级命令手工执行 [`career/db/course_schema.sql`](career/db/course_schema.sql)（只建缺失表、可重复执行；演示初始化清单也已包含该脚本）；事务覆盖草稿确认、整表替换、仅归属课程清理与并发控制，服务重启后课程表、已确认课程日程、规划任务和登记结果均可恢复。默认 memory 模式仍只保存在当前进程内（离线演示用途）。
- **验证**：后端离线全量 `Ran 1008 tests ... OK (skipped=35)`；隔离 MySQL 测试库的课程/规划/投递/审批/集成套件 `Ran 37 tests ... OK`；前端 `npm run typecheck`、`npm run build`、`npm run build:mock` 通过；真实 FastAPI(MySQL) + 只读 IMAP 测试邮箱 + `deepseek-flash` 模型完成导入/修改/确认、冲突、空闲、招聘事件识别、LangGraph 登记与重启恢复，并在 1920×1080、1440×900、1280×720、390×844 完成页面检查。最终审查补齐：旧版本草稿/移除保护、模拟回复版本绑定、事件派生状态与失败提示、全新建库与已有库幂等升级命令，并用隔离 MySQL 与真实浏览器复查导入、替换、旧页面移除冲突、旧页面模拟回复冲突和后端不可用错误页。
- 真实联调证据、四尺寸截图与限制见 [`docs/evidence/p6c6/README.md`](docs/evidence/p6c6/README.md)。

## AI 助手真实 Agent（P6-C2B）

AI 助手默认使用真实模式：Vue → Vite 同源 `/api` 代理 → FastAPI → 现有 `ReactAgent` / 八个 Agent 工具 → 真实模型；真实工具事件、授权请求、结构化结果和人工审批状态全部来自后端。Mock 演示通过 `npm run dev:mock`（或构建时 `VITE_ASSISTANT_MODE=mock`）显式启用，真实接口失败不会自动降级为 Mock。

```powershell
# 后端：默认 memory 业务库；需要跨进程业务数据时设置 CAREERFLOW_STORAGE_BACKEND=mysql 并先执行既有 SQL schema。
uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000
# 另开终端启动真实模式前端
cd frontend
npm run dev
# Mock 演示（独立 .env.mock，明显显示“演示模式”）
npm run dev:mock
```

- 助手会话、消息、请求事件与实时授权存于 `.runtime/assistant.db`（可用 `CAREERFLOW_ASSISTANT_DB` 指定路径）；刷新/服务正常重启后历史消息与审批卡片可恢复，**实时授权默认不跨重启恢复**，需要重新授权。业务投递/材料/审批仍由 `CAREERFLOW_STORAGE_BACKEND` 选择 MySQL 或内存，审批使用原有 MySQL 表 + `.runtime/workflows/checkpoint.db`。
- 会话接口位于 `/api/assistant/sessions`（CRUD、消息 SSE、重试、取消、授权、可信上下文与发起审批），审批接口位于 `/api/approvals`（候选、查询、决定、恢复）。发送消息必须带 `request_id`；重复相同请求只重放已落库事件，不重复调用 Agent；同一会话同时只允许一轮生成。
- 数据授权按“会话 × 5 个 scope”隔离：`resume`、`applications`、`recruitment_emails`、`schedule`、`material_generation`。`resume`/`material_generation` 绑定当前 `ConfirmedResume.confirmed_at`，重新确认简历或撤销后旧授权失效；`match_jobs`/`explain_job_match` 只认 `resume`，`generate_material` 只认 `material_generation`，工具执行前由后端 `ToolSessionState` 再次校验，不信任前端布尔值。
- SSE 事件只包含关联 ID（会话/请求/消息）、真实工具开始/完成/失败、结构化业务结果、授权请求和终态；不转发模型内部思考。真实模型支持增量输出时发送 `assistant.delta`，否则发送完整 `assistant.message`。停止生成是协作式中止：在模型/工具边界停止后续步骤，不能撤回已发给模型的数据或已完成的业务操作。
- 审批任务由用户在助手页“上下文与授权”中明确点击发起（Agent 没有创建/批准审批的工具权限），绑定真实 `application_id`、`material_id`、材料版本和确认快照指纹；决定与恢复复用 `ApplicationApprovalService` 的首次决定生效、业务回执唯一与检查点恢复逻辑。所有投递均为本地模拟，不向企业发送真实简历或邮件。
- 本项目是本机单用户应用，无多用户登录/鉴权；会话 ID 不是身份认证。仅绑定 `127.0.0.1` 使用，不随意开放公网；默认无 CORS，开发使用 Vite 同源代理。
- `/trusted-resume`、`/trusted-jobs` 是**受宿主令牌保护**的兼容/宿主接口：只有进程配置了未提交的 `CAREERFLOW_HOST_TOKEN`，且请求头 `X-CareerFlow-Host-Token` 携带相同令牌时才接受，否则 403 `trusted_host_required`（未配置即禁用）。令牌只存在于本地后端进程，不进入 Vue、Vite 环境变量、浏览器请求或前端构建产物。
- 默认 FastAPI 装配启用新的服务端已确认简历记录：`/api/resumes/draft/confirm` 成功后才把不可变快照指针切换为当前生效版本，并由后端内部调用同步到助手。此后 `/trusted-resume` 不能再注入另一份简历；请求必须与当前已确认快照一致，否则返回 409 `trusted_resume_managed`。`/trusted-jobs` 继续用于可信岗位快照，服务端不重新验证宿主提供的岗位来源。页面不再由 Vue 构造 `ConfirmedResume`，普通用户入口就是「我的简历」页。
- 撤销授权、替换已确认简历/岗位或重启清空授权后，旧任务在下一个模型/工具边界停止；历史回答仍在界面展示，但只有生成时授权快照 revision 仍完全有效的回答才会再次进入模型上下文。可信快照变化即使尚未授权也会使进行中的旧任务失效（`authorization_changed`）。
- `request_id` 重放绑定会话、请求类型（message/retry/continue）、内容和重试目标；同 ID 不同请求返回 409。取消返回 `cancelling` 是协作式请求；终态事件和 SSE 关闭后，会话仍保持 busy 直到后台 worker 线程真正退出，期间新请求 409。服务关闭会等待进行中的任务并以终态（cancelled/failed）收束，不留 running。
- 审批卡片区分人工决定与执行结果：`executionStatus` 为 `awaiting_decision` / `resumable` / `approved_not_executed` / `executed` / `invalid` / `unknown` / `unavailable` / `missing` 等；仅 `receiptValid=true` 且 `channel=simulated` 的后端回执展示模拟投递成功。审批状态查询失败或任务缺失时不沿用旧卡片成功态，并清除旧回执字段。并发创建同一审批在进程锁内按投递、材料、版本、确认指纹复用；拒绝后重新申请会新建任务。
- 本轮自动化：后端离线全量 928 项通过（skipped=26，均为真实 MySQL/外部开关项）；隔离测试库的 MySQL 门控测试 28 项通过；前端 `typecheck`、真实/Mock 生产构建通过。

## 我的简历（P6-C3）

新增 `/resume` 真实页面：上传真实文本型 PDF → 先解析逐页原文（不调用模型）→ 用户主动勾选同意后调用外部模型提取结构化草稿 → 人工核验/修改/补充 → 逐项查看原文证据 → 主动确认 → 生成不可变确认快照。页面同时区分**当前生效版本**与**正在编辑但尚未生效的草稿**，上传新 PDF 或编辑草稿不会静默覆盖已确认快照。

```powershell
# 后端（默认 memory 投递/材料库不变；简历工作区使用独立 SQLite）
uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000

cd frontend
npm run dev          # 真实模式：http://127.0.0.1:5173/resume
npm run dev:mock     # 合成演示模式（不调用 /api，不调用外部模型）
```

- **持久化**：草稿、PDF 原件、逐页文本和不可变确认快照保存在 `.runtime/resume.db`（WAL + `BEGIN IMMEDIATE` 事务；可用 `CAREERFLOW_RESUME_DB` 指定路径）。刷新或服务重启后恢复；确认事务成功后一次性切换 `active_version_id`，确认失败回滚，不丢失原生效版本；相同草稿与同一 PDF 的重复/并发确认幂等，只生成一个快照；同一修订的并发提取在单进程内串行校验，后到请求只得到冲突，不重复调用外部模型。新源文件的 PDF 摘要（SHA-256）也参与版本身份，源文件变化时即使抽取内容相同也会生成新版本。历史版本仅提供只读查询，没有改/删路由。
- **接口**（`/api/resumes`）：`GET /workspace`、`GET/PATCH /draft`、`POST /upload`、`POST /draft/extract`、`POST /draft/confirm`、`GET /active`、`GET /versions`、`GET /versions/{version_id}`、`GET /draft/source?revision=…`、`GET /draft/pages/{page}?revision=…`。上传/提取/确认的请求都带 `expected_revision`；原文/PDF 读取必须带当前草稿修订号，不匹配返回 409 `resume_conflict`，避免多标签页把旧结构化信息与新原文关联；提取必须 `consented: true`，确认必须 `acknowledged: true`（均为严格布尔）。错误统一为受控 `{detail:{code,message}}`，不把简历正文放入 URL 或错误中。
- **原文与证据**：pypdf 逐页提取真实文本，记录真实页数；前端可按页切换、在真实原文中精确匹配证据并做淡黄高亮，无法匹配时只展示真实证据文本并明确提示，不伪造坐标。结构化区标题按真实状态显示「已确认 / 待确认草稿 / 未生效草稿」。桌面端双栏高度受视口约束，编辑器与原文区各自内部滚动，确认按钮保持在近处；移动端保留自然堆叠与结构/证据面板切换。扫描版、加密、空文件、损坏文件、类型/大小超限均明确报错；没有 OCR。用户修改或补充的字段清除旧证据并标记为“用户补充”，不会伪装成原文提取。
- **真实/ Mock 隔离**：默认不设变量为 real；`npm run dev:mock` / `.env.mock` 同时设置 `VITE_RESUME_MODE=mock`，页面显著标注“演示模式”，只用合成数据并保存在当前页面内存，不调用外部模型或真实接口。真实模式接口失败只显示真实错误，不回退 Mock。
- **AI 助手可信简历联动**：确认成功后由 `ResumeWorkspaceService` 的后端内部监听调用 `AssistantService.sync_confirmed_resume()`，从服务端唯一生效记录同步到各助手会话的 `ToolSessionStore`；新建会话可获得当前已确认简历，但不会自动获得 `resume`/`material_generation` 授权。已有会话在读取/授权/运行边界按服务端记录校验。新版本确认会撤销旧的 `resume` 与 `material_generation` 授权（其他独立 scope 保留），并通过 `context_version` + `RunGuard` 在下一个模型/工具边界停止依赖旧简历的在途运行（`authorization_changed`）；历史消息不删除、不改写。重启后恢复可信简历上下文，但所有实时授权默认清空。材料生成的可信来源也优先读取服务端已确认记录。
- **自动化**：离线全量 `Ran 947 tests ... OK (skipped=26)`（26 项为真实模型/MySQL 等门控项默认跳过）；另在隔离 `*_test` MySQL 库运行四组相关套件 28 项全部通过；单独运行一个真实模型合成简历提取用例通过，并已在浏览器真实走通上传→授权提取→编辑→确认→版本记录；`npm run typecheck`、`npm run build`、`npm run build:mock` 均通过；已检查真实及 Mock 构建产物不包含宿主令牌。页面截图与浏览器检查见 `docs/evidence/p6c3/`。

## 投递管理（P6-C5）

新增 `/applications` 真实页面，复用原有投递、岗位可信登记、材料、反馈、日程与人工审批服务，不建立独立前端投递库。页面包含四张真实统计卡、可搜索/筛选/排序的投递列表、带真实阶段计数的 SVG 求职进程曲线，以及共用的右侧详情抽屉。

- **后端入口**：`GET /api/applications/workspace` 返回真实统计与筛选列表；`GET /api/applications/{id}/detail` 聚合状态历史、材料草稿/确认快照、审批、反馈、招聘事件候选（`recruitment_candidates`）与下一步行动；`POST /api/applications/from-trusted-job` 只接受服务端可信岗位引用（`job_identity` + `snapshot_hash`），由服务端校验快照/重复并绑定当前已确认简历时间；`POST /api/applications/{id}/assistant-handoff` 复用岗位探索的精确目标绑定（`handoff_job` / `bind_handoff_target`），仅在投递历史快照字段与当前可信记录一致时建立目标，不匹配或缺失时明确 409/404，不会静默替换或伪造引用；投递记录读取仍需独立授权。`GET /api/jobs/trusted` 只读列出已有可信岗位供向导选择。原有 `PATCH /api/applications/{id}/status` 与 `/api/approvals/*` 的边界保持不变。
- **状态与流程**：状态机未改。五个视觉节点按真实状态映射为待投递/已投递/笔试/面试/Offer；现有后端没有独立笔试状态，因此笔试节点显示“— / 暂未独立统计”而不是 0，绝不虚增。`rejected`、`cancelled` 独立保留在“结束记录”与状态筛选中。`draft → submitted` 只能由显式人工审批 + 有效本地模拟回执完成；普通状态推进只显示后端允许的转换。普通界面将审批任务 UUID、岗位 identity、原始回执等收纳到可展开的“技术详情 / 审计信息”，保留完整原始数据。
- **下一步行动**：只聚合明确关联到该投递的日程（`linked_application_id`）与有效审批任务；仅按公司+岗位名称精确匹配、未经人工确认的招聘事件只进入“待核对候选”，不计入下一步行动。`extracted`/`needs_review` 之外（如 `linked` 或非活动状态）不进入候选；没有依据时显示“暂无已关联的下一步安排”。只读数据源失败会显示 warning，主业务数据读取失败时统计/记录总数显示“—”或“暂不可用”，映射为真实 503 错误，不回退到内存或 Mock。
- **创建向导**：居中三步弹窗，从我的收藏或服务端可信岗位选择；手动添加复用岗位探索的 JD 草稿→人工核验/显式授权→确认导入流程，不自动调用模型。创建时只提交可信引用和备注，服务端再次校验重复与快照；创建成功刷新统计、列表与求职进程。材料必须在投递创建后由 AI 助手生成并人工确认，不在向导中伪造关联。
- **真实/Mock**：新增 `VITE_APPLICATIONS_MODE=real|mock`（未设置继承助手模式），`.env.mock` 显式启用 Mock。真实模式失败只显示错误并可重试；Mock 仅使用标注清楚的合成数据，覆盖筛选、排序、求职曲线、详情、审批演示与三步向导，不请求 `/api` 或外部服务。
- **验证入口**：`tests/test_application_management.py` 覆盖可信创建/重复校验、统计筛选排序、详情聚合、下一步行动、审批回执/拒绝/幂等、助手交接与失败展示；`tests/test_application_management_mysql.py` 覆盖隔离 `*_test` MySQL 下的创建、审批回执和重启一致性。前端检查见 [前端说明](frontend/README.md)。
- **验收截图**：关键真实/Mock 页面与 1920/1440/1280/390 视口截图见 [P6-C5 浏览器验收截图](docs/evidence/p6c5/README.md)。

## 合成演示环境（P6-A）

面向演示/验收的隔离环境：初始化独立 MySQL 演示库、独立运行目录与合成数据（6 封合成邮件、6 条预置事件、2 条固定课程、1 份合成 PDF 简历、5 条合成手动岗位）。不依赖 L6 临时文件、个人绝对路径或真实快照岗位 ID；不清空既有数据库，也不读取真实邮箱/真实向量库。设计与验收见 [P6-A 阶段说明](docs/P6-A.md)。

在仓库根目录的**同一个 PowerShell 窗口**执行（MySQL 8.0+；账号需能创建新库，或已有空演示库；演示库名必须 `demo_` 开头或 `_demo` 结尾，不要使用真实业务库名）：

```powershell
$env:CAREERFLOW_MYSQL_HOST = '127.0.0.1'
$env:CAREERFLOW_MYSQL_PORT = '3306'
$env:CAREERFLOW_MYSQL_USER = '<你的账号>'
$env:CAREERFLOW_MYSQL_PASSWORD = '<你的密码>'
$env:CAREERFLOW_MYSQL_DATABASE = 'careerflow_demo'
uv run python -m career.demo_seed init
uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531 --server.headless true
```

- `init` 只在新的/空的演示库或本工具标记（`p6a_demo_seed_meta`）的演示库中建表并写入；已存在且非空但没有该标记的库会被拒绝。`--reset-demo` 只重建本工具标记的演示库和 `.runtime/demo/<database>/` 运行目录，并按当天（Asia/Shanghai）重新生成日程、邮件与岗位日期；刷新日期时再运行 `uv run python -m career.demo_seed init --reset-demo`（之后刷新浏览器/新开会话重新载入预载岗位）。
- 每个演示库对应独立运行目录 `.runtime/demo/<database>/`（`mail.db`、`seed.json`、`synthetic_resume.pdf`、`synthetic_jobs.json`、`run/`，全部被 Git 忽略）。`run/` 内分别保存演示的助手库、简历库、可信岗位登记、设置文件、工作流检查点与对话历史，不与正式 `.runtime` 串用。示例端口 8531 便于与真实运行区分。
- **启动前数据库侧校验**：`demo/demo_app.py` 不只依赖库名与本地 `seed.json`，还会只读查询目标 MySQL 的 `p6a_demo_seed_meta`，校验 `owner=careerflow-p6a-demo`、`status=complete`、`seed_version=p6a-demo-v1`（以及 `synthetic=1`）。缺失、未完成、归属或版本不符会拒绝启动，不创建或修改业务数据；本地 `seed.json` 仅作为附加一致性检查。
- `demo/demo_app.py` 在导入 config 前清空真实 IMAP 凭据与 `EMBEDDING_*`，禁用向量能力并使用演示 `MAIL_DB_PATH`，同时把 `CAREERFLOW_ASSISTANT_DB`、`CAREERFLOW_RESUME_DB`、`CAREERFLOW_TRUSTED_JOBS_FILE`、`CAREERFLOW_SETTINGS_FILE`、`CAREERFLOW_WORKFLOW_CHECKPOINT_FILE` 指向演示运行目录，把工作目录、SQLite 检查点、对话历史都放到演示目录，把 `CHAT_*` 留给合成 PDF 的真实模型提取。**不要直接用 `streamlit run app.py` 充当演示**，否则会按本机真实配置使用数据库/邮箱/向量库。
- **OfferDao 与 Job Radar 在演示启动器里不再被清空**：它们按本机 `.env`/进程环境照常启用，`岗位搜索` 页与对话的 `search_jobs` 可在已配置时正常使用（Job Radar 只读本地快照，OfferDao 官方 API）。它们返回的是**真实来源岗位**，页面按来源标识，和下列合成手动岗位严格区分；未配置时如实显示 unavailable，不影响合成主线。演示不会自动查询或更新这些外部来源。
- **5 条合成手动岗位**在每次新演示会话启动时预载到当前会话的 `manual_job_store`（数据模型与 `导入岗位` 页确认后的 `ConfirmedImportJob`/`JobDraft` 相同，来源 `manual`，不写数据库、不调用模型）：公司名、原始 JD 文本和有效期说明均带「合成演示 / 虚构 / 非真实招聘」标记，岗位日期按演示当天相对生成。它们与真实 OfferDao/Job Radar 结果不是同一来源；用户在本会话删掉后不会被自动补回。
- 合成简历为 `demo/assets/synthetic_resume_a.pdf`（姓名、学校、联系方式均为虚构）。邮件、事件、日程与岗位样例的提示都明确标记合成；预置事件/岗位是合成样例，不是真实模型识别或真实招聘数据。所有投递、招聘方回复、日程规划仍为本地模拟，不真实投递、不发真实邮件。

### 复现“简历 → 岗位匹配 → 材料生成 → 审批 → 模拟投递”主线

1. **简历**：`简历管理` → 默认“上传 PDF” → 选择 `demo/assets/synthetic_resume_a.pdf` → “读取并检查” → 勾选“我已知悉并同意将清洗后的简历文本发送至外部模型” → “发送至模型并生成待确认画像” → 核对后勾选确认 → “保存并确认画像”。（若模型改写了意向岗位/城市，请以合成 PDF 原文为准修正为逐字 `AI 应用开发实习生` 与 `杭州、上海`；hard_pass 只代表硬条件判断，仍会保留 UNKNOWN 待确认项。）
2. **合成岗位**：`导入岗位` 页应显示“当前会话已有 5 条已确认手动岗位”。它们是手动岗位格式，不是搜索 Provider 返回，也没有新增适配器：

   | 岗位身份（`manual:<UUID>`） | 场景 | 确定性匹配预期 |
   |---|---|---|
   | `manual:b52c24fb-5e13-55fd-afe0-50486fe6771b` | 青禾合成科技·AI 应用开发实习生·杭州 | **hard_pass=true**；城市/岗位偏好无差异；学历、届次、招聘类型为 UNKNOWN 待确认；截止日期 PASS |
   | `manual:c61f32be-8f40-5fa7-818e-4dec557bbbe2` | 星河合成数据·同标题岗位·成都 | **hard_pass=true**；只有城市偏好不符（成都不在杭州/上海） |
   | `manual:6778f063-d2c2-5f25-b6be-7c3f3d693d9c` | 云帆合成软件·同标题岗位·截止日期为演示当天前一天 | **hard_pass=false**；`deadline` 硬条件 **FAIL**，不是偏好差异 |
   | `manual:429a3ae1-68f8-5bb7-b9c2-4b21c82054ac` | 晨雾合成信息·同标题岗位·未注明招聘类型/截止日期，要求硕士/2029 届 | **hard_pass=true**；`degree`/`grad_year` 为 **UNKNOWN** 待确认，不伪造 PASS/FAIL |
   | `manual:230712d1-d510-598c-8093-683f51c85819` | 星桥合成科技·AI 应用开发实习生（后端方向）·上海 | **hard_pass=true**；仅岗位名称字面不完全匹配（`target_role` 偏好不符） |

3. **岗位匹配（现有对话 Agent）**：`对话` → “新建对话” → 勾选侧边栏“允许工具使用当前已确认画像（岗位匹配与 AI 匹配解释）” → 发送例如：

   ```text
   请调用 match_jobs 工具，对当前会话中以下手动岗位做确定性匹配并汇报 hard_pass、各项 criteria 与偏好差异；不要调用 search_jobs 重新联网搜索：
   manual:b52c24fb-5e13-55fd-afe0-50486fe6771b
   manual:c61f32be-8f40-5fa7-818e-4dec557bbbe2
   manual:6778f063-d2c2-5f25-b6be-7c3f3d693d9c
   manual:429a3ae1-68f8-5bb7-b9c2-4b21c82054ac
   manual:230712d1-d510-598c-8093-683f51c85819
   ```

   预期 4 个 `hard_pass=true`、1 个 `false`（云帆·deadline）；偏好差异与 UNKNOWN 如上表。需要 AI 解释时可在同一对话对某一通过硬条件的 identity 再调用 `explain_job_match`（会调用已配置的聊天模型，不改变判定）。实现上只是 `app.py` 把当前会话已确认的手动岗位同步进既有 `ToolSessionStore`；`MatchingService`/硬条件规则没有改动。
4. **投递草稿**：`投递记录` → “选择岗位（来自导入岗位库或搜索结果）”选择“AI 应用开发实习生 @ 青禾合成科技有限公司” → “创建投递记录（本地模拟）”，得到一条 `draft`（仅本地记录）。
5. **材料生成与确认**：`求职材料` → 选择已确认简历、上述目标岗位、材料类型（如“求职信”）→ 先有该岗位的投递记录，才可勾选“我明确授权将当前会话已确认简历与所选岗位内容发送给外部模型，用于生成本次材料草稿” → “生成材料草稿” → 阅读事实依据与无依据断言；若有断言警告，先修改正文并“保存修改并重新核验” → 逐条核对后勾选“我已逐条核对材料正文与事实依据，确认生成不可变快照” → “确认材料并生成快照”。
6. **审批与模拟投递**：回到 `投递记录`，在该草稿上显式选择“选择已确认材料（不会默认选择最新材料）”→ “发起模拟投递审批”，先在等待状态下核对尚未产生回执 → “批准并模拟提交”。页面/记录显示 `submitted` 与回执 `channel=simulated`（仅本地模拟，不访问招聘平台、不发送邮件）。也可在 `对话` 中要求调用 `generate_material`（只生成草稿，不持久化/不确认），与本条的页面材料确认区分开。
7. **真实来源搜索（可选）**：本地 `.env` 配好 `JOBRADAR_HOME` / `OFFERDAO_API_KEY` 后，`岗位搜索` 可同时查询双源（真实岗位）；在 `对话` 也可让 Agent 先 `search_jobs` 再 `match_jobs` 返回结果。这些是真实来源数据，来源标识和合成手动岗位不同，不能当作合成结果。

演示只读取 `p6a_demo_seed_meta` 与本地合成文件做启动校验，不用真实邮箱/模型凭据重跑外部验收。其他真实投递、OCR、P6-B 等范围限制见 [P6-A 阶段说明](docs/P6-A.md)。

## 业务数据持久化（A2/A3/A4/I2）

Streamlit 左侧导航新增「求职材料」「投递记录」两个页面（本地模拟投递，不真实投递、不发送邮件）。两个页面与 FastAPI 共用 `career/business_services.py` 的业务服务装配；默认使用内存仓储，可在 `.env` 或进程环境变量中切换到已有 MySQL 配置：

```dotenv
CAREERFLOW_STORAGE_BACKEND=mysql
CAREERFLOW_MYSQL_HOST=127.0.0.1
CAREERFLOW_MYSQL_PORT=3306
CAREERFLOW_MYSQL_USER=root
CAREERFLOW_MYSQL_PASSWORD=
CAREERFLOW_MYSQL_DATABASE=careerflow
```

- 默认 `CAREERFLOW_STORAGE_BACKEND=memory`：同一 Streamlit 浏览器会话（页面切换/普通重跑）或同一 FastAPI 应用内共享；**不同进程/不同 Streamlit 会话不共享，重启即丢**。
- `mysql`：Streamlit 与 FastAPI 使用同一配置和同一套 MySQL 仓储；要求 MySQL 8.0+。应用启动与页面重跑**不执行 DDL、不清空数据**；连接或查询失败明确报错（FastAPI 映射 503 `repository_unavailable`），不会降级到内存/Mock。

  **全新空库**（先建库，再按依赖顺序执行全部幂等脚本）：

  ```powershell
  mysql --default-character-set=utf8mb4 --host=127.0.0.1 --port=3306 --user=root --password -e "CREATE DATABASE IF NOT EXISTS careerflow CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"
  foreach ($file in 'schema.sql','approval_schema.sql','planning_schema.sql','feedback_schema.sql','course_schema.sql') {
    Get-Content "career/db/$file" -Raw -Encoding UTF8 | mysql --default-character-set=utf8mb4 --host=127.0.0.1 --port=3306 --user=root --password --database=careerflow
    if ($LASTEXITCODE -ne 0) { throw "schema failed: $file" }
  }
  ```

  **已有业务库升级到 P6-C6**（只新增 `course_drafts`、`course_tables`、`course_table_schedules`；只读建表，不删除、不清空既有数据，可重复执行；要求既有 `schedules` / `planning_schema.sql` 已存在）：

  ```powershell
  Get-Content career/db/course_schema.sql -Raw -Encoding UTF8 | mysql --default-character-set=utf8mb4 --host=127.0.0.1 --port=3306 --user=root --password --database=careerflow
  if ($LASTEXITCODE -ne 0) { throw 'course_schema.sql failed' }
  ```
- MySQL 只共享投递/材料/收藏业务记录，**不共享 `ToolSessionStore` 的可信简历/岗位上下文**；独立 FastAPI 进程没有可信上下文时，材料生成仍明确返回 409 `trusted_material_context_missing`。密码不要提交到仓库，仅放在未提交的 `.env` 或环境变量中。
- L4-C 起，投递页的 `draft → submitted` 改为正式模拟投递审批：必须选择该投递下已人工确认的材料并显式批准，批准后仅由本地事务把状态改为 `submitted` 并写入模拟回执；不访问真实招聘平台、不发送邮件。普通 FastAPI 状态入口不能直接完成 draft→submitted（409 `application_approval_required`），其他合法状态推进保持原行为。已有业务回执时以回执为准——即使 SQLite 检查点落后、缺失或仍停留在旧审批等待状态，也不会重新审批或重复提交；无法正常同步的检查点会明确显示异常。详见 [L4-C 阶段说明](docs/P3-03-L4-C.md)。
- L5-C 起，`CAREERFLOW_STORAGE_BACKEND=mysql` 时日程页、Agent 日程工具与日程规划工作流统一使用同一个 `MySQLScheduleRepository`（保留 UTC 时刻与原始时区表示，失败不降级）；规划任务、来源邮件关联、已核对回复消费记录与最终登记记录持久化到 MySQL，正式规划工作流使用 `planning:{task_id}` 的 SQLite 检查点，可在重启后从规划页已有任务列表继续。回复事件唯一约束防止重复消费；最终登记在日程写锁事务内重新检查冲突并幂等写入；邮件直接登记与规划创建/来源绑定共用 `schedule_write_locks` 行锁互斥（事务内先锁再检查）。`memory` 模式仍可离线使用，仅当前会话有效。详见 [L5-C 阶段说明](docs/P5-L5C.md)。
- 详细装配结构、边界与验收结果见 [I2 阶段说明](docs/I2.md)。

## 求职反馈、复盘与提醒（P6-B）

导航新增「求职复盘」一页；「投递记录」页新增状态历史、反馈补录与只读待办提醒。四条能力都不新增存储引擎、不新增工作流、不新增后台任务，也不自动执行任何业务动作。设计与测试见 [P6-B 阶段说明](docs/P6-B.md)。

- **记录反馈**：在投递卡片里选“反馈来源”（招聘方反馈 / 自我复盘 / 不确定）、可选关联状态、填写正文后保存。**不改变投递状态**，终态记录同样可以补录真实反馈；正文为空会被拒绝，不需要编造原因。反馈与状态变化会合成一条只读时间线。
- **AI 复盘**：在「求职复盘」页多选投递记录，勾选“允许把所选投递记录、反馈与当前已确认简历发送给外部模型”后才可点击。未授权时服务层直接拒绝，**不会创建模型客户端**。结果分四段展示：由程序计算的客观统计、**有依据的发现（事实）**、**尚未证实的可能原因（假设）**、需要补充的信息；引用对不上的发现会被剔除并说明原因，**一旦发生剔除，模型原始总结即弃用、改由程序重建**。多条投递的证据用带投递 ID 的唯一标识，不会互相覆盖；只有“页面手动推进”“审批通过”这类系统流程日志时返回“数据不足”，不调用模型。复盘不修改投递、反馈、简历或偏好。
- **搜索建议预填**：复盘给出的关键词/城市/招聘类型建议可以只采纳其中一部分并手动编辑，采纳后**只预填岗位搜索表单**，不发起查询、不消耗 OfferDao 额度、不写入长期偏好；需要你自己在「岗位搜索」页点“搜索”。预填参数只消费一次，后续操作不会覆盖你的修改。
- **待办提醒（只读）**：投递记录页顶部汇总未来 24 小时内的面试与笔试、等待你人工审批的模拟投递、等待你确认的日程规划、等待招聘方回复的规划任务、需要人工介入的规划任务。每次渲染即时读取现有业务状态，不写库、不轮询、不发通知、不调用模型；某类数据源不可读时显示“数据源不可用 + 原因”，**不会显示成“没有待办”**。规划类提醒优先使用当前方案的目标时段；审批与规划各最多扫描 50 条，命中上限会提示“列表可能不完整”，部分任务读取失败时同时展示已读到的条目和不可用警告。

MySQL 模式需要额外执行 `career/db/feedback_schema.sql`（只新增 `application_feedback` 表，不改已有表）；合成演示环境的建表清单已包含 `feedback_schema.sql` 与 P6-C6 的 `course_schema.sql`。已有业务库升级命令见上文「业务数据持久化」节。

## 启用向量能力

补全三项 EMBEDDING 参数，停止现有进程后执行 `uv run python main.py --index`，再启动一个入口。更换嵌入模型时使用新的索引目录。知识库读取 data/knowledge 下的 UTF-8 TXT 和文本 PDF，重建会更新同名片段并移除已删除的来源。仅放可共享的合成资料。没有 OCR。

1. 问“请查资料，青禾实验室每周至少到岗几天？”并核对 demo.txt。工具执行依赖模型支持 Tool Calling。
2. 说“请记住我偏好成都实习”，新建会话，问“请查询之前保存的城市偏好”。
3. 观察命令行工具日志。向量召回只代表相似，不能保证相关性。

## 读代码

- main.py 和 app.py 共用 agent/react_agent.py 的 ask。由 invoke 等待最终输出，去掉原先拼接状态快照和模拟逐字显示的做法。
- config.py 替代原 YAML 加载器和 settings.py。model/factory.py 按需创建两个模型。
- agent/middleware.py 观察模型与工具。原客服报告分支、CSV 和随机工具已移出。
- memory/conversation.py 按用户及会话读取 JSONL，每行一轮。memory/semantic.py 绑定当前用户的两个记忆工具。rag/vector_store.py 与 rag/rag_service.py 管理另一个集合。
- 本地记录位于 .runtime，未加密。请求可能把输入、历史及检索片段交给配置的模型服务。仅用脱敏样例，不提交 .env、私人文档或运行数据。旧入口（Streamlit 对话 / CLI）的历史按每轮授权上下文标记回放：授权撤销或变更后旧轮次不再发送给模型，升级前无标记的历史也不会再外发；需要复查历史时仍在本地界面展示。

学习阶段及验收见 [AGENT_LEARNING_ROADMAP.md](AGENT_LEARNING_ROADMAP.md)。

## 简历管理（P2-01）

启动 `uv run streamlit run app.py --server.address 127.0.0.1`，在左侧导航选择“简历管理”。支持文本型 PDF（最大 5 MB、20 页）和粘贴纯文本；不包含 OCR。流程、模块职责、扩展方式和真实/模拟测试说明见 [P2-01 开发与使用说明](docs/P2-01.md)。简历、草稿和确认快照只保存在当前 Streamlit 会话中，关闭或重启会话后不恢复，不会写入聊天历史或 Chroma。

## 真实岗位数据源预研（P2-02-A）

[P2-02-A 技术预研报告](docs/P2-02-A.md) 记录 OfferDao、Job Radar 与 JobHunter 的实际接口测试、样本限制、接入方式和临时环境；OfferDao 已于 2026-12-16 用人工提供的个人 Key 补测。脱敏结果与测试脚本见 `docs/evidence/P2-02-A/`。该阶段只做预研，尚未接入正式业务或新增依赖。

## 统一岗位模型与数据源接口（P2-02-B）

[P2-02-B 阶段说明](docs/P2-02-B.md) 定义了 `career/jobs/` 中可供后续适配器共用的 Pydantic `Job`、`JobQuery`、四态 `JobSearchResult` 和抽象 `JobProvider.search`。字段依据、Job Radar / OfferDao 到统一模型的映射方案、新增第三个来源的方法与离线合成测试见该说明。本阶段未实现真实数据源 Provider、网络查询、快照读取、页面、Agent 工具或 P2-02-C。

## Job Radar 本地快照接入（P2-02-C1）

已实现实读本地快照的 `JobRadarProvider`（固定依赖 `jobsearchradar==3.0.0`，使用官方查询层与 `get_job`）。在 `.env` 配置已存在的 `JOBRADAR_HOME` 数据根目录后，用 `from career.jobs import JobQuery, JobRadarProvider; result = JobRadarProvider().search(JobQuery(keyword="AI Agent", recruit_types=["intern"], limit=5))` 即可离线查询；搜索不会自动下载或更新快照。字段/参数映射、真实快照验收结果、限制和可直接执行的本地查询命令见 [P2-02-C1 阶段说明](docs/P2-02-C1.md)。本阶段未接入 OfferDao、JobService、Streamlit 岗位页或 Agent 工具，不进入 P2-02-C2。

## OfferDao 官方 REST API 接入（P2-02-C2）

已新增 `OfferDaoProvider`，使用 httpx 访问官方 `GET https://offerdao.ai/api/v1/postings/search`。在本机 `.env` 设置 `OFFERDAO_API_KEY`（个人 Key，留空表示未配置，不发送请求）后，可用 `from career.jobs import JobQuery, OfferDaoProvider; result = OfferDaoProvider().search(JobQuery(keyword="AI Agent", recruit_types=["intern"], limit=5))` 查询。Provider 按关键词读取候选，在本地展开多岗位 `positions`、用子岗位自己的类型/标题/职责和要求做筛选分页，限制单次请求次数和读取范围，未配置 Key 时返回 `unavailable`。映射、额度、异常四态、离线测试与少量真实验收结果见 [P2-02-C2 阶段说明](docs/P2-02-C2.md)。未接入聚合服务、岗位页面、Agent 或 P2-02-D；不提交真实 Key 或完整原始招聘数据。

## 双数据源岗位搜索与页面（P2-02-D，已合并 P2-02-G）

启动 `uv run streamlit run app.py --server.address 127.0.0.1`，在左侧导航选择“岗位搜索”。先在本机 `.env` 配置已存在快照的 `JOBRADAR_HOME`，如需同时查 OfferDao 再配有效个人 `OFFERDAO_API_KEY`（未配置不影响 Job Radar）。页面默认同时选择两个来源、默认实习，支持关键词、单/多/不限城市、类型、每源返回数量与来源独立翻页；每源独立应用数量限制（如每源 20 条、两源最多 40 条，不是全市场岗位数）。只有提交“搜索”或点击某来源翻页才会重新查询，展开职责/要求、修改未提交条件与普通 rerun 只读会话中保存的 `JobSearchResult`。展示每条岗位的来源、类型、日期、状态/时效、原文职责/要求及经校验的来源/详情/投放入口；缺失字段与状态不推断。`JobService` 负责双源并行与异常隔离，不做跨来源去重或全局排序。Job Radar 查询层会对**同源、完整职责/要求与招聘条件都相同**的不同原始 ID 记录做保守去重并正确分页，保留先遇到的原始身份和来源链接，不折叠相似但不同的岗位（详见 [P2-02-D 同源去重修复](docs/P2-02-D.md#10-同源岗位去重修复2026-12-16)）。启动步骤、隔离与额度行为、合成测试、真实页面验收及限制见 [P2-02-D 阶段说明](docs/P2-02-D.md)。原 P2-02-G 必要的聚合/异常隔离/综合测试已并入本阶段，未接入 Agent 或大模型岗位匹配，不进入 P2-02-E。

## Job Radar 快照更新与定时调度（P2-02-E）

在既有 `JOBRADAR_HOME` 和 `jobsearchradar==3.0.0` 之上新增独立的更新服务、APScheduler 每日调度入口、手动命令和页面只读状态。默认**北京时间每天 06:00**；调度进程只在你显式运行 `uv run python -m career.jobs.snapshot_schedule` 时生效，不随 Streamlit 启动，不会因打开页面而检查远端或下载。`.env` 可用 `JOBRADAR_UPDATE_HOUR` / `JOBRADAR_UPDATE_MINUTE` / `JOBRADAR_UPDATE_MISFIRE_GRACE_SECONDS` 调整，时区固定 Asia/Shanghai。手动运行一次用 `uv run python -m career.jobs.snapshot_schedule --run-now` 或 `uv run python -m career.jobs.snapshot_update`，只读状态用 `--status`，只检查远端版本用 `uv run python -m career.jobs.snapshot_update --check`（不下载、不写状态）。更新服务先比较官方已验证发布摘要，只有无可信匹配时才调用官方更新；下载/解压/数据库校验/暂存/原子激活/读租约/官方更新锁由官方实现，本服务在官方 activate 前独立复核三个库、成功后记录实际活动版本和来源数据截至时间到数据根下的本地 JSON，失败保留原活动快照。搜索页顶部显示当前数据截至（UTC）、活动版本和最近更新 `success/no_update/failed`；此区域和普通 rerun 只读本地。真实版本检查已取得远端发布；首轮直连官方 GitHub 超时、且默认入口的关键字参数集成缺陷已修复，随后在用户指定的本机 Clash 代理链路完成一次真实官方下载、校验与激活。当前真实活动版本为 `476d6798e6d74494afc361677a567f1d`，来源数据截至 `2026-12-15T15:40:31Z`；只读 `--check` 返回无需更新，旧查询 ID 在真实新快照中仍可用。代理仅验收时的临时进程环境，不写入配置，普通搜索无需代理；详情及失败/修复过程见 [P2-02-E 阶段说明](docs/P2-02-E.md)。本阶段不进入 P2-02-F，不实现 OfferDao 本地同步、招聘邮件或 Agent 匹配。

## 手动导入 JD 与结构化岗位（P2-02-F）

启动 `uv run streamlit run app.py --server.address 127.0.0.1`，在左侧导航选择 **导入岗位**。仅支持粘贴 JD 文本（上限 30,000 字符，不做网页抓取、PDF/OCR 或附件上传）；可先选填岗位名称、公司、招聘来源和原始链接。在预览清洗后原文并**明确勾选同意**前不会把内容发给模型；同意后才用现有 `get_chat_model()` 和 `with_structured_output(JobExtraction)` 提取一次。岗位专用提示词把 JD 仅作为数据；逐字段检查模型给出的原文证据，无证据的字段清空并显示问题供核对（证据存在不等于招聘事实必然正确）。用户可修正城市、类型、学历、届次、日期、职责/要求等字段，但只有勾选确认后“确认生成手动岗位”才创建统一 `Job`：`source="manual"`、本地 UUID、`observed_at=None`、`freshness/status=unknown`，经校验的原始链接仅作为 `source_url`，永远不会自动成为 `detail_url` 或 `apply_url`。修改已确认草稿会使确认失效，必须重新确认。已确认岗位存放在当前浏览器会话的 `ManualJobStore`，支持查看、删除及下一阶段通过 `store.jobs` 读取，不持久化、不进入搜索 Provider/Agent，也不实现岗位匹配、自动投递或 P2-03。`JOBRADAR_UPDATE_MISFIRE_GRACE_SECONDS` 现按 APScheduler 约束必须为 1–86400 正整数（0 不合法）。独立提示词、模块职责、离线/真实模型与真实页面验收、证据校验、已知限制见 [P2-02-F 阶段说明](docs/P2-02-F.md)。

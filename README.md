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

## 合成演示环境（P6-A）

面向演示/验收的隔离环境：初始化独立 MySQL 演示库、独立运行目录与合成数据（6 封合成邮件 + 6 条预置事件、2 条合成固定课程、1 份合成 PDF 简历）。不依赖 L6 临时文件、个人绝对路径或真实快照岗位 ID；不清空既有数据库，也不读取真实邮箱/真实向量库。设计、验收结果与未完成事项见 [P6-A 阶段说明](docs/P6-A.md)。

在仓库根目录的**同一个 PowerShell 窗口**执行以下步骤（MySQL 8.0+；账号需能创建新库，或已有空演示库；演示库名必须 `demo_` 开头或 `_demo` 结尾，不要使用真实业务库名）：

```powershell
$env:CAREERFLOW_MYSQL_HOST = '127.0.0.1'
$env:CAREERFLOW_MYSQL_PORT = '3306'
$env:CAREERFLOW_MYSQL_USER = '<你的账号>'
$env:CAREERFLOW_MYSQL_PASSWORD = '<你的密码>'
$env:CAREERFLOW_MYSQL_DATABASE = 'careerflow_demo'
uv run python -m career.demo_seed init
uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531 --server.headless true
```

- `init` 只在新的/空的演示库或本工具标记（`p6a_demo_seed_meta`）的演示库中建表并写入；已存在且非空但没有该标记的库会被拒绝。`--reset-demo` 只重建本工具标记的演示库和 `.runtime/demo/<database>/` 运行目录，并按当天（Asia/Shanghai）重新生成日程与邮件日期；刷新日期时再运行 `uv run python -m career.demo_seed init --reset-demo`。
- 每个演示库对应独立运行目录 `.runtime/demo/<database>/`（`mail.db`、`seed.json`、`synthetic_resume.pdf`、`run/`，全部被 Git 忽略）。示例端口 8531 便于与真实运行区分。
- `demo/demo_app.py` 是演示启动器：在导入 config 前清空真实 IMAP、`EMBEDDING_*`、`JOBRADAR_HOME`、`OFFERDAO_API_KEY`，使用演示 `MAIL_DB_PATH`，禁用真实岗位源与向量能力，并把工作目录、SQLite 检查点、对话历史都放到演示目录；`CHAT_*` 仍取 `.env`，用于演示里的真实模型提取（合成 PDF 等）。**不要直接用 `streamlit run app.py` 充当演示**，否则会按本机真实配置使用数据库/邮箱/向量库。
- 演示用合成简历为 `demo/assets/synthetic_resume_a.pdf`（姓名、学校、联系方式均为虚构）。邮件主题、正文、事件提示、日程标题都明确标记合成；预置事件是合成样例，不是真实模型识别历史。所有投递、招聘方回复、日程规划仍为本地模拟，不真实投递、不发真实邮件。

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
- `mysql`：Streamlit 与 FastAPI 使用同一配置（环境变量优先于 `config.py` 读取的项目 `.env`）和同一套 A2 MySQL Repository/表结构。首次部署须先创建数据库并手工依次执行 `career/db/schema.sql`、`career/db/approval_schema.sql`（L4-C 两张审批表）、`career/db/planning_schema.sql`（L5-C 日程/规划任务/回复消费/登记记录等表）；脚本可重复执行且不清空数据，不修改已有表；MySQL 8.0+）。应用启动与页面重跑不会执行 DDL，也不会清空已有数据。连接或查询失败会明确报错（FastAPI 映射 503 `repository_unavailable`），不会悄悄降级到内存数据。
- MySQL 只共享投递/材料/收藏业务记录，**不共享 `ToolSessionStore` 的可信简历/岗位上下文**；独立 FastAPI 进程没有可信上下文时，材料生成仍明确返回 409 `trusted_material_context_missing`。密码不要提交到仓库，仅放在未提交的 `.env` 或环境变量中。
- L4-C 起，投递页的 `draft → submitted` 改为正式模拟投递审批：必须选择该投递下已人工确认的材料并显式批准，批准后仅由本地事务把状态改为 `submitted` 并写入模拟回执；不访问真实招聘平台、不发送邮件。普通 FastAPI 状态入口不能直接完成 draft→submitted（409 `application_approval_required`），其他合法状态推进保持原行为。已有业务回执时以回执为准——即使 SQLite 检查点落后、缺失或仍停留在旧审批等待状态，也不会重新审批或重复提交；无法正常同步的检查点会明确显示异常。详见 [L4-C 阶段说明](docs/P3-03-L4-C.md)。
- L5-C 起，`CAREERFLOW_STORAGE_BACKEND=mysql` 时日程页、Agent 日程工具与日程规划工作流统一使用同一个 `MySQLScheduleRepository`（保留 UTC 时刻与原始时区表示，失败不降级）；规划任务、来源邮件关联、已核对回复消费记录与最终登记记录持久化到 MySQL，正式规划工作流使用 `planning:{task_id}` 的 SQLite 检查点，可在重启后从规划页已有任务列表继续。回复事件唯一约束防止重复消费；最终登记在日程写锁事务内重新检查冲突并幂等写入；邮件直接登记与规划创建/来源绑定共用 `schedule_write_locks` 行锁互斥（事务内先锁再检查）。`memory` 模式仍可离线使用，仅当前会话有效。详见 [L5-C 阶段说明](docs/P5-L5C.md)。
- 详细装配结构、边界与验收结果见 [I2 阶段说明](docs/I2.md)。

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
- 本地记录位于 .runtime，未加密。请求可能把输入、历史及检索片段交给配置的模型服务。仅用脱敏样例，不提交 .env、私人文档或运行数据。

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

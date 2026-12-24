# 开发与运行指南

## 1. 环境与配置

- Python ≥ 3.12（项目使用 `uv` 锁定依赖；也可使用已有虚拟环境 `.venv/Scripts/python.exe`）。
- Node.js + npm（`frontend/`）。
- 可选 MySQL 8.0+（仅 `CAREERFLOW_STORAGE_BACKEND=mysql` 或 MySQL 集成测试需要）。

复制 `.env.example` 为 `.env`（未提交）后按需填写。配置优先级：显式初始化参数 > 系统设置页持久化文件 > 环境变量 > `.env` > 默认值。

常用环境变量：

| 变量 | 作用 | 默认 |
|---|---|---|
| `CHAT_API_KEY` / `CHAT_BASE_URL` / `CHAT_MODEL_NAME` | OpenAI 兼容聊天模型（需支持 Tool Calling） | 空；未配置时模型相关操作明确报错 |
| `EMBEDDING_API_KEY` / `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL_NAME` | RAG 与偏好向量；三项须同时填写或同时留空 | 全空，禁用向量能力 |
| `LONG_TERM_MEMORY_ENABLED` | 长期偏好记忆总开关 | `true` |
| `JOBRADAR_HOME` | Job Radar 本地快照根目录（只读现有快照，不自动下载） | 空 |
| `JOBRADAR_UPDATE_HOUR` / `JOBRADAR_UPDATE_MINUTE` / `JOBRADAR_UPDATE_MISFIRE_GRACE_SECONDS` | 独立快照调度进程的执行时间（北京时间）与误点容忍 | `6` / `0` / `300` |
| `OFFERDAO_API_KEY` | OfferDao 官方 REST API 个人 Key | 空（不发送请求） |
| `CAREERFLOW_STORAGE_BACKEND` | 业务仓储：`memory` 或 `mysql` | `memory` |
| `CAREERFLOW_MYSQL_HOST/PORT/USER/PASSWORD/DATABASE` | MySQL 连接（账号需有建库/建表权限仅限初始化时） | `127.0.0.1` / `3306` / `root` / 空 / `careerflow` |
| `CAREERFLOW_ASSISTANT_DB` | 助手会话/消息/授权 SQLite | `.runtime/assistant.db` |
| `CAREERFLOW_RESUME_DB` | 简历草稿/快照/PDF SQLite | `.runtime/resume.db` |
| `CAREERFLOW_TRUSTED_JOBS_FILE` | 可信岗位登记文件 | `.runtime/job_exploration_trusted_jobs.json` |
| `CAREERFLOW_WORKFLOW_CHECKPOINT_FILE` | 审批/规划检查点 SQLite | `.runtime/workflows/checkpoint.db` |
| `CAREERFLOW_SETTINGS_FILE` | 设置中心持久化文件 | `.runtime/settings.json` |
| `CAREERFLOW_HOST_TOKEN` | 受信任宿主访问 `/trusted-resume`、`/trusted-jobs` 的令牌；未配置即 403 | 空 |
| `CAREERFLOW_MAIL_DB` 等 | 邮件同步 SQLite 路径（见 `career/mail/settings.py`） | `.runtime/` 下 |
| `VITE_*_MODE` | 前端各页 `real` / `mock`；未设置继承 `VITE_ASSISTANT_MODE` | `real` |

> 不要提交 `.env`、真实简历、真实邮件、真实岗位原始响应、API Key 或 `.runtime/`。

## 2. 启动

```powershell
uv sync --locked

# 1) 后端 API（default memory）
uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000

# 2) 前端真实模式（Vite /api 代理到 127.0.0.1:8000）
cd frontend
npm install
npm run dev

# 3) 前端 Mock 演示模式（显式 .env.mock，不请求 /api、不调用外部模型）
npm run dev:mock

# 4) 保留的 Streamlit 入口与 CLI
uv run streamlit run app.py --server.address 127.0.0.1
uv run python main.py --session demo
uv run python -m career.mail --help
uv run python -m career.workflows.cli --help
uv run python -m career.jobs.snapshot_schedule --status
```

- 真实模式接口失败只显示错误，不会降级到 Mock；Mock 模式只用合成数据并显示“演示模式”。
- 仅绑定 `127.0.0.1` 使用；项目无多用户鉴权，会话 ID 不是身份认证。

### 合成演示环境

`career.demo_seed` + `demo/demo_app.py` 使用独立演示库、独立运行目录和全合成数据（合成简历 PDF、邮件、事件、课程、手动岗位），启动前校验 MySQL 中演示标记、归属与版本；演示库名必须 `demo_` 开头或 `_demo` 结尾。

```powershell
$env:CAREERFLOW_MYSQL_HOST = '127.0.0.1'
$env:CAREERFLOW_MYSQL_PORT = '3306'
$env:CAREERFLOW_MYSQL_USER = '<账号>'
$env:CAREERFLOW_MYSQL_PASSWORD = '<密码>'
$env:CAREERFLOW_MYSQL_DATABASE = 'careerflow_demo'
uv run python -m career.demo_seed init
uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531 --server.headless true
```

`--reset-demo` 只重建本工具标记的演示库和 `.runtime/demo/<database>/`，不要直接拿 `streamlit run app.py` 充当演示。

## 3. MySQL 初始化与升级

应用启动/页面重跑不执行 DDL、不清空数据；MySQL 失败明确报错（API 返回 503）不降级。全新空库按依赖顺序执行幂等脚本：

```powershell
mysql --default-character-set=utf8mb4 --host=127.0.0.1 --port=3306 --user=root --password -e "CREATE DATABASE IF NOT EXISTS careerflow CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"
foreach ($file in 'schema.sql','approval_schema.sql','planning_schema.sql','feedback_schema.sql','course_schema.sql') {
  Get-Content "career/db/$file" -Raw -Encoding UTF8 | mysql --default-character-set=utf8mb4 --host=127.0.0.1 --port=3306 --user=root --password --database=careerflow
  if ($LASTEXITCODE -ne 0) { throw "schema failed: $file" }
}
```

已有库升级只执行缺失的幂等脚本（例如 `course_schema.sql` / `feedback_schema.sql` / `planning_schema.sql`），不删除、不清空既有数据。脚本位于 `career/db/`。

## 4. 测试

### 4.1 离线后端全量

```bash
CAREERFLOW_STORAGE_BACKEND=memory .venv/Scripts/python.exe -m unittest discover -s tests -q
# 或：uv run python -m unittest discover -s tests -q
```

真实模型、真实邮箱、MySQL 外部开关用例默认跳过；不得删除或弱化既有测试；新增代码使用合成数据与 Fake 替身。

### 4.2 MySQL 集成测试

只允许以 `_test` 结尾的隔离库，禁止操作正式业务库；测试前准备对应账号与权限，按需先建库或由测试套件建表。

```bash
export CAREERFLOW_MYSQL_HOST=127.0.0.1
export CAREERFLOW_MYSQL_USER=root
export CAREERFLOW_MYSQL_PASSWORD=
export CAREERFLOW_MYSQL_DATABASE=careerflow_c2_test
.venv/Scripts/python.exe -m unittest \
  tests.test_db_mysql tests.test_application_management_mysql tests.test_job_exploration_mysql \
  tests.test_course_import_mysql tests.test_p6c7_review_mysql tests.test_p6c8_dashboard_mysql \
  tests.test_settings_mysql -q
```

### 4.3 前端检查

```bash
cd frontend
npm run typecheck
npm run build
npm run build:mock
```

真实与 Mock 构建产物均不得包含宿主令牌；Mock 构建不得回退请求 `/api`。

### 4.4 Web 主线验收脚本

`scripts/acceptance/a2_web_mainline_acceptance.mjs` 自动启动隔离后端（`scripts/acceptance/web_acceptance_server.py`）与 Vite 真实模式前端，在隔离运行目录用受控替身走通：

简历人工确认 → 手动导入可信岗位 → 投递草稿 → 真实接口失败分支 → 材料授权生成 → 编辑重核验 → 双窗口 409 冲突保留文本/重载成功与失败 → 断言分支 → 人工确认 → 显式选材 → 审批拒绝无回执 → 批准一次 `channel=simulated` 回执 → 刷新/重启幂等 → 简历版本切换与历史快照保护。

```bash
# memory 模式（推荐默认）
node scripts/acceptance/a2_web_mainline_acceptance.mjs --backend memory

# 隔离 MySQL 模式（数据库名必须以 _test 结尾，会先重置该测试库）
CAREERFLOW_MYSQL_HOST=127.0.0.1 CAREERFLOW_MYSQL_USER=root CAREERFLOW_MYSQL_PASSWORD= \
CAREERFLOW_MYSQL_DATABASE=careerflow_a2_web_test \
node scripts/acceptance/a2_web_mainline_acceptance.mjs --backend mysql --reset-mysql
```

脚本不调用付费模型/真实外部服务；运行时目录与截图默认写入 `.runtime/`（已忽略），可用 `--runtime-dir` / `--screenshots` 指定。验收时还需检查七个核心页面（工作台、助手、简历、岗位探索、投递管理、智能日程、求职复盘）的关键链路与错误/截断提示，详见 [ACCEPTANCE.md](ACCEPTANCE.md)。

## 5. 协作与代码规范

- **分层与边界**：页面只做 UI，Router 只做参数与异常映射，业务规则在 Service，SQL 只在 Repository，外部协议在 Provider/Adapter；Service 不依赖 Streamlit。
- **不擅自改公共契约**：统一模型 `career/schemas.py`、`career/jobs/models.py`、公共 API DTO、数据库 schema、冻结层及新依赖须先提方案获批。
- **授权与副作用**：`consented` / `acknowledged` 必须严格 `is True` 且检查先于模型客户端创建；Agent 不扩大写权限；授权变更、审批决定、可信上下文写入只经受控接口或明确用户操作；不实现未经要求的真实投递、真实发信或自动改日程。
- **不绕过数据保护**：版本校验与确认状态校验必须在事务内比较，冲突返回 409；刷新失败不得基于过期详情继续确认/审批。
- **简单优先**：遵循 SOLID / DRY / KISS / YAGNI；只在真实多实现时使用策略/适配器，不做无需求抽象；不引入之外的重型基础设施。
- **Python 风格**：公开函数/方法保留类型注解，使用 `X | None`；面向学习者保持代码直观，避免复杂语法糖与魔法。
- **测试纪律**：合成数据与 Fake 替身；真实模型/邮箱测试默认跳过；不删减或弱化既有测试。
- **Git / PR**：一任务一分支、显式 `git add`、模块测试 + 全量回归；不 force push、不硬重置、不丢弃他人改动；提交后创建独立 PR 等待负责人审查合并，不自行合并。
- **临时文件与数据**：临时脚本、日志、截图放工作目录或 `.runtime/`（已忽略）；不清理或提交归属不明的本地数据；不提交 `.env`、真实简历/邮件、`.runtime/`、`study_tool_loop.py`。

## 6. 常见问题

- **模型相关报错**：先检查 `.env` 中 `CHAT_*` 是否完整且支持 Tool Calling；未配置时不要期待生成类接口成功。
- **MySQL 连接失败**：检查账号权限与库名；`mysql` 模式不会自动降级到内存，也不会自动建表，请先执行初始化/升级脚本。
- **前端模式异常**：`VITE_*_MODE` 只接受 `real` 或 `mock`；未设置继承 `VITE_ASSISTANT_MODE`，默认真实模式。
- **端口占用**：后端默认 `8000`，Vite 默认 `5173`，Streamlit 默认 `8501`，演示默认 `8531`；验收脚本自动分配空闲端口。

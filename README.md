# 职序 · CareerFlow

单用户本地求职 Agent 学习项目：把「简历 → 岗位探索 → 材料生成与人工确认 → 模拟投递审批 → 日程/课程表 → 招聘邮件 → 规划与复盘」串成可离线验收、可审计、默认无真实外发副作用的完整链路。

- **Web 前端**（`frontend/`，Vue 3 + TypeScript + Vite）：七个核心业务页面（求职工作台、AI 助手、我的简历、岗位探索、投递管理、智能日程、求职复盘）与系统设置页。
- **后端 API**（`career/api/`，FastAPI）：供 Vue 前端与浏览器验收脚本调用，所有业务规则复用领域服务。
- **Streamlit 学习入口**（`app.py`）：保留对话、岗位搜索、导入岗位、简历、材料、投递、复盘、邮件、日程、规划等页面，用于逐层理解业务模块。
- **命令行入口**：`main.py` 基础对话；`career.workflows.cli` / `career.mail` / 规划与审批演示；`career.jobs.snapshot_schedule` 快照定时更新。
- **隔离合成演示**：`career.demo_seed` + `demo/demo_app.py` 使用独立 MySQL 演示库、独立运行目录与全合成数据。

所有投递、招聘方回复、审批与沟通均为**本地模拟**：不真实投递、不发送真实邮件、不自动修改日程。模型输出只是待核验建议，关键动作必须由用户显式授权/确认。

## 快速开始

需要 Python 3.12、Node.js（前端）与可选 MySQL 8.0+。默认 `memory` 仓储完全离线可跑。

```powershell
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# 按需填写 .env 中的 CHAT_* / EMBEDDING_* / JOBRADAR_HOME / OFFERDAO_API_KEY

# 后端 API（真实模式前端默认代理到 127.0.0.1:8000）
uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000

# 前端真实模式
cd frontend
npm install
npm run dev

# 前端 Mock 演示模式（不请求 /api、不调用外部模型）
npm run dev:mock

# 保留的 Streamlit 学习入口 / CLI
uv run streamlit run app.py --server.address 127.0.0.1
uv run python main.py --session demo
```

真实/ Mock 模式只由编译期环境变量显式选择；未设置时默认 `real` 并继承 `VITE_ASSISTANT_MODE`。真实接口失败只显示错误，不会自动降级为 Mock。详见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。

## 核心能力与边界

| 能力 | 真实实现 | 关键边界 |
|---|---|---|
| 简历 | PDF 逐页原文/粘贴文本 → 用户同意后调用模型 → 人工核验证据 → 确认不可变快照与版本 | 无 OCR；未授权不创建模型客户端；确认后切换唯一生效版本 |
| 岗位探索 | Job Radar 本地快照 + OfferDao 官方接口双源、规则匹配、可信岗位登记、手动 JD 导入 | 不爬取登录页面；`apply_url` 不信任模型/外部输入；来源四态明确 |
| 材料 | 基于已确认简历/岗位生成草稿，逐条事实依据校验，修改后重核验，人工确认快照 | `consented` / `acknowledged` 严格 `is True`；仅标点差异的重复事实会合并 |
| 投递与审批 | 状态机 + 正式本地模拟投递审批 + 唯一模拟回执 + LangGraph 检查点恢复 | `draft → submitted` 只能由显式人工审批与模拟回执完成 |
| 日程与课程表 | 时区感知冲突/空闲算法、memory/MySQL 双仓储、课程表草稿修订与写锁 | 不自动改期、不自动创建日程；课程替换只清理归属课程 |
| 招聘邮件与规划 | 只读 IMAP 同步、用户逐封授权提取、事件派生状态、LangGraph 规划与模拟沟通 | 不回复/删除邮件；模拟回复绑定 `plan_version` 与 `communication_id` |
| AI 助手 | FastAPI + SSE + ReactAgent + 8 个业务工具 + 会话×5 scope 实时授权 | Agent 无审批决定、授权变更、可信上下文写入权限；不转发模型内部思考 |
| 复盘、提醒与工作台 | 客观统计、证据核对复盘、只读待办、月度日历、进度聚合 | 复盘不改业务数据；待办只读、无轮询/通知；截断与不可用会明确提示 |
| 系统设置 | 受保护的本地配置中心：密钥不回显、原子持久化、生效状态 | 页面保存优先于环境变量；`.env` 与密钥不提交 |

## 数据与部署模式

- 默认 `CAREERFLOW_STORAGE_BACKEND=memory`：仅当前进程/会话有效。
- `mysql`：Streamlit 与 FastAPI 共用同一 MySQL 8.0+；建表/升级脚本位于 `career/db/*.sql`，应用运行时不执行 DDL、不清空数据、失败明确返回错误而不降级。
- 助手会话、简历工作区与工作流检查点分别保存在 `.runtime/` 下的独立 SQLite 文件，可用环境变量改路径。
- 真实服务（IMAP、OfferDao、模型）全部通过 `.env`/环境变量/设置页显式配置；未配置时返回 `unavailable` 或明确错误，不伪造成功。

## 文档索引

一切以源码为准。正式文档仅保留以下五份：

- [README.md](README.md)：项目总览与入口。
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：分层、模块、设计模式实际位置、状态机与数据流。
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)：环境配置、运行、数据库初始化/升级、测试与协作规范。
- [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)：最终验收结果、证据索引、已知限制与回退方式。
- [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md)：第三方依赖许可与外部数据源声明。

学习与源码导航材料：`AGENT_LEARNING_ROADMAP.md`、`docs/CODEBASE_MAP.md`、`docs/modules/`、`AGENTS.md`（按需阅读）。历史阶段验收证据保留在 `docs/evidence/`。

## 安全与合规提示

- 仅绑定 `127.0.0.1` 使用，无多用户登录/鉴权；会话 ID 不是身份认证。
- 不提交 `.env`、真实简历/邮件/岗位原始响应、运行目录 `.runtime/` 或任何密钥。
- 招聘平台与模型/数据源使用受其条款约束；详见 [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md)。

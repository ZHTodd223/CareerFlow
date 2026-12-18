# A3 实现说明：FastAPI 接口开发

基线：`main @ 22cf3e9`（A2 与 L3-B2 均已合并）；分支：`feat/a3-fastapi`。本轮只做 A3；未进入 A4，未改 Agent 工作流。

## 1. 交付范围

新增：
- `career/api/__init__.py`、`app.py`：`create_app()` 应用工厂与默认 ASGI `app`。
- `career/api/deps.py`：`ApiServices` 装配、FastAPI 依赖函数、`memory`/`mysql` 后端切换。
- `career/api/errors.py`：业务异常到 HTTP 状态码/错误码的统一映射及 OpenAPI 错误响应声明。
- `career/api/schemas.py`：请求模型（`extra="forbid"`）、白名单响应模型与错误模型。
- `career/api/services.py`：`FavoriteService`，只由服务端从统一 `Job` 构造收藏快照与时间。
- `career/api/routers/`：`health.py`、`applications.py`、`materials.py`、`favorites.py`。
- `tests/test_api.py`：10 项核心接口测试（含 422 校验、业务异常、OpenAPI 与一次业务闭环）。
- `docs/A-A3.md`。

修改：
- `career/db/service.py`：`ApplicationService` 增加薄读取方法 `get`、`list_by_user`，直接委托 A2 Repository；未改既有方法行为。
- `pyproject.toml`、`uv.lock`：申请并加入 `fastapi>=0.115,<0.164`（锁定 `0.163.2`），显式声明 `uvicorn>=0.32,<1`（保持既有 `0.52.1`）；`TestClient` 复用已声明的 `httpx`。
  - 说明：任务建议范围的上沿为 `<1`；经实际验证，最新 FastAPI 要求 `starlette>=1.6`，而现有 Streamlit 1.61.1 要求 `starlette<1.4`，会迫使其升级并导致 4 项既有页面测试失败。因此上限收紧为 `<0.164`，锁文件只新增 FastAPI，未升级或移除既有依赖。

未修改：`career/materials/**`、`career/workflows/**`、其他成员模块、公共模型、`docs/team/**`、既有测试；未跟踪的 `study_tool_loop.py` 保持不动。

## 2. 路由清单与实际行为

| 方法 | 路径 | 请求 | 成功响应 | 说明 |
|---|---|---|---|---|
| GET | `/api/health` | 无 | 200 `{status: ok}` | 不访问数据库/模型 |
| POST | `/api/materials/generate` | `application_id, resume, job, material_type, consented` | 201 `MaterialResponse` | 显式严格布尔授权；只生成并持久化草稿，不确认、不投递 |
| GET | `/api/materials/{material_id}` | path id | 200 `MaterialResponse` | 读取服务端记录；不存在 404 |
| POST | `/api/materials/{material_id}/confirm` | `acknowledged` | 200 `MaterialResponse` | 只按 id 读取服务端草稿；显式严格布尔确认 |
| POST | `/api/applications` | `job, note?, resume_confirmed_at?` | 201 `ApplicationResponse` | 服务端生成 UUID/状态/来源/快照/时间；重复岗位 409 |
| GET | `/api/applications` | query: `status?, limit?, offset?` | 200 列表 | `limit` 1–100，`offset>=0` |
| GET | `/api/applications/{application_id}` | path id | 200 `ApplicationResponse` | 不存在 404 |
| PATCH | `/api/applications/{application_id}/status` | `status, reason?` | 200 `ApplicationResponse` | 委托 A2 状态机；非法转换 400，同状态幂等 200 |
| POST | `/api/favorites` | `job` | 201 `JobFavoriteResponse` | 服务端构造收藏快照；重复收藏幂等 |
| GET | `/api/favorites` | query: `limit?` | 200 列表 | `limit` 1–100 |
| DELETE | `/api/favorites/{identity}` | path identity | 200 `{job_identity, removed}` | 幂等删除并返回是否确实删除 |

**本地模拟声明**：Python/模型侧投递与状态推进始终只生成本地记录，不访问任何招聘平台，不发送邮件，不执行真实投递。OpenAPI 描述、标签与路由 summary 均明确标注；`PATCH` 仅推进本地模拟状态。

## 3. 服务端可信记录边界

- Router 只做：Pydantic 参数校验 → 调用注入的 Service → 返回声明好的响应模型；不写 SQL、不拼 Snapshot、不调用模型、不判断状态转换、不重复材料校验。
- 材料生成请求只接收业务输入（`ConfirmedResume`、`Job`、`application_id`、`material_type`、`consented`）；材料记录由 A2 `MaterialRecordService` 调用 A1 生成并持久化，UUID 与时间由服务端生成。请求体附加 `material_id`/`confirmed`/`unsupported_statements` 等字段会因 `extra=forbid` 返回 422。
- 材料确认只接收 `acknowledged`；服务端按 `material_id` 读取已持久化记录再走 A1 确认门。客户端副本、伪造快照均不能改变服务端记录。`consented`/`acknowledged` 使用 `StrictBool` 且必填，省略、1、"true" 均 422。
- 投递创建只接收 `Job`、`note`、`resume_confirmed_at`；`Application` 的 `application_id/status/source/job_snapshot/created_at/updated_at` 由服务端构造。客户端追加 `application_id/status/user_id` 等字段返回 422。
- 收藏只接收 `Job`；`JobFavorite` 的快照、`created_at` 由服务端构造，客户端不能提交 `user_id/created_at`。
- 响应白名单：`ApplicationResponse`/`JobFavoriteResponse` 不输出 `user_id`；`MaterialResponse` 不输出 A1 内部 `unsupported_statements`，但**完整输出** `draft.unsupported_claims`（包含 statement/resume_field/evidence/user_supplied/is_placeholder），不隐藏事实校验警告。

## 4. 异常映射

统一返回 `{"detail": {"code": "...", "message": "..."}}`（参数校验 422 使用 FastAPI 标准 `HTTPValidationError`）：

| 异常 | HTTP | code |
|---|---|---|
| `ApplicationDuplicateError` | 409 | `application_duplicate` |
| `ApplicationNotFoundError` | 404 | `application_not_found` |
| `ApplicationTransitionError` | 400 | `invalid_application_transition` |
| `MaterialNotFoundError` | 404 | `material_not_found` |
| `MaterialConsentRequired` | 403 | `material_consent_required` |
| `MaterialConfirmationRequired` | 400 | `material_confirmation_required` |
| `MaterialUnresolvedClaims` | 409 | `material_unresolved_claims` |
| `MaterialInputError` | 400 | `material_input_invalid` |
| `MaterialValidationError` | 422 | `material_validation_failed` |
| `MaterialGenerationError` | 502 | `material_generation_failed` |
| `RepositoryUnavailableError` | 503 | `repository_unavailable` |
| 其余 `RepositoryError` | 409 | `repository_conflict` |

## 5. 依赖装配与运行

- 默认 `CAREERFLOW_STORAGE_BACKEND=memory`：每个 `create_app()` 独立 `MemoryDatabase`，用于演示和接口测试，重启即丢。
- `CAREERFLOW_STORAGE_BACKEND=mysql`：使用 A2 `MySQLDatabase(MySQLConfig.from_env())`；数据库配置沿用 `CAREERFLOW_MYSQL_*`；不新增表。
- 启动示例：`uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000`，Swagger 在 `/docs`，OpenAPI 在 `/openapi.json`。实际生成接口需要模型配置（或由应用工厂注入 Fake/自定义 `MaterialService`）。

## 6. 测试与验收结果

- 核心接口测试：`uv run python -m unittest tests.test_api -v` → **Ran 10 tests in 0.575s / OK**。
  覆盖所有 11 个路由方法的正常路径、对应参数校验 422、重复投递 409、缺失 404、非法状态转换 400、未授权 403、未确认 400、未解决断言 409、模型失败 502、仓储不可用 503、响应不漏内部字段、`/docs` 与 `/openapi.json` 内容，以及客户端伪造完整材料/投递记录的拒绝。
- 代表性业务闭环验收：`ApiRepresentativeClosureTests.test_synthetic_business_closed_loop` 通过同一 HTTP 层完成：`创建投递 → 生成材料草稿（Fake Model）→ 确认快照 → 提交 → 面试 → 收藏`，随后 GET 核对投递状态、材料确认内容、收藏列表及模型只调用一次。全程合成数据、内存仓储、无真实模型/外部平台。
- 真实 Uvicorn 冒烟：以进程内 `uvicorn.Server` 监听 `127.0.0.1:8765`，HTTP GET `/api/health` 200、`/docs` 200、`/openapi.json` 200（9 个路径）。仅验证真实 ASGI 启动与文档；不外发数据。
- 最终全量回归：`uv run python -m unittest discover -s tests` → **Ran 819 tests in 25.451s / OK (skipped=16)**。
  含本任务新增 10 项接口测试全部通过；`skipped=16` 为 7 项 A2 真实 MySQL 测试（`RUN_MYSQL_TESTS` 未开）及 9 项既有真实模型/外部服务开关项，跳过的测试不计为通过；无既有测试被删除或弱化。

## 7. 已知限制

- 默认内存装配重启丢数据；需要持久化时显式设置 `CAREERFLOW_STORAGE_BACKEND=mysql` 并提供 A2 已定义的 `CAREERFLOW_MYSQL_*`。
- 本接口面向本地单用户 `local`，未引入登录鉴权；所有请求共享同一用户作用域，不能作为多租户服务直接暴露公网。
- `GET/POST` 列表接口只返回数组，不分页总数；由 A2 Repository 的 limit/offset 语义决定。
- 路由清单按任务书最小集实现：没有材料草稿修改接口、投递删除、事件历史查询、真实投递执行、岗位搜索/邮件/日程接口；没有页面/A4 代码。
- 请求中的 `ConfirmedResume` 与 `Job` 是本地接口的业务输入（Pydantic 校验），服务端不持久化简历原文或岗位全文；服务端可信的是服务端生成并持久化的材料/投递/收藏记录。
- 基类 `RepositoryError` 在 HTTP 层映射为 409（用于如材料岗位与投递不匹配的业务冲突）；数据库连接/事务不可用由 `RepositoryUnavailableError` 503 区分，其余非预期持久化异常尚未细分 500。
- 实际运行默认 `MaterialService()` 会按 A1 配置调用模型；本任务未使用真实模型验收，真实调用仍依赖 `.env` 的 `CHAT_*`。

## 8. 六项可维护性说明

| 项 | 说明 |
|---|---|
| 架构理由 | Router 保持极薄，复用 A1/A2 服务与仓储；异常映射集中于 `errors.py`，不把状态机/材料确认/快照构造搬进 Controller。 |
| 模式理由 | `create_app(services=...)` + 依赖函数便于测试注入 Fake Model 与内存仓储；生产切换 MySQL 只换装配，不改路由。 |
| 入口 | `career.api.app:app`（Uvicorn）；测试用 `create_app(services=ApiServices(...))`；`career/api/deps.py:build_services` 负责环境装配。 |
| 扩展方式 | 新接口新增 router 并在 `create_app` include；新领域异常在 `ERROR_MAPPINGS` 加一项；新后端在 `build_services` 加分支。 |
| 已知风险 | 见第 7 节：默认内存不持久、单用户无鉴权、base RepositoryError 映射 409、真实模型能力未在本轮实测。 |
| 省略的设计 | 不引入认证中间件、数据库迁移、CORS、缓存、服务端分页封装或 API 版本前缀；不新增 A4 页面或 Agent 集成。 |

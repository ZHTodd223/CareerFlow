# A3 实现说明：FastAPI 接口开发

基线：`main @ 22cf3e9`（A2 与 L3-B2 均已合并）；分支：`feat/a3-fastapi`。本轮只做 A3；未进入 A4，未改 Agent 工作流。

## 1. 交付范围

新增：
- `career/api/__init__.py`、`app.py`：`create_app()` 应用工厂与默认 ASGI `app`。
- `career/api/deps.py`：`ApiServices` 装配、FastAPI 依赖函数、`memory`/`mysql` 后端切换、可信材料上下文依赖。
- `career/api/trusted_inputs.py`：`TrustedMaterialContext`、`TrustedMaterialContextProvider` 协议与现有 `ToolSessionStore` 适配器。
- `career/api/errors.py`：业务异常到 HTTP 状态码/错误码的统一映射及 OpenAPI 错误响应声明。
- `career/api/schemas.py`：请求模型（`extra="forbid"`）、岗位快照边界校验、白名单响应模型与错误模型。
- `career/api/services.py`：`FavoriteService`，只由服务端从统一 `Job` 构造收藏快照与时间。
- `career/api/routers/`：`health.py`、`applications.py`、`materials.py`、`favorites.py`。
- `tests/test_api.py`：11 项核心接口与关键回归测试。
- `docs/A-A3.md`。

修改：
- `career/db/service.py`：`ApplicationService` 增加薄读取方法 `get`、`list_by_user`，直接委托 A2 Repository；未改既有方法行为。
- `pyproject.toml`、`uv.lock`：负责人已批准本次依赖变更；加入 `fastapi>=0.115,<0.164`（锁定 `0.163.2`），显式声明 `uvicorn>=0.32,<1`（保持 `0.52.1`）；`TestClient` 复用已声明 `httpx`。
  - 版本上沿 `<0.164`：最新 FastAPI 要求 `starlette>=1.6`，而现有 Streamlit 1.61.1 要求 `starlette<1.4`，会迫使其升级并导致既有页面回归失败；锁文件只新增 FastAPI，未升级或移除既有依赖。

未修改：`career/materials/**`、`career/workflows/**`、`agent/**`、其他成员模块、公共模型、`docs/team/**`、既有测试；未跟踪的 `study_tool_loop.py` 保持不动。

## 2. 路由清单与实际行为

| 方法 | 路径 | 请求 | 成功响应 | 说明 |
|---|---|---|---|---|
| GET | `/api/health` | 无 | 200 `{status: ok}` | 不访问数据库/模型 |
| POST | `/api/materials/generate` | `session_id, application_id, material_type, consented` | 201 `MaterialResponse` | 只传会话标识与业务参数；可信简历/岗位由依赖注入，不接收客户端 `ConfirmedResume`/`Job` |
| GET | `/api/materials/{material_id}` | path id | 200 `MaterialResponse` | 读取服务端记录；不存在 404 |
| POST | `/api/materials/{material_id}/confirm` | `acknowledged` | 200 `MaterialResponse` | 只按 id 读取服务端草稿；显式严格布尔确认 |
| POST | `/api/applications` | `job, note?, resume_confirmed_at?` | 201 `ApplicationResponse` | 服务端生成 UUID/状态/来源/快照/时间；重复岗位 409 |
| GET | `/api/applications` | query: `status?, limit?, offset?` | 200 列表 | `limit` 1–100，`offset>=0` |
| GET | `/api/applications/{application_id}` | path id | 200 `ApplicationResponse` | 不存在 404 |
| PATCH | `/api/applications/{application_id}/status` | `status, reason?` | 200 `ApplicationResponse` | 委托 A2 状态机；非法转换 400，同状态幂等 200 |
| POST | `/api/favorites` | `job` | 201 `JobFavoriteResponse` | 服务端构造收藏快照；重复收藏幂等 |
| GET | `/api/favorites` | query: `limit?` | 200 列表 | `limit` 1–100 |
| DELETE | `/api/favorites/{identity}` | path identity | 200 `{job_identity, removed}` | 幂等删除并返回是否确实删除 |

**本地模拟声明**：所有投递记录与状态推进只生成本地模拟数据，不访问任何招聘平台，不发送邮件，不执行真实投递。OpenAPI 描述、标签与路由 summary 均明确标注。

## 3. 服务端可信记录边界与 A4 会话衔接

### 3.1 材料生成的可信简历与可信岗位（审核整改）

- `MaterialGenerateRequest` 不再包含 `resume`/`job` 字段，客户端提交这些字段会因 `extra="forbid"` 返回 422；请求只带 `session_id`（会话查找键）、`application_id`、`material_type`、`consented`（严格布尔、必填）。
- Router 的参数 `context: TrustedMaterialContext = Depends(get_trusted_material_context)` 是轻量 FastAPI 依赖注入；依赖先按 `application_id` 从 A2 `ApplicationService` 读取服务端投递，再用其 `job.identity` 调用注入的 `TrustedMaterialContextProvider.resolve(session_id=..., job_identity=...)`。
- 默认适配器 `ToolSessionMaterialContextProvider` 复用现有 `career.agent_tools.session_state.ToolSessionStore`：只读取 `ToolSessionState.confirmed_resume`（`ConfirmedResume`）与 `state.job(identity)`（统一 `Job` 深拷贝），两者任一缺失返回 `None`；依赖抛 `TrustedMaterialContextMissingError` → HTTP 409 `trusted_material_context_missing`。不调用模型、不写材料记录。
- 客户端只能用 `session_id` 选择**服务端已保存**的上下文；无法通过 `session_id` 上传或替换简历/岗位。没有任何可信上下文（无、仅简历、仅岗位、其他会话有而当前会话无）都统一受控 409。

### 3.2 与 A4 会话数据的衔接方式

- 现有聊天/工具侧已由应用层同步可信对象：`app.py:_sync_tool_context` 把 `st.session_state.resume_record.confirmed` 写入当前会话 `ToolSessionState.confirmed_resume`；`search_jobs` 工具把返回岗位写入同一会话的 `ToolSessionState`（`remember_jobs`）。HTTP 层不修改这些状态，只读。
- **同一进程/ASGI 宿主（推荐衔接）**：A4 使用 `agent.session_store` 作为可信会话库，并在创建 API 应用时显式注入同一实例：
  `create_app(..., trusted_material_provider=ToolSessionMaterialContextProvider(agent.session_store))`。
  页面调用 `POST /api/materials/generate` 时把当前对话的 `session_id` 放入请求体即可；API 按该 id 找到同一份可信简历与可信岗位。注意现有 `ReactAgent` 在未传 `session_store` 时会自建 `ToolSessionStore`，因此 A4 必须传同一个实例（可构造 `ReactAgent(..., session_store=shared_store)`），不能假定默认全局 `DEFAULT_SESSION_STORE` 与自动创建的 store 相同。
- **独立 Uvicorn 进程**：进程内存不共享；仅启动默认 API 时 `ToolSessionStore` 为空，生成接口稳定返回 409 `trusted_material_context_missing`，不会退回信任请求体。A4 若跨进程调用，需要实现 `TrustedMaterialContextProvider`（仅 `.resolve(session_id, job_identity)`，从同一受信会话桥读取对象）并通过 `create_app(..., trusted_material_provider=...)` 注入；本轮不新增跨进程会话/鉴权系统。
- `session_id` 是本地单用户会话查找键，不是认证凭据；API 不面向公网直接开放。

### 3.3 材料确认与投递/收藏边界（保持）

- 材料确认只接收 `acknowledged`；服务端按 `material_id` 读取 A2 持久化记录再走 A1 确认门。`consented`/`acknowledged` 使用 `StrictBool` 且必填。
- 投递创建只接收经约束校验的 `Job`、`note`、`resume_confirmed_at`；`Application` 的 `application_id/status/source/job_snapshot/created_at/updated_at` 由服务端构造，客户端追加这些字段返回 422。
- 收藏只接收经约束校验的 `Job`；`JobFavorite` 的快照与 `created_at` 由服务端构造。
- 响应白名单：`ApplicationResponse`/`JobFavoriteResponse` 不输出 `user_id`；`MaterialResponse` 不输出 A1 内部 `unsupported_statements`，但完整输出 `draft.unsupported_claims`（含 statement/resume_field/evidence/user_supplied/is_placeholder）。

### 3.4 HTTP 请求与 A2 模型约束对齐（审核整改）

- 新增 `BoundedJob = Annotated[Job, AfterValidator(_job_snapshot_bounds)]`：在进入 Service 前用 `JobSnapshot.from_job(job)` 套用 A2 的长度约束：`source ≤ 64`，`source_job_id/title/company ≤ 255`。`ApplicationCreateRequest.job` 与 `FavoriteCreateRequest.job` 均使用该类型。
- 原先超长岗位字段会穿过 `Job` 请求模型、在 A2 构造 `JobSnapshot` 时抛未处理 `pydantic.ValidationError` 成为 HTTP 500；现在在 FastAPI 请求校验阶段成为标准 422，合法边界值（64/255）仍可用。
- 收藏路径身份正则收紧为 `^[a-z][a-z0-9_]{0,63}:.{1,255}$`（最长 320），对齐岗位来源与标识长度；越界路径参数 422。
- `errors.py` 额外注册 `pydantic.ValidationError` → 422 `model_validation_failed` 兜底，保证服务层模型校验遗漏时也不再泄漏为 500；`RequestValidationError` 仍由 FastAPI 原生 422 处理。

## 4. 异常映射

统一返回 `{"detail": {"code": "...", "message": "..."}}`（请求参数校验 422 使用 FastAPI 标准 `HTTPValidationError`；兜底模型校验为 422 `model_validation_failed`）：

| 异常 | HTTP | code |
|---|---|---|
| `ApplicationDuplicateError` | 409 | `application_duplicate` |
| `ApplicationNotFoundError` | 404 | `application_not_found` |
| `ApplicationTransitionError` | 400 | `invalid_application_transition` |
| `MaterialNotFoundError` | 404 | `material_not_found` |
| `TrustedMaterialContextMissingError` | 409 | `trusted_material_context_missing` |
| `MaterialConsentRequired` | 403 | `material_consent_required` |
| `MaterialConfirmationRequired` | 400 | `material_confirmation_required` |
| `MaterialUnresolvedClaims` | 409 | `material_unresolved_claims` |
| `MaterialInputError` | 400 | `material_input_invalid` |
| `MaterialValidationError` | 422 | `material_validation_failed` |
| `MaterialGenerationError` | 502 | `material_generation_failed` |
| `RepositoryUnavailableError` | 503 | `repository_unavailable` |
| 其余 `RepositoryError` | 409 | `repository_conflict` |
| `pydantic.ValidationError`（非请求校验兜底） | 422 | `model_validation_failed` |

## 5. 依赖装配与运行

- 默认 `CAREERFLOW_STORAGE_BACKEND=memory`：每个 `create_app()` 独立 `MemoryDatabase`，用于演示和接口测试，重启即丢。
- `CAREERFLOW_STORAGE_BACKEND=mysql`：使用 A2 `MySQLDatabase(MySQLConfig.from_env())`；数据库配置沿用 `CAREERFLOW_MYSQL_*`；不新增表。
- 可信材料上下文默认 provider 包装 `DEFAULT_SESSION_STORE`，**仅作库默认**；A4 应按 §3.2 显式传入同一 `agent.session_store` 或自定义 provider。
- 启动示例：`uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000`，Swagger 在 `/docs`，OpenAPI 在 `/openapi.json`。实际生成接口需注入可信会话 provider 与模型配置（或由应用工厂注入 Fake/自定义 `MaterialService`）；否则可信上下文缺失返回 409。

## 6. 测试与验收结果

- 核心接口与整改回归：`uv run python -m unittest tests.test_api -v` → **Ran 11 tests in 0.637s / OK**。
  覆盖全部 11 个路由方法正常路径、各参数校验 422、409/404/400/403/502/503 映射、OpenAPI schema、响应白名单，以及本次两项整改：
  1. 可信上下文：无/仅简历/仅岗位/跨会话缺失均 409 且模型 0 调用、内存库无材料；请求携带 `resume`/`job`、伪造 `confirmed`/`unsupported_statements` 均 422；可信 provider 给出无时区简历时 400；正常注入后可生成、查询、确认。
  2. 参数边界：application 与 favorite 的 `source` 65、`source_job_id/title/company` 256 均返回 422 且非 500；合法上界（source 64、id 255）仍 201；越界收藏 identity 422；服务层未处理 `ValidationError` 兜底映射 422。
- 代表性业务闭环验收：`ApiRepresentativeClosureTests.test_synthetic_business_closed_loop` 通过同一 HTTP 层完成：`创建投递 → 生成材料草稿（Fake Model）→ 确认快照 → 提交 → 面试 → 收藏`，其中材料生成通过注入的 `ToolSessionStore` 提供可信简历/岗位；之后 GET 核对投递状态 `interviewing`、材料已确认且内容一致、收藏列表存在，模型只调用一次。合成数据、内存仓储、无真实模型/外部平台。
- 真实 Uvicorn 冒烟：进程内 `uvicorn.Server` 监听 `127.0.0.1:8765`，HTTP GET `/api/health` 200、`/docs` 200、`/openapi.json` 200（9 个路径）。不触达真实招聘平台。
- 最终全量回归：`uv run python -m unittest discover -s tests` → **Ran 820 tests in 26.859s / OK (skipped=16)**。
  含本任务新增 11 项接口测试全部通过；`skipped=16` 为 7 项 A2 真实 MySQL 测试（`RUN_MYSQL_TESTS` 未开）与 9 项既有真实模型/外部开关项，跳过的测试不计为通过；无既有测试被删除或弱化。

## 7. 已知限制

- 默认内存装配重启丢数据；需要持久化时显式设置 `CAREERFLOW_STORAGE_BACKEND=mysql` 并提供 A2 已定义的 `CAREERFLOW_MYSQL_*`。
- 本接口面向本地单用户 `local`，`session_id` 不是鉴权令牌；未引入登录/多租户隔离，不能直接公网开放。
- A4 跨进程独立 Uvicorn 时内存会话不自动共享，需按 §3.2 注入共享 store 或自定义 `TrustedMaterialContextProvider`；默认启动因 store 为空返回受控 409，属于预期安全行为。
- 请求中 `Job`（用于创建投递/收藏）仍是业务输入，进入服务前已套用 A2 `JobSnapshot` 长度边界；`ConfirmedResume` 只来自服务端 provider。服务端不持久化简历原文/岗位全文，不新增表。
- 列表接口只返回数组，不分页总数；未实现材料修改、投递删除、事件历史查询、真实投递、岗位搜索/邮件/日程接口或 A4 页面。
- 基类 `RepositoryError` 在 HTTP 层映射 409，连接/事务不可用 `RepositoryUnavailableError` 映射 503，未预期模型校验兜底 422；未细分的内部代码错误仍由 FastAPI 返回 500。
- 实际运行默认 `MaterialService()` 会按 A1 配置调用模型；本轮未使用真实模型验收，真实调用仍依赖 `.env` 的 `CHAT_*`。

## 8. 六项可维护性说明

| 项 | 说明 |
|---|---|
| 架构理由 | Router 极薄；材料可信输入通过 FastAPI 依赖注入解析而非塞进请求体，复用现有 `ToolSessionStore` 与 A2 服务/仓储，不新增表或鉴权框架。 |
| 模式理由 | `TrustedMaterialContextProvider` 协议隔离宿主会话来源；`AfterValidator` 在请求边界复现 A2 快照约束；集中异常映射处理兜底。 |
| 入口 | `career.api.app:app`（Uvicorn）；`create_app(services=..., trusted_material_provider=...)` 供 A4/Tests 注入；`build_services` 负责存储装配。 |
| 扩展方式 | 新会话来源实现 provider `.resolve`；新接口加 router；新领域异常在 `ERROR_MAPPINGS` 加映射；新后端在 `build_services` 加分支。 |
| 已知风险 | 见第 7 节：默认内存不持久、本地单用户无鉴权、跨进程 provider 需宿主桥接、真实模型调用未实测。 |
| 省略的设计 | 不引入认证/CORS/迁移/缓存/API 版本前缀；不新增可信输入表；不复制 A1/A2 业务规则；不做 A4 页面或 Agent 工具。 |

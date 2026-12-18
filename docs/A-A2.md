# A2 实现说明：业务数据持久化

开工基线：`main @ c5d81c2`；最终已合入最新 `origin/main @ a4284bc`（合并提交 `943bb7d`）；分支：`feat/a2-persistence`。设计与表结构已于 2026-12-18 获负责人批准（见 [A-A2-design.md](A-A2-design.md)）。本任务只交付 A2，不进入 A3，不修改工作流。

## 1. 交付范围

新增：
- `career/db/__init__.py`：Repository 接口、错误类与内存实现出口。
- `career/db/models.py`：契约三模型、`StoredMaterial`、长度/时区校验与辅助。
- `career/db/errors.py`：`RepositoryError` 层次与两个 404 用子类。
- `career/db/repositories.py`：`ApplicationRepository` / `MaterialRepository` / `FavoriteRepository`。
- `career/db/memory_repository.py`：共享 `MemoryDatabase` + 三个内存 Repository。
- `career/db/session.py`：`MySQLConfig`、`MySQLDatabase`（每操作一连接、显式事务）。
- `career/db/mysql_repository.py`：三个 MySQL Repository，全部 SQL 参数化。
- `career/db/service.py`：`ApplicationService`、`MaterialRecordService`。
- `career/db/schema.sql`：已批准的四表 DDL。
- `tests/test_db.py`（8 项内存/服务测试）、`tests/test_db_mysql.py`（7 项真实 MySQL 测试，默认跳过）。
- `docs/A-A2-design.md`、`docs/A-A2.md`。

修改：`pyproject.toml`、`uv.lock`（仅按批准加入 `pymysql>=1.1,<2`，锁定 `1.2.4`）。

未修改：`career/materials/**`、`career/workflows/**`、其他成员模块、公共模型、`docs/team/**`、既有测试；根目录未跟踪的 `study_tool_loop.py` 未动。

## 2. 业务流程

### 投递
`ApplicationService.create(job, note=..., resume_confirmed_at=...)` 只接受统一 `Job`，由服务生成 UUID、UTC 时间、`draft` 状态与白名单 `JobSnapshot`；调用方不能提供记录 ID/状态/快照。Repository 落库并校验 `(user_id, job_source, job_source_job_id)` 唯一。状态推进由 `submit` / `transition` 委托 Repository 原子校验；合法转换在同一事务内更新 `applications` 并写一条 `application_status_events`，同状态重复请求直接返回既有记录（不写事件、不改 `updated_at`），其余非法转换抛 `ApplicationTransitionError` 且不改数据。

### 材料
A3 只通过 `MaterialRecordService` 操作，不把客户端输入反序列化成 A1/A2 记录：
- `generate(application_id, resume, job, material_type, consented=...)`：检查投递记录存在、岗位 identity 一致，再调 A1 `generate` 并新建成 `StoredMaterial`。
- `update_draft(material_id, content, resume=...)`：按 id 取服务端记录 → A1 重新核验 → 保存；`resume` 必须由服务端可信简历来源注入。
- `confirm(material_id, acknowledged=...)`：按 id 取服务端记录 → A1 确认 → 保存。`unsupported_statements` 随完整记录持久化，客户端清空自己的副本或伪造 `confirmed` 不影响服务端确认门。
- `get` / `list_by_application` 查询服务端记录。

材料记录用 `record_json` 保存完整 `MaterialRecord`（`draft`、`confirmed`、`revision`、`unsupported_statements` 等）；列 `version = record.revision`，`status` 由 `confirmed is not None` 派生并在读取时与 JSON 校验一致。已有材料 `save` 必须保持 `material_id` 和原 `application_id`，改绑抛 `RepositoryError`，两套实现一致。

### 收藏
`FavoriteRepository.add` 幂等：同一 `(user_id, job_source, job_source_job_id)` 已存在返回原记录、不刷新 `created_at`。`remove` 返回是否确实删除；`list_by_user` 按 `created_at DESC, job_source ASC, job_source_job_id ASC`。

### 内存装配与 MySQL 装配
内存多 Repository 需共用一个 `MemoryDatabase` 才有外键与跨表可见性：
```python
from career.db import (
    MemoryApplicationRepository, MemoryDatabase, MemoryFavoriteRepository, MemoryMaterialRepository,
)
db = MemoryDatabase()
apps = MemoryApplicationRepository(db)
materials = MemoryMaterialRepository(db)
favorites = MemoryFavoriteRepository(db)
```
MySQL 装配（密码只从环境变量读，不写入代码）：
```python
from career.db.session import MySQLConfig, MySQLDatabase
from career.db.mysql_repository import (
    MySQLApplicationRepository, MySQLFavoriteRepository, MySQLMaterialRepository,
)
database = MySQLDatabase(MySQLConfig.from_env())
apps = MySQLApplicationRepository(database)
materials = MySQLMaterialRepository(database)
favorites = MySQLFavoriteRepository(database)
```
环境变量：`CAREERFLOW_MYSQL_HOST/PORT/USER/PASSWORD/DATABASE`。`session.py` 每次操作新建连接、`autocommit=False`、退出提交/回滚、关闭连接，连接错误映射 `RepositoryUnavailableError`。

## 3. 核心模型与接口

模型（`career/db/models.py`）按契约三：`ApplicationStatus`、`ApplicationSource`、`JobSnapshot`、`Application`、`ApplicationStatusEvent`、`JobFavorite`；新增获批的 `StoredMaterial(MaterialRecord)`，带 `material_id`、`application_id`、`created_at`、`updated_at`。身份键列（`application_id/user_id/job_source/job_source_job_id/material_id`）在 MySQL 使用 `utf8mb4_0900_bin`，大小写与尾随空格语义对齐 Python 字符串；`'Case-Job'` 与 `'case-job'` 是两个不同岗位。

错误：`RepositoryError` 基类；`ApplicationDuplicateError`、`ApplicationTransitionError`、`RepositoryUnavailableError`、新增 `ApplicationNotFoundError`、`MaterialNotFoundError`。

接口：
- `ApplicationRepository`: 契约 5.5 五方法（`create/get/list_by_user/update_status/find_by_job`）。
- `MaterialRepository`: `save(material, *, application_id) -> StoredMaterial`、`get(material_id)`、`list_by_application(application_id)`；`save` 兼容传入普通 `MaterialRecord` 或已有 `StoredMaterial`。
- `FavoriteRepository`: `add/remove/list_by_user`。
- `ApplicationService`: `create/submit/transition`；`MaterialRecordService`: `generate/get/list_by_application/update_draft/confirm`。

状态矩阵：`draft → submitted/cancelled`；`submitted → interviewing/rejected/cancelled`；`interviewing → offered/rejected/cancelled`；终态无出边（同状态幂等成功除外）。

## 4. 自动化测试结果

- 内存/服务模块：`uv run python -m unittest tests.test_db -v` → **Ran 8 tests / OK**。覆盖 CRUD、唯一键大小写区分、状态机/幂等/非法转换、应用服务快照、收藏幂等、材料保存/外键/改绑拒绝、可信记录生命周期与篡改副本不能清空服务端未解决断言。
- 真实 MySQL 模块：`RUN_MYSQL_TESTS=1` + 专用环境变量 → **Ran 7 tests / OK**（本机实测 7.675s，MySQL `8.0.44`）。覆盖空库执行 schema、四表存在、投递/收藏/材料 CRUD、唯一键大小写、状态事件行数、幂等、非法转换不变、事件写入失败事务回滚、材料改绑拒绝、确认门、全新连接/实例重读以及代表性业务验收。
- 最终全量回归（合入最新 `origin/main @ a4284bc` 后，开启真实 MySQL）：设置 `RUN_MYSQL_TESTS=1` 与专用 `CAREERFLOW_MYSQL_*` 后执行 `uv run python -m unittest discover -s tests -v` → **Ran 804 tests in 30.575s / OK (skipped=9)**。开工基线为 785 项 OK (skipped=9)；最新 main 带来 4 项，本任务新增 15 项（8 项内存/服务 + 7 项真实 MySQL）最终全部实际执行。`skipped=9` 为既有的真实模型/外部服务开关项；真实 MySQL 7 项本次未跳过，跳过的既有项不计为通过。

## 5. 真实 MySQL 验收结果

环境：本机 Windows 安装的 MySQL Server **8.0.44**；为隔离验收以用户态实例监听 `127.0.0.1:33306`，使用专用 `careerflow_a2_test` 库和仅访问该测试库的临时账号（验收后清理），未使用真实简历、真实岗位或真实投递。测试前从空库/干净四表重新执行 `career/db/schema.sql`。`RUN_MYSQL_TESTS=1` 时上述 7 项真实 MySQL 测试也包含在全量 804 项中一起通过。

结果：`tests.test_db_mysql` 7 项全部通过，无跳过。代表性业务链路 `test_business_acceptance_create_material_confirm_submit_interview` 使用合成数据实际跑通：
1. `ApplicationService.create` 写入投递草稿；
2. `MaterialRecordService.generate`（Fake Model）生成并持久化材料；
3. `MaterialRecordService.confirm(acknowledged=True)` 确认并持久化快照；
4. `ApplicationService.submit` → `transition(INTERVIEWING)`，同事务写入两条状态事件；
5. 新建 `MySQLDatabase`/Repository 实例从真实库重读，确认状态 `interviewing`、材料仍绑原投递且已确认、事件顺序为 `draft→submitted→interviewing`。

同时真实验证了 `Case-Job` 与 `case-job` 不被默认排序规则合并、已有材料即使伪造 `application_id` 也不能改绑、事件写入失败时状态更新整体回滚。

## 6. 已知限制

- **材料并发更新**：`save` 对已有 `material_id` 未引入乐观锁/CAS，两个并发更新最后写入生效；仅禁止改绑 `application_id`。留待后续联调处理。
- 只保留材料当前工作区；编辑使确认失效后旧确认快照按 A1 语义不再有效，不单独保留历史版本表。
- 投递行锁保证同事务更新/事件一致，但未实现死锁重试、并发审批或外部投递；这些留待负责人 L4-C/后续联调。
- `career/workflows/**` 及演示 SQLite 未改。现有工作流 `ApplicationStore` 需要的 `material_version` 最小视图与 A2 完整 `Application` 尚无正式绑定；L4-C 需加薄适配器或更新协议，A2 不擅自猜多材料类型中的当前版本。
- Repository 未暴露删除投递/材料、历史事件列表、跨用户材料读取鉴权；单用户 `local` 场景由 A3 做认证/归属校验。`get` 找不到返回 `None`，更新场景抛对应 `NotFound`。
- MySQL 需 8.0+（`utf8mb4_0900_bin`/`CHECK`）；若部署在 5.7 需负责人重新确认兼容方案。未新增 `cryptography` 依赖，MySQL 8 默认 `caching_sha2_password` 在非 TLS 场景可能要求额外依赖或 TLS 配置；本次验收临时账号使用 `mysql_native_password`，仅用于本地测试。

## 7. 六项可维护性说明

| 项 | 说明 |
|---|---|
| 架构理由 | 直接沿用已验证的 PyMySQL + 参数化 SQL，四表小模型不引入 ORM/迁移框架；`StoredMaterial` 继承 A1 记录，零改动复用 A1 校验与确认门。 |
| 模式理由 | Repository 隔离 SQL/内存；应用服务集中业务规则与可信记录边界；状态机共享同一 `ALLOWED_TRANSITIONS`，避免两套实现漂移。 |
| 入口 | 装配入口为 `career.db`（内存）/`career.db.mysql_repository` + `MySQLConfig.from_env()`；A3 只调用 `ApplicationService` 与 `MaterialRecordService`。 |
| 扩展方式 | 新持久化只需实现三个 ABC；新状态边修改 `ALLOWED_TRANSITIONS` 并同步 schema `CHECK`；新字段先走契约变更。 |
| 已知风险 | 见第 6 节：材料并发最后写入生效、无历史版本表、未接 L4-C、MySQL 8 排序规则/auth 依赖边界。 |
| 省略的设计 | 不加连接池/ORM/Alembic/通用 Unit of Work/重试框架、不加审批任务/回执表、不复制 LangGraph 检查点、不做材料乐观锁与外部投递。 |

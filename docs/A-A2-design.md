# A2 设计方案：业务数据持久化（已获负责人批准）

> 状态：负责人已于 2026-12-18 批准本设计与实施范围。基线：`main @ c5d81c2`（PR #15 合并后）；分支：`feat/a2-persistence`。
> 实施结果与测试记录见 `docs/A-A2.md`；本文件保留设计依据与已批准的补充条件。

## 1. 已核对的现状

- 基线全量回归：`785` 项，`OK (skipped=9)`；本机 Python 3.12.13。
- A1 已实现并合并：`career/materials/models.py` 的 `MaterialRecord` **不包含** `material_id` / `application_id`；其 `unsupported_statements` 是 A1 服务维护的内部字段。`MaterialService.update_draft/confirm` 都是对传入的**内存记录**做操作，不能把 HTTP 请求体直接当作记录。
- `career/db/` 目前不存在，契约第 5 章是待实现草案，不是既成实现。
- `career/workflows/` 已实现审批图、`SqliteSaver` 检查点、演示用 SQLite 业务仓储；`career/workflows/sqlite_stores.py` 明确是演示实现，`WorkflowStores` 的三个 Protocol 是 `ApprovalTaskSource` / `ApplicationStore` / `ReceiptStore`。本轮不改工作流。
- 已安装环境里**没有** `pymysql` / `sqlalchemy`；本机已安装 MySQL 8.0.44 客户端与服务端，但 Windows 服务当前因权限不可启动，验收时用同一安装目录的用户态实例（独立端口、独立临时数据目录）。
- 既有 SQLite 邮件/工作流仓储是各自模块的私有实现，不复用其底层连接；A2 不新增 SQLite 业务数据库，避免与 MySQL 形成第二套正式存储。

## 2. 设计目标与不做什么

目标：四张 MySQL 表、契约三个 Repository（Application / Material / Favorite）的内存实现与 MySQL 实现、`ApplicationService`，以及一个让 A3 不必信任客户端内存对象的材料记录管理服务。

不做：不改 A1 的 `career/materials/**`；不改 `career/workflows/**`；不改其他成员模块、公共模型、既有测试。不写 FastAPI 路由（A3），不做真实投递、不发邮件、不调用模型生成。不引入工作流检查点/回执的新持久化格式，不新增 Alembic/迁移框架或连接池框架。

## 3. 服务端可信记录边界（解决 A1 内存对象信任问题）

**唯一可信来源是服务端数据库（或同一服务进程内的 Memory 存储）。** 客户端只能提供记录标识和待编辑文本/确认操作，不能提供完整的 `MaterialRecord`、`MaterialDraft`、`ConfirmedMaterial`、`MaterialFact` 或 `unsupported_statements`。

具体落点：

1. 新增 `StoredMaterial(MaterialRecord)`（定义在 `career/db/models.py`），仅追加服务端元数据：`material_id`、`application_id`、`created_at`、`updated_at`。它是 `MaterialRecord` 的子类，所以 A1 的 `update_draft/confirm` 无需修改即可接收；实际返回的仍是 `StoredMaterial`，保留元数据。
2. `MaterialRepository.save(material, *, application_id)`：传入普通 `MaterialRecord` 时创建新工作区并生成 `material_id`；传入已有 `StoredMaterial` 时按 `material_id` 更新，忽略调用方给的 `created_at/updated_at`，保留服务端创建时间。新增 `get(material_id)` 返回 `StoredMaterial | None`。
3. 新增 `MaterialRecordService`（`career/db/service.py`），A3 只调用它，不直接拼装 A1 记录：
   - `generate(application_id, resume: ConfirmedResume, job: Job, material_type, *, consented=False) -> StoredMaterial`：校验投递记录存在且岗位 identity 与之一致，再调用 A1 `generate` 并保存；**不创建模型客户端以外的外部副作用**。
   - `get(material_id) -> StoredMaterial | None`。
   - `update_draft(material_id, content: str, *, resume: ConfirmedResume) -> StoredMaterial`：从仓储按 id 读出完整服务端记录，再调用 A1 `update_draft`，最后保存；`resume` 必须由 A3 从服务端已确认简历来源注入，不能取请求体里的任意对象。
   - `confirm(material_id, *, acknowledged=False) -> StoredMaterial`：只按 id 读取服务端记录并调用 A1 `confirm`，再保存。A1 的 `unsupported_statements` 随 `record_json` 原样保存在服务端，客户端无法清空它绕过确认门。
   - `list_by_application(application_id) -> list[StoredMaterial]`。
4. `confirm` 不读取新的简历或岗位；`resume_confirmed_at` 只来自服务端草稿。A1 的 `MaterialUnresolvedClaims` / `MaterialConfirmationRequired` 等错误原样向上抛，A2 不吞掉、不映射成 2xx。
5. A2 对 `Application` 边界同样收紧：`ApplicationService.create` 只接受 `Job`、`note` 与服务端可信的 `resume_confirmed_at`，由服务生成 `application_id`、UTC 时间、`draft` 状态和 `JobSnapshot`，**不接收客户端给的 `Application` / `JobSnapshot`**。收藏也应由 A3 用服务端 `Job` 构造 `JobFavorite`，不接收客户端 `JobSnapshot`（A3 实现时遵守）。
6. A2 不负责简历持久化、登录鉴权、HTTP 参数校验；它保证的是“通过 A2 服务写入/确认的记录，其可信版本在服务端”。A3 不得把客户端反序列化的 `StoredMaterial` 直接交给 A1 或 `save`。

## 4. 模型与 Repository 接口

### 4.1 模型（`career/db/models.py`）

按契约第 5.3 节实现：`ApplicationStatus`、`ApplicationSource`、`JobSnapshot`、`Application`、`ApplicationStatusEvent`、`JobFavorite`；字段名、枚举取值、默认值不变。为与 MySQL 列和内存实现严格一致，补充以下**长度/范围校验**（属实现约束，请一并确认）：

- `application_id` / `material_id` 最长 36；`user_id` 最长 64；`JobSnapshot.source` 最长 64，`source_job_id/title/company` 最长 255；`ApplicationStatusEvent.reason` 最长 500（契约列 `VARCHAR(500)`）。
- 所有时间字段必须是带时区时间；统一存 UTC，MySQL 用 `DATETIME(6)`，内存实现返回 UTC 时间。
- `StoredMaterial` 为 `MaterialRecord` 子类，追加 `material_id: str`、`application_id: str`、`created_at: AwareDatetime`、`updated_at: AwareDatetime`；`material_type`、`job_identity`、`revision`（兼作材料版本号）、`draft`、`confirmed`、`unsupported_statements` 全部取自 A1 记录。

### 4.2 错误（`career/db/errors.py`）

- 契约已有：`RepositoryError(Exception)`；`ApplicationDuplicateError`、`ApplicationTransitionError`、`RepositoryUnavailableError`（均继承 `RepositoryError`）。
- 建议补充两个可直接映射 404 的子类：`ApplicationNotFoundError(RepositoryError)`、`MaterialNotFoundError(RepositoryError)`。契约 9.1 未列“不存在”的持久化异常，但 A3 的 404 需要区分于 400 非法转换；`get` 仍然按契约返回 `None`。

### 4.3 `ApplicationRepository`（与契约 5.5 完全一致）

`create(application) -> Application`、`get(application_id, *, user_id='local') -> Application | None`、`list_by_user(*, user_id='local', status=None, limit=50, offset=0) -> list[Application]`、`update_status(application_id, to_status, *, reason='', occurred_at) -> Application`、`find_by_job(job_identity, *, user_id='local') -> Application | None`。

- `create`：服务负责构造记录；仓储只落库。唯一键 `(user_id, job_source, job_source_job_id)` 冲突 → `ApplicationDuplicateError`；主键重复 → `RepositoryError`。
- `list_by_user`：按 `updated_at DESC, application_id ASC` 稳定排序；`status` 为枚举或 `None`。
- `find_by_job`：解析 `<source>:<source_job_id>` 按唯一键查询；不存在返回 `None`。
- `MaterialRepository`：契约的 `save(material, *, application_id)` 与 `list_by_application(application_id)` 保留；返回实际类型为 `StoredMaterial`（`MaterialRecord` 子类）。**需确认的补充**：新增 `get(material_id)`；`save` 返回类型标注改为 `StoredMaterial`（对按 `MaterialRecord` 使用它的调用方向后兼容）。不新增按类型/版本查询、删除材料、批量接口。
- `FavoriteRepository`：与契约一致。`add` 建议**幂等**：同一 `(user_id, job_source, job_source_job_id)` 已存在时返回既有记录、不刷新 `created_at`（契约未定义重复收藏是否报错，也未有 `FavoriteDuplicateError`；若负责人希望报错再改）。`remove` 返回是否删除，`list_by_user` 按 `created_at DESC, source, job_source_id` 稳定排序。
- 列表 `limit` 必须为正整数、`offset >= 0`；非法值抛 `ValueError`，内存与 MySQL 一致。

### 4.4 `ApplicationService`（`career/db/service.py`，签名按契约 5.7）

`ApplicationService(repository: ApplicationRepository)`；`create(job: Job, *, note='', resume_confirmed_at=None) -> Application`；`submit(application_id) -> Application`；`transition(application_id, to_status: ApplicationStatus, *, reason='') -> Application`。

- `create`：只接受已实现的 `Job`，生成 UUID 字符串、UTC 时间和 `draft` 状态，来源默认 `manual`；不接收调用方记录 ID/状态/时间。重复同岗位由仓储抛 `ApplicationDuplicateError`。
- `submit` 就是 `draft -> submitted` 的语义别名，当前只做本地模拟状态，不触达任何外部平台（也不把来源伪造成 `external`）。
- `transition`：调用仓储原子更新；非法转换由仓储抛 `ApplicationTransitionError`；不存在抛 `ApplicationNotFoundError`。

## 5. 状态机与幂等/事务规则

| from | 允许 to |
|---|---|
| `draft` | `submitted`、`cancelled` |
| `submitted` | `interviewing`、`rejected`、`cancelled` |
| `interviewing` | `offered`、`rejected`、`cancelled` |
| `offered` / `rejected` / `cancelled` | 无（同状态重复请求除外） |

- 相同状态再次 `update_status` 是**幂等成功**：直接返回既有记录，不新增事件、不改 `updated_at`；即使该状态是终态或 `occurred_at` 不同也一样。
- 其他非法转换 → `ApplicationTransitionError`，不修改 `applications`，不写事件。
- 合法转换：在**同一数据库事务**中先 `SELECT ... FOR UPDATE` 锁行，再校验、更新 `status/updated_at`、插入唯一一条 `ApplicationStatusEvent`；任何一步失败整体回滚。
- 内存实现用一把共享的 `RLock` 完成同样的“检查→更新→追加事件”，返回深拷贝；非法/缺失场景同样不改变现有数据。
- 不实现并发重试、死锁自动重试、版本 CAS 或外部投递；这些属于后续联调/负责人 L4-C 的并发审批议题。
- 材料记录暂不引入乐观锁/版本 CAS：`save` 对同一 `material_id` 的并发更新采用最后写入生效，且 `save` 不得修改已有记录的 `application_id`。该限制留待后续联调处理。

## 6. MySQL 表结构（已获批准并实施）

四张表，`InnoDB`、`utf8mb4`、`utf8mb4_0900_ai_ci`（本机 MySQL 8.0.44；若验收环境为 5.7 需另行确认兼容排序规则）。与契约 5.6 相比做以下必要调整，均已于 2026-12-18 获批：

1. `materials` 改为“一条记录为一个材料工作区”：不再要求 `confirmed_at NOT NULL`，改为保存完整 `record_json`、可空的确认快照在 JSON 内，另存 `status` 与 `version`。这样草稿/已确认状态可在服务端持久化，`confirm` 可按 `material_id` 重新验证；不丢 A1 的 `facts`、`unsupported_claims`、`unsupported_statements`。
2. `materials` 去掉 `(application_id, material_type, version)` 唯一键：允许多次独立生成同类型材料（各自 `material_id`），每次编辑令 `version` 递增。
3. 事件索引补为 `(application_id, occurred_at, event_id)`；所有枚举列加 `CHECK` 约束；`status` 等派生列必须与内容一致，读取时校验。
4. 不增加 `resume_snapshots` / `job_refs` 表：岗位以内嵌 `job_snapshot_json` 为准；简历版本只存 `resume_confirmed_at`，简历正文不在 A2 范围。
5. 负责人补充要求：`application_id`、`user_id`、`job_source`、`job_source_job_id`、`material_id` 等身份键列使用 `utf8mb4_0900_bin`（区分大小写且 NO PAD），使唯一键/主键与 Python 字符串精确比较一致，避免 MySQL 默认 `utf8mb4_0900_ai_ci` 将大小写不同的岗位标识误判为同一岗位。

```sql
CREATE TABLE IF NOT EXISTS applications (
    application_id     CHAR(36)     COLLATE utf8mb4_0900_bin NOT NULL,
    user_id            VARCHAR(64)  COLLATE utf8mb4_0900_bin NOT NULL DEFAULT 'local',
    job_source         VARCHAR(64)  COLLATE utf8mb4_0900_bin NOT NULL,
    job_source_job_id  VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    job_title          VARCHAR(255) NOT NULL,
    job_company        VARCHAR(255) NOT NULL,
    job_snapshot_json  JSON         NOT NULL,
    status             VARCHAR(32)  NOT NULL,
    source             VARCHAR(32)  NOT NULL,
    resume_confirmed_at DATETIME(6) NULL,
    note               TEXT         NOT NULL,
    created_at         DATETIME(6)  NOT NULL,
    updated_at         DATETIME(6)  NOT NULL,
    PRIMARY KEY (application_id),
    UNIQUE KEY uk_application_job (user_id, job_source, job_source_job_id),
    KEY idx_application_status (user_id, status, updated_at),
    CONSTRAINT chk_applications_status CHECK (status IN ('draft','submitted','interviewing','offered','rejected','cancelled')),
    CONSTRAINT chk_applications_source CHECK (source IN ('manual','simulated','external'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS application_status_events (
    event_id       BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    application_id CHAR(36)     COLLATE utf8mb4_0900_bin NOT NULL,
    from_status    VARCHAR(32)  NULL,
    to_status      VARCHAR(32)  NOT NULL,
    reason         VARCHAR(500) NOT NULL DEFAULT '',
    occurred_at    DATETIME(6)  NOT NULL,
    PRIMARY KEY (event_id),
    KEY idx_event_application (application_id, occurred_at, event_id),
    CONSTRAINT fk_event_application FOREIGN KEY (application_id) REFERENCES applications (application_id),
    CONSTRAINT chk_event_from CHECK (from_status IS NULL OR from_status IN ('draft','submitted','interviewing','offered','rejected','cancelled')),
    CONSTRAINT chk_event_to CHECK (to_status IN ('submitted','interviewing','offered','rejected','cancelled'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS materials (
    material_id    CHAR(36)     COLLATE utf8mb4_0900_bin NOT NULL,
    application_id CHAR(36)     COLLATE utf8mb4_0900_bin NOT NULL,
    material_type  VARCHAR(32)  NOT NULL,
    version        INT UNSIGNED NOT NULL,
    status         VARCHAR(16)  NOT NULL,
    record_json    JSON         NOT NULL,
    created_at     DATETIME(6)  NOT NULL,
    updated_at     DATETIME(6)  NOT NULL,
    PRIMARY KEY (material_id),
    KEY idx_material_application (application_id, updated_at),
    CONSTRAINT fk_material_application FOREIGN KEY (application_id) REFERENCES applications (application_id),
    CONSTRAINT chk_materials_type CHECK (material_type IN ('resume_suggestion','cover_letter','greeting','application_email','self_intro','interview_prep')),
    CONSTRAINT chk_materials_status CHECK (status IN ('draft','confirmed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS job_favorites (
    user_id           VARCHAR(64)  COLLATE utf8mb4_0900_bin NOT NULL DEFAULT 'local',
    job_source        VARCHAR(64)  COLLATE utf8mb4_0900_bin NOT NULL,
    job_source_job_id VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    job_snapshot_json JSON         NOT NULL,
    created_at        DATETIME(6)  NOT NULL,
    PRIMARY KEY (user_id, job_source, job_source_job_id),
    KEY idx_favorite_user (user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

`chk_event_to` 不加 `draft`：事件只在离开 `draft` 或后续转换时产生。`materials.status` 取值 `draft/confirmed`，由服务端记录 `confirmed is not None` 派生，读取时校验；`version` 等于 A1 `MaterialRecord.revision`。实际执行脚本是 `career/db/schema.sql`。

## 7. 依赖与连接方案

**新增运行时依赖：`pymysql>=1.1,<2`**（获批并由负责人授权更新 `pyproject.toml` 与 `uv.lock`；仅此一个，不引入 SQLAlchemy、迁移框架或连接池库）。

- `career/db/session.py`：`MySQLConfig`（`CAREERFLOW_MYSQL_HOST/PORT/USER/PASSWORD/DATABASE`，密码不出现在 repr/日志）+ `MySQLDatabase` 上下文事务；每次操作开独立连接，`autocommit=False`，显式 commit/rollback，关闭连接；连接失败/断连映射 `RepositoryUnavailableError`，其他数据库错误映射 `RepositoryError`。
- 所有 SQL 使用 `%s` 参数；不拼接用户值。表名/列名为固定常量。
- MySQL 与内存实现同语义：唯一键重复→`ApplicationDuplicateError`；缺记录→对应 `NotFoundError`；非法转换→`ApplicationTransitionError`；时间统一 UTC。
- 测试开关沿用 `RUN_MYSQL_TESTS=1`，默认跳过。真实测试只允许在库名以 `_test` 结尾的库上清表，防误删业务库；测试用的临时 MySQL 用户态实例不写入仓库。

## 8. 与负责人持久化工作流/演示 SQLite 的边界

- **不重做检查点**：LangGraph 用已有 `SqliteSaver`，A2 不存图状态、不建 `checkpoints` 表。
- **不重做回执幂等**：`MemoryReceiptStore` / `SqliteReceiptStore` 及 `task_id` 唯一约束仍是演示/工作流侧实现；A2 不新增回执表、不修改 `ApprovalNodes` 的校验逻辑。
- **不把演示库当正式实现，也不让正式 `career/db` 暗中回退到 SQLite**：A2 的正式持久化为 MySQL；内存实现只用于测试和显式内存装配。
- **供 L4-C 接入的稳定事实**：`application_id` 稳定且全局唯一；`Application.status` 与工作流 `DRAFT_STATUS = 'draft'` 取值一致；`StoredMaterial.material_id` 稳定，`revision` 在每次草稿修改后单调 +1（确认本身不改 revision），可作为未来审批记录里的材料版本；状态转换的行锁 + 同事务事件为后续并发审批提供真实事务基础。
- **不擅自承诺直接替换**：负责人现有 `ApplicationStore.get` 返回的是 `ApplicationState(application_id, status, material_version)`，而 A2 契约的 `ApplicationRepository.get` 返回完整 `Application`，且契约的 `Application` 没有 `material_version` / `material_id` 绑定字段。A2 不复制这套 view、不修改 `career/workflows/**`；L4-C 如需接入，应在负责人一侧加薄适配器或更新协议，明确“当前关联的材料版本”取自哪个 `material_id`（多种材料类型时 A2 不会猜）。本轮只交付上述底层事实，不提前实现 L4-C，也不改演示 CLI。

## 9. 实施与测试计划

新增：`career/db/{__init__,errors,models,repositories,memory_repository,mysql_repository,session,service}.py`、`career/db/schema.sql`；`tests/test_db.py`（内存/服务/状态机/信任边界）、`tests/test_db_mysql.py`（真实 MySQL，默认跳过）；`docs/A-A2.md`（完成报告）。不修改公共文件、其他成员模块、既有测试。

只测核心：
1. 内存 Repository CRUD、重复投递唯一约束、列表过滤/排序、收藏幂等增删；`Application` 创建快照与非法输入。
2. 状态转换：合法链、非法转换数据不变、同状态幂等不写重复事件、终态拒绝。
3. `MaterialRecordService`：生成→服务端存储→编辑（revision+1、确认失效）→确认；篡改客户端副本不改变服务端记录；非法/未确认/未解决断言错误透传；无依据草稿不改库。
4. 真实 MySQL：`schema.sql` 从空库成功执行；核心 CRUD 与唯一键；合法/非法/幂等状态转换与事件行数；事务回滚；材料草稿/确认持久化、跨新连接读取；一次“创建投递 → 保存材料 → 提交 → 面试”的代表性验收。
5. 全量回归不少于基线 785 项，无失败；MySQL 测试默认跳过不计入通过；最终报告实际运行数与真实库结果。

## 10. 审批记录（2026-12-18 已确认）

1. 第 6 节四表结构（含 `materials` 工作区 JSON 方案与去掉旧唯一键）已获批。
2. 新增 `pymysql>=1.1,<2` 已获批，并授权本次更新 `pyproject.toml` 与 `uv.lock`。
3. 契约补充已获批：`StoredMaterial`、`MaterialRepository.get` 与 `StoredMaterial` 返回类型、`MaterialRecordService`、`ApplicationNotFoundError` / `MaterialNotFoundError`、`FavoriteRepository.add` 幂等，以及第 4.1 节长度约束。
4. 第 8 节边界已获批：本轮不接 L4-C、不修改 `career/workflows/**`。
5. 负责人补充条件：身份键列区分大小写以对齐 Python；已有材料不得经 `save` 重绑到其他投递记录；材料并发更新暂不引入复杂机制，仅记录限制。均已在实现落实。

# A4 实现说明：求职材料页面与投递记录页面

开工基线：`main @ d98609a`（PR #20 A3 已合并）；分支：`feat/a4-pages`。本轮只完成两个 Streamlit 页面与其关键测试；页面注册和 Agent 主线集成留给负责人。

## 1. 交付范围

新增：
- `career/business_state.py`：两个页面共用的会话业务仓储/服务入口 `get_business_services()`，以及只读的会话数据收集助手。
- `career/materials_page.py`：`render_materials_page()` 求职材料页面。
- `career/application_page.py`：`render_application_page()` 投递记录页面。
- `tests/test_materials_page.py`：2 项材料页面 AppTest。
- `tests/test_application_page.py`：1 项投递页面 AppTest。
- `tests/test_application.py`：1 项两页面共享仓储的完整业务闭环 AppTest。
- `docs/A-A4.md`。

未修改：`app.py`、`career/agent_tools/**`、`agent/**`、`career/materials/**`、`career/db/**`、`career/api/**`、`career/workflows/**`、其他成员模块、公共模型、`docs/team/**`、既有测试与依赖文件；未跟踪的 `study_tool_loop.py` 保持不动。

## 2. 两个页面共用同一份业务仓储

```python
# career/business_state.py
BUSINESS_SERVICES_KEY = "a4_business_services"

def build_business_services(*, material_service=None) -> BusinessServices:
    database = MemoryDatabase()
    application_repository = MemoryApplicationRepository(database)
    material_repository = MemoryMaterialRepository(database)
    return BusinessServices(
        applications=ApplicationService(application_repository),
        materials=MaterialRecordService(
            material_repository, application_repository, material_service=material_service
        ),
    )

def get_business_services() -> BusinessServices:
    services = st.session_state.get(BUSINESS_SERVICES_KEY)
    if not isinstance(services, BusinessServices):
        services = build_business_services()
        st.session_state[BUSINESS_SERVICES_KEY] = services
    return services
```

- 唯一键 `a4_business_services`：首次访问创建且只创建一次；页面切换/普通重跑不替换。
- 一套 `MemoryDatabase` 同时交给 `MemoryApplicationRepository` 与 `MemoryMaterialRepository`，因此材料页生成的记录、投递页创建的状态及两页查询共用同一状态并满足 A2 外键关系。
- 两页都直接调用 A1/A2 Service，不绕行 HTTP；没有各自创建 `MemoryDatabase` 或 Repository。
- `DEFAULT` 之外未接入 MySQL 或新表；生命周期限于当前浏览器会话，刷新/新会话/重启会清空（与 B4 会话仓储一致）。

## 3. 复用的会话数据（不新增可信来源）

| 数据 | 来源（只读） | 用途 |
|---|---|---|
| 已确认简历 | `st.session_state["resume_record"].confirmed`（仅 `ConfirmedResume` 实例） | 材料生成/编辑重新核验的简历版本；投递记录只记 `confirmed_at` |
| 手动导入岗位 | `st.session_state["manual_job_store"].jobs`（`ManualJobStore`） | 两个页面的目标岗位下拉 |
| 岗位搜索结果 | `st.session_state["job_search_state"].results[*].jobs` | 两个页面的目标岗位下拉 |
| 临时表单/提示 | 各页面 `a4_*` 会话键 | 仅 UI 状态，不是业务事实 |

`collect_session_jobs()` 按“手动导入库 → 搜索结果”顺序读取并深拷贝 `Job`，按 `job.identity` 去重；没有岗位时页面显示引导文案并禁用提交。未确认简历草稿不会被使用。

## 4. 两个页面的行为

### 4.1 `career/materials_page.py`

1. 选择当前会话的已确认简历（只读摘要：姓名、确认时间）、目标岗位、六类材料类型之一。
2. 页面按所选岗位 `job.identity` 在共享 A2 仓储查已有投递记录；材料必须归属投递记录，若无匹配投递则显示引导并禁用授权/生成。**不会自动创建投递记录**（跨模块自动编排属负责人工作流，不在页面实现）。
3. 显式勾选授权复选框（键绑定简历确认时间 + 岗位 + 材料类型；切换任一输入需重新勾选），点击“生成材料草稿”调用 `MaterialRecordService.generate(application_id, resume, job, material_type, consented=True)`；模型只在该按钮点击后调用。
4. 展示当前投递的全部材料记录供选择；记录展示草稿修订、生成时简历确认时间、完整事实依据（statement / resume_field / 原文 evidence / 来源标记）。
5. 存在 `draft.unsupported_claims` 时以 `st.error` 显著警告逐条展示 statement、对应字段、原文证据，并禁用确认框/确认按钮；没有警告时也提示仍需人工核对。
6. “材料正文（可编辑）”文本域 + “保存修改并重新核验”调用 `MaterialRecordService.update_draft(material_id, content, resume=当前已确认简历)`；修订递增、确认失效、无依据断言由 A1 服务重建，页面只展示服务结果。若当前简历确认时间与草稿不匹配，页面禁用编辑/确认并提示重新生成（服务层仍会拒绝）。
7. 勾选“我已逐条核对材料正文与事实依据，确认生成不可变快照”后，“确认材料并生成快照”调用 `MaterialRecordService.confirm(material_id, acknowledged=True)`；成功后只读展示确认时间、简历版本、岗位身份、正文与快照事实。
8. 页面显式说明：本地材料确认不会投递或发送邮件。

### 4.2 `career/application_page.py`

1. 从同一岗位集合选择目标岗位，填写可选备注（≤2000 字），页面展示将记录的当前已确认简历确认时间（无确认简历也可创建草稿但不关联版本）；点击“创建投递记录（本地模拟）”调用 `ApplicationService.create(job, note=..., resume_confirmed_at=...)`。重复同岗位由 A2 抛 `ApplicationDuplicateError`，页面展示受控错误、不新增记录。
2. 投递列表按更新时间倒序；状态下拉（全部/草稿/已提交（本地模拟）/面试中/已录用/已拒绝/已取消）直接传给 `ApplicationService.list_by_user(status=..., limit=100)`。
3. 每张投递卡片显示岗位快照（标题/公司/城市/岗位身份）、状态徽章、来源、创建/更新/简历确认时间、备注和“本地模拟、不向平台提交/不发邮件”说明。
4. 状态推进按钮根据 A2 单一状态机常量 `ALLOWED_TRANSITIONS` 渲染当前可推进目标，点击调用 `ApplicationService.transition(application_id, target, reason="页面手动推进（本地模拟）")`；页面不复制转换表，不提供外部投递。
5. 每条投递卡片包含“查看关联材料（N）”折叠区，调用 `MaterialRecordService.list_by_application(application_id)` 展示每份材料的类型、草稿/确认状态、版本、正文、无依据断言数量/事实数量与确认时间；只读，不修改材料。

## 5. 页面注册与负责人集成点（本轮未改主线）

- 负责人接入 `app.py` 导航时：`from career.materials_page import render_materials_page`、`from career.application_page import render_application_page`，按 B4 方式增加两个 `st.Page(...)` 即可；页面内部不依赖具体导航位置。
- 页面状态键 `a4_business_services` 自动初始化；若负责人要把 A2/A3 Agent/HTTP 与页面接到同一业务仓储，可从 `career.business_state.get_business_services()` 取这份实例，或按需准备共享内存/A2 MySQL 装配。
- 本轮未修改 `ReactAgent`、`ToolSessionStore`、`CareerFlow Agent` 授权同步或导航；这些仍由负责人集成。

## 6. 测试结果

- `uv run python -m unittest tests.test_materials_page -v` → **Ran 2 tests in 1.364s / OK**：
  生成→展示有效事实/无依据断言（`st.error` 显著提示、确认控件禁用）→编辑删除无依据断言并重核验（revision 0→1、警告清空、仍为草稿）→勾选确认→只读快照；以及无关联投递时禁用生成并提示，不绕过 A2 直接调用 A1。
- `uv run python -m unittest tests.test_application_page -v` → **Ran 1 test in 1.123s / OK**：
  同时读取手动导入库与搜索结果两个岗位；创建本地模拟草稿、重复同岗位受控报错不变更仓储、第二个岗位创建、草稿→已提交→面试中按钮推进、按状态筛选空/单条结果、关联材料为空提示。
- `uv run python -m unittest tests.test_application -v` → **Ran 1 test in 1.174s / OK**：
  两个页面在同一 AppTest 会话运行：投递页创建 → 材料页解锁/显式授权/生成（含警告）→编辑重核验 → 确认快照 → 投递页查看同一关联材料 → 推进本地模拟状态到面试中；断言 `a4_business_services` 始终为同一实例，确认材料仍绑定同一 `application_id`，未调用真实模型/网络。
- 最终全量回归：`uv run python -m unittest discover -s tests` → **Ran 834 tests in 31.264s / OK (skipped=16)**。
  新增 4 项页面/闭环测试全部通过；`skipped=16` 为 7 项 A2 真实 MySQL 测试（`RUN_MYSQL_TESTS` 未开）与 9 项既有真实模型/外部开关项，跳过的测试不计为通过；无既有测试被删除或弱化。

## 7. 已知限制

- 页面业务仓储复用 B4 I1 的会话内存模式：同一浏览器会话内跨页共享，刷新/关闭或进程重启后清空；未接入 A2 MySQL 持久化，也未新增数据库。
- 材料页要求先存在匹配岗位的投递记录（材料归属投递），不自动创建投递；未满足时仅显示引导。
- 当前会话没有已确认简历或当前确认版本与草稿生成时不一致时，页面不会生成/编辑/确认；需先完成/恢复对应已确认简历或重新生成材料。
- 页面维持本地单用户模型和 `local` 默认用户；未新增认证、多用户切换、并发编辑控制或冲突重试。
- 默认 `MaterialService()` 的实际生成仍受 A1 模型配置与外部 API 限制；本轮验收使用 Fake Model，没有执行真实模型页面验收（A1 已有真实模型模块验收）。
- 未修改 `app.py` 导航并注册两个页面，也未连接 Agent 工具的可信会话同步；均按任务要求留给负责人。
- 未实现材料历史版本列表、删除/归档或外部投递；这些不属于 A4 页面范围。

## 8. 六项可维护性说明

| 项 | 说明 |
|---|---|
| 架构理由 | 新增 `business_state.py` 作为页面组合根，两个页面都用同一个 A2 服务/仓储；页面只做控件、浅展示和调用 Service，不重复 A1/A2 的校验/状态机/持久化。 |
| 模式理由 | 复用 I1 的 `st.session_state` 单实例模式；可信输入只读现有会话状态；显式授权键与简历版本/岗位/材料类型绑定，重新确认/换岗后自动失效。 |
| 入口 | `render_materials_page()`、`render_application_page()`；共享服务入口 `get_business_services()`；材料/投递/状态全部走 A1/A2 Service。 |
| 扩展方式 | 页面注册只需在导航加两个 `st.Page`；新增关联材料类型/状态时由 A2 模型/常量驱动展示；可替换 `build_business_services(material_service=...)` 注入替身。 |
| 测试方式 | 页面用 AppTest 驱动真实脚本、合成简历/导入岗位/搜索结果/Fake Model；仅 4 项关键测试，不需要外部服务。 |
| 省略的设计 | 不引入新框架/数据库/认证/缓存/API客户端；不做自动投递创建、自动填表、跨会话共享、页面级业务规则复制、Agent/导航改动。 |

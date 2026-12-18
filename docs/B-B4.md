# B4：邮件与日程页面、合成数据联调说明

> 任务归属：组员 B。分支：`feat/b4-pages`；基线：最新 `main @ c5d81c2`（PR #15 已合并，B2 已进入 main）。
> 范围：B4 邮件页面、日程页面及页面级基础业务链路；不实现 Agent 决策、动态重规划、自动改期、真实邮件发送，不重构已验收的 B1/B2/B3 模块。

## 1. 交付范围

| 文件 | 状态 | 职责 |
|---|---|---|
| `career/mail_page.py` | 新增 | 邮件页面：配置状态、手动只读同步、邮件列表、事件与证据展示、待核对区域、认知识别授权、“填入日程草稿”交接 |
| `career/mail_recognition_service.py` | 新增 | B4 识别授权门：严格检查 `consented is True` 后委托 B2 `MailEventService.extract`，不重复识别逻辑 |
| `career/schedule_page.py` | 新增 | 日程页面：增删改查、冲突检测、空闲时段查询，全部调用 B3 `ScheduleService` |
| `tests/test_mail_page.py` | 新增 | AppTest 邮件页与跨页流程、授权门测试（合成邮件/模型/IMAP 替身） |
| `tests/test_schedule_page.py` | 新增 | AppTest 日程页增删改查、冲突与空闲查询测试 |
| `docs/B-B4.md` | 新增 | 本说明 |

未修改公共入口 `app.py`、`config.py`、`.env.example`、`pyproject.toml`、`uv.lock`、`docs/team/`、已验收的 B1/B2/B3 源码或既有测试；没有新增依赖，沿用现有 Streamlit 页面风格与 `career/ui.py` 的 `md()`。

### 公共入口注册（需负责人完成）

`app.py` 属负责人公共入口，本分支未改动。合并后请负责人在 `app.py` 注册两页（示意）：

```python
from career.mail_page import render_mail_page
from career.schedule_page import render_schedule_page
# pages 列表追加：
st.Page(render_mail_page, title="邮件", icon=":material/mail:"),
st.Page(render_schedule_page, title="日程", icon=":material/calendar_month:"),
```

两页共用同一浏览器会话：邮件页产生的日程草稿通过 `st.session_state["b4_schedule_draft"]` 交给日程页，日程页只在用户手动提交时调用 `ScheduleService.create`。

## 2. 业务流程

### 2.1 邮件页面

1. **配置状态**：读取 B1 私有 `MailSettings`；已配置时显示只读 TLS IMAP、账户 ID、文件夹名，不显示用户名/授权码/密码；未配置或配置无效时只展示本地已有邮件，禁用同步按钮。
2. **手动同步**：仅已配置时可点击，创建 B1 `ImapMailProvider`（只读 EXAMINE，不改变已读、不删除）与 `MailSyncService`，使用 B1 `SqliteMailRepository` 落库；展示 `fetched/new_messages/duplicates/parse_failed/cursor_advanced_to`、游标阻塞、UIDVALIDITY 重扫等结果；连接/协议失败返回安全错误，不写邮箱。
3. **邮件列表**：读取 `SqliteMailRepository.list_messages()`，展示主题、发件人、收件时间、文件夹、读取时已读状态、附件标记、Message-ID/UID；正文放在折叠区用 `st.text` 纯文本展示（不渲染 HTML、不打开链接、没有发送/删除/标已读入口）。
4. **授权与事件识别**：每封未识别邮件有独立复选框“我明确授权将本邮件内容发送给外部模型用于招聘事件识别”，未勾选或正文为空时“识别招聘事件”按钮禁用；页面说明发送给哪个模型。点击后调用 B4 `MailEventRecognitionService.extract(message, consented=consent)`，内部用 `consented is not True` 严格判定，未授权时抛出 `MailRecognitionConsentRequired`，**不会调用 B2 服务或模型**；授权后原样委托 B2 `MailEventService.extract` 完成结构化识别、证据校验与幂等落库。
5. **事件展示**：按来源邮件分组展示事件类型、状态（`已抽取` / `待人工核对` / `已关联`）、公司、岗位、活动时间、截止时间、地点；折叠区展示字段值、`evidence` 原文逐字片段、`warnings`、事件 ID/序号/邮箱/抽取时间。模型异常显示安全错误且不丢邮件，可稍后重试。
6. **待核对区域**：单独汇总 `NEEDS_REVIEW` 事件及来源邮件、缺失字段提示，明确提示待核对事件不会自动创建或修改日程。
7. **填入日程草稿**：每个事件可点击“填入日程草稿（需在日程页确认保存）”；只把标题、类型、日期、开始时间、地点、备注写入 `st.session_state["b4_schedule_draft"]`，**不会调用 `ScheduleService`、不会创建或修改日程**。结束时间不自动推断，留空交用户填写。

### 2.2 日程页面

1. 复用 B3 `MemoryScheduleRepository`（保存在当前浏览器会话 `st.session_state`）与 `ScheduleService`；页面不实现冲突/空闲算法。
2. **增删改查**：创建表单（标题、类型、可移动性、开始/结束日期时间、地点、备注）通过 `ScheduleService.create`；每条日程的折叠编辑表单通过 `ScheduleService.update`；删除按钮通过 `ScheduleService.delete`；列表通过 `ScheduleService.list_between` 按开始时间展示。时间输入按 `Asia/Shanghai` 解析，校验与错误由 B3/Pydantic 负责并显示安全错误。
3. **时间冲突检测**：输入窗口与缓冲分钟数，调用 `ScheduleService.check_conflicts(window, buffer_minutes=...)`；显示“实际重叠（OVERLAP）”的重叠区间/秒数，或“缓冲不足（BUFFER_VIOLATION）”的真实间隔、要求缓冲与不足秒数；只报告事实，不选择优先级、不移动日程。
4. **空闲时段查询**：输入窗口、最短空闲分钟数、缓冲分钟数，调用 `ScheduleService.find_free(...)`；按时间顺序展示起止时间与秒数/分钟数，不做推荐排序。
5. 日程发生新增/修改/删除后清除页面上旧的冲突/空闲查询结果缓存，避免展示过期事实。

### 2.3 页面基础业务链路

`邮件页只读同步（B1） → 用户逐封授权 → 事件识别与证据校验（B2） → 用户点击填入日程草稿 → 日程页预填表单（结束时间留空，不编造） → 用户补全并点击“添加日程” → B3 ScheduleService.create → 冲突/空闲查询`。

模型识别结果只作为展示/草稿来源；任何日程写入都必须经过用户在日程页的显式提交。

## 3. 核心模型与接口

- `render_mail_page()`：`career/mail_page.py`，无参数页面入口，负责 B1/B2 服务装配、会话状态与展示。
- `MailEventRecognitionService.extract(message, *, consented=False) -> list[JobMailEvent]`：`career/mail_recognition_service.py`，B4 授权门；`MailRecognitionConsentRequired(ValueError)` 为未授权错误。
- `render_schedule_page()`：`career/schedule_page.py`，无参数页面入口，使用 B3 `ScheduleService` / `MemoryScheduleRepository`。
- 会话键：`b4_schedule_draft`（跨页草稿，仅 UI 数据）、`b4_schedule_repository`（当前会话日程仓储）。
- 复用模型/接口：`MailSettings`、`ImapMailProvider`、`MailSyncService`、`SqliteMailRepository`、`SqliteMailEventRepository`、`MailEventService`、`JobMailEvent`、`MailEventType`、`MailEventStatus`、`ScheduleService`、`ScheduleItem`、`TimeRange`、`ConflictCheckResult`、`FreeSlot`、`MemoryScheduleRepository`。

## 4. 测试结果

仅使用合成数据：虚构公司“青禾合成科技有限公司/云杉合成数据有限公司”、岗位“后端开发实习生/数据分析实习生”、发件域名 `example.invalid`、虚构测试邮箱配置对象与 `FakeMailProvider`/模型替身；不访问真实邮箱、真实模型或网络。

命令：`.venv\Scripts\python.exe -m unittest tests.test_mail_page tests.test_schedule_page -v`

结果：**Ran 4 tests in 1.838s — OK**（4 通过，0 failure/error，0 skipped）。覆盖：

- 邮件页未配置状态：禁用同步、不联网，可展示本地预置邮件与 `NEEDS_REVIEW` 事件、原文证据和缺失提示；
- 邮件页已配置流程：通过 `FakeMailProvider` 同步 2 封合成邮件 → 未勾选授权时模型调用次数为 0 → 勾选后识别面试邀请并展示时间/证据 → 第二封未知事件进入“待核对事件”区域；
- 跨页业务链路：点击“填入日程草稿”后 `MemoryScheduleRepository` 仍为空、结束时间为空；日程页预填开始日期/时间，用户补填结束时间并点击“添加日程”后只生成 1 条 `interview` 类型日程，保留来源邮件事件备注；
- 授权门：`consented` 为 `False/None/"yes"/1` 均抛 `MailRecognitionConsentRequired` 且模型调用为 0，严格 `True` 才委托 B2；
- 日程页：新增两条合成日程 → 编辑标题/备注 → 删除一条；缓冲 15 分钟时 `09:00–10:00` 与 `10:10–11:00` 报告 `BUFFER_VIOLATION`（间隔 600 秒、要求 900 秒、不足 300 秒，不伪造重叠）；09:00–12:00 空闲查询在缓冲 15 分钟下返回 11:15–12:00（2700 秒）。

**未执行**：真实邮箱收件验收（当前无可用专用测试邮箱，B1 真实接入仍保持待验状态，不阻塞页面）；真实模型测试；全量回归。按本轮“仅执行核心流程测试和必要的页面验证，不穷举测试、不重复执行全量测试”要求未重跑存量测试套件。

## 5. 已知限制

1. **真实邮箱接入待验**：页面已实现 B1 服务接线和未配置安全状态，并用合成 `FakeMailProvider` 验证手动同步与列表；未用真实测试邮箱实际点击同步，真实 IMAP 服务器差异待后续凭据可用时联调。
2. **日程仅当前浏览器会话**：B3 当前只有 `MemoryScheduleRepository`；刷新页面/新浏览器会话后日程不保留，没有新增持久化实现或数据库迁移。
3. **授权门在 B4 包装服务**：已验收的 B2 `MailEventService.extract` 未重构；B4 页面调用 `MailEventRecognitionService` 严格检查授权。其他代码若直接调用 B2 `extract`，需自行保证已获授权。
4. **公共入口待负责人注册**：`app.py` 属负责人，本分支未改；需负责人将两页加入导航后才能在完整应用中直接打开。
5. **页面未提供候选时段与优先级**：本轮按任务列出的邮件页展示/识别、日程 CRUD/冲突/空闲查询实现；不提供候选时段推荐 UI、不按类型/可移动性推断优先级，也不自动改期。
6. **范围外未做**：Agent 决策、动态重规划、自动改期、真实邮件发送/回复/删除/标已读，`OFFER`/`REJECTION` 页面处理，附件解析、HTML 渲染、多用户鉴权。

## 6. 六项可维护性说明

1. **为什么采用当前架构**：页面层只负责控件、输入收集、会话状态和展示；同步/识别/证据校验/幂等落库复用 B1/B2 的 `Service`/`Repository`；日程规则和冲突/空闲计算复用 B3 `ScheduleService`；B4 仅新增一个很薄的授权门 `MailEventRecognitionService` 解决“模型调用前必须显式授权”的边界，未复制任何业务算法。
2. **为什么需要/不需要设计模式**：不引入新框架或复杂模式；沿用项目已有的 Service/Repository 分层和 Streamlit session_state 页面装配方式。授权门是单个约 30 行的委托类，只承担 B4 授权边界，避免修改已验收 B2 模块；测试通过模块替换/服务替身注入 `FakeMailProvider`、模型替身与临时 SQLite。
3. **核心入口**：`render_mail_page`（`career/mail_page.py`）；`MailEventRecognitionService.extract`（`career/mail_recognition_service.py`）；`render_schedule_page`（`career/schedule_page.py`）；日程草稿键 `b4_schedule_draft`。
4. **扩展方式**：新增事件类型时在 `EVENT_TYPE_LABELS` 增加展示标签并同步 B2 枚举；新增日程类型/可移动性时在 `KIND_LABELS`/`FLEXIBILITY_LABELS` 增加映射；给日程接入持久化时实现 B3 `ScheduleRepository` 并在页面初始化处替换 `MemoryScheduleRepository`；新增邮箱 Provider/布局不需要改页面调用的同步/识别入口。
5. **当前限制**：见第 5 节（真实邮箱待验、日程仅内存会话、app.py 待负责人注册、授权门需经 B4 包装入口调用、未做候选时段 UI）。
6. **主动省略的复杂设计**：不重建同步/识别/冲突/空闲算法；不实现自动创建日程、自动改期、Agent 工具、消息队列、后端 API、日程数据库迁移、复杂 UI 主题或前端框架；不使用 HTML 渲染邮件正文，不做附件解析或链接抓取。

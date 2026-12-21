# P6-A：真实环境补验与可重复演示准备

> 分支：`feat/p6a-demo-preparation`，从负责人合并 PR #28 后的 `origin/main @ cf5304f` 创建。
> 本轮不进入 P6-B、不做前端改造、不合并 PR。初版未修改业务代码；审查补充只做了 `app.py` 中“已确认手动岗位进入既有 Agent 岗位状态”的最小内存接线（第 10 节），并新增合成演示初始化/启动包装、合成数据资产、离线回归与文档。
> 文档不记录任何真实密钥、授权码、邮箱地址或个人绝对路径；邮件与简历样例均为明确标记的合成数据。

## 1. 结论

- **真实 IMAP 通过**：使用负责人提供的测试邮箱和专用文件夹 `CareerFlow-P6A-Test`，真实 IMAP over SSL 只读同步两封明确标记“合成验收、非真实招聘方”的邮件；验证了首次同步、增量同步、正文落库/页面读取、真实模型招聘事件识别（面试邀请、改期通知）以及重复同步幂等。
  原始 `INBOX` 含大量个人邮件，产品没有同步它。验收脚本通过测试邮箱 SMTP 自发自合成邮件后只将合成邮件复制到专用文件夹；产品只对专用文件夹执行只读 IMAP。
- **OfferDao 真实查询通过**：与本地 Job Radar 快照一起执行一次 `JobService` 双源查询；两源均为 `ok`，各 5 条；OfferDao 仅 1 次 HTTP 200（`X-API-Version: v1`），无重试。
- **合成 PDF 简历实际页面链路通过**：上传、解析、同意后真实模型提取、人工勾选确认在真实 Streamlit 页面完成；不包含任何真实个人隐私。
- **Embedding / RAG / 长期记忆冒烟通过**：已有有效三项 `EMBEDDING_*` 配置，使用独立临时 Chroma 目录做一次少量合成数据冒烟，未写入已有向量库。
- **可重复演示准备好**：`career.demo_seed` 初始化独立 MySQL 演示库、独立运行目录和合成邮件/事件/日程/简历；`demo/demo_app.py` 在隔离环境启动页面，并在启动前校验数据库侧 `p6a_demo_seed_meta`。审查补充提供 5 条合成手动岗位，演示中启用 OfferDao/JobRadar，走通“简历 → 岗位匹配 → 材料生成 → 审批 → 模拟投递”的离线可复现主线（见第 10 节）。
- 初版未发现需要修改业务代码的新增业务缺陷；审查补充只加了手动岗位进入既有 Agent 工具状态的内存接线，未改匹配逻辑。没有运行 L6 全部真实模型调用或全部真实 MySQL 专项测试。

## 2. 真实 IMAP 验收（2026-12-21 上午，Asia/Shanghai）

### 2.1 隔离与测试邮件

- 初始检查 `INBOX` 存在数百封历史个人邮件（仅读取过邮件头元数据、没有用产品同步，也未保存这些邮件）。为避免把个人邮件写入应用数据库，没有把 `INBOX` 当作已验证收件箱。
- 在测试邮箱新建专用文件夹 `CareerFlow-P6A-Test`；使用负责人提供的测试邮箱认证，经 `smtp.qq.com:465` SSL 自发自两封合成邮件，然后只将这两封合成邮件复制到该文件夹。产品验证只在独立邮件库 `.runtime/p6a/real/imap/mail.db` 上进行，原默认邮件库未参与。
- 邮件主题、正文首行、虚构公司、虚构岗位均带“P6-A 合成验收 / 合成演示 / 虚构 / 非真实招聘方 / 请勿回复”标记；发件人是测试邮箱自身，不是任何真实招聘方。
- 发件/复制属于验收环境准备（脚本在忽略的运行目录，不在产品内），产品的同步、正文读取、事件识别不发送/删除/改已读。

### 2.2 首次同步、正文与事件识别

- 专用文件夹初始只有 1 封合成邀请（文件夹 UID 2，UIDVALIDITY `1797813870`）。页面显示“邮箱配置状态：已配置（只读 TLS IMAP）…文件夹：CareerFlow-P6A-Test”，本地初始 0 封。
- 在真实页面点击“立即同步邮箱（只读）”，页面结果：**本次读取 1 封，新入库 1 封，重复 0 封，解析失败 0 封；游标推进到 UID 2**。
- 隔离 SQLite 核对：`mail_messages` 1 条，`uid=2`、文件夹 `primary/CareerFlow-P6A-Test`、读取时已读状态为否、无附件；`body_text` 为 261 字符，完整包含“虚构公司：青禾合成科技有限公司”“虚构岗位：后端开发实习生（AI方向）”“面试时间：2026-12-24 14:00（北京时间）”“面试地点：线上会议（合成）”等正文。页面可展开查看邮件正文。
- 在邮件页勾选该邮件的事件识别授权后点击“识别招聘事件”，真实模型（`deepseek-flash`，仅一次必要调用）识别结果：事件类型 **面试邀请**、公司 **青禾合成科技有限公司**、岗位 **后端开发实习生（AI方向）**、活动时间 **2026-12-24 14:00 +0800**、地点 **线上会议（合成）**、状态 **已抽取**。事件 ID `0ffaf24f-a05a-4fe3-9c49-397426687f93`。
- 事件 5 个字段的 `evidence` 均为邮件正文逐字片段（`event_type/company/position/location/event_time`），程序核对全部为真；无 `stale` 冲突证据。

### 2.3 增量同步与改期通知识别

- 首次同步和识别完成后，再发送第二封合成改期通知并复制到同一专用文件夹（文件夹 UID 3）。页面再次点击“立即同步邮箱（只读）”：**本次读取 1 封，新入库 1 封，重复 0 封，解析失败 0 封；游标推进到 UID 3**；本地已保存 2 封邮件。
- 新邮件正文 278 字符；页面勾选该邮件识别授权后调用真实模型：事件类型 **改期通知**、公司 **青禾合成科技有限公司**、岗位 **后端开发实习生（AI方向）**、活动时间 **2026-12-25 10:00 +0800**、地点 **线上会议（合成）**、状态 **已抽取**。事件 ID `aa56ac7d-f3ef-4b0e-a60b-00413eff7904`。5 个 `evidence` 字段同样均为正文逐字片段并核对通过（其中 `event_time` 是“现改期至：2026-12-25 10:00（北京时间）”）。
- 再次点击同步：页面显示“**邮箱当前没有新邮件；游标保持在 UID 3**”；SQLite 中邮件 2 封、事件 2 条、游标 `last_uid=3` 均未变化（无重复入库/重复事件）。
- 只读边界：产品路径使用 `select(..., readonly=True)`（EXAMINE）和 `UID FETCH ... BODY.PEEK[]`。同步及事件识别前后，通过只读 `UID FETCH (UID FLAGS)` 核对文件夹 UID 2、3 的 `FLAGS` 仍为空（未变成 `\Seen`）；没有调用发信、删除、移动已读状态等 IMAP 命令。验收准备阶段的自发信与复制不通过产品入口完成。
- 可复核的脱敏记录：`.runtime/p6a/real/imap/mail.db`（隔离 SQLite）、`.runtime/p6a/real/imap/imap_evidence.json`、`.runtime/p6a/real/shots/p6a_imap_*.png` 均为被忽略的运行产物；未提交真实邮箱正文或凭据。

## 3. OfferDao 与 Job Radar 双源真实查询（2026-12-20 22:38:21–22:38:31 CST）

- 配置：负责人提供的 `OFFERDAO_API_KEY` 只写入本机未提交的 `.env`；`JOBRADAR_HOME` 指向负责人同意只读使用的先前真实本地快照（保持只读，不下载、不更新）。
- 通过当前版本 `JobService.search` 执行 `sources=['job_radar','offerdao']`，查询条件：关键词 `AI Agent`、招聘类型 `intern`、`limit=5`、`offset=0`、不限城市；OfferDao 本次限制 `max_requests=2, max_scan=60`，不重试、不翻完所有页。
- 结果（总耗时 9.14 秒）：`job_radar` 状态 `ok`、5 条；`offerdao` 状态 `ok`、5 条。OfferDao 仅 **1 次 HTTP 请求，HTTP 200**、`X-API-Version: v1`，无 401/403/429/5xx、无重试。例：OfferDao 返回岗位含“AllSpark - AI Agent 算法工程师 / 小红书”“大模型产品评测实习生 / Kimi（月之暗面）”等；Job Radar 返回 5 条实习岗位，受旧快照时效影响其 `freshness=stale`，文档不声称其仍有效。
- 结论：当前版本双源搜索真实可用；只做了这一轮少量查询，不代表全量/翻页/并发或长期额度验证。未执行页面岗位搜索 UI 全路径验收（调用的是页面同样使用的 `JobService`）；未把真实原始响应写入仓库。
- 脱敏摘要：`.runtime/p6a/real/offerdao_dual_source_check.json`（忽略）。

## 4. 合成 PDF 简历真实页面验收（2026-12-20 22:41–22:42 CST）

- 样例：`demo/assets/synthetic_resume_a.pdf`（109,790 字节，单页文本型 PDF；姓名“林知夏”、学校“青禾理工大学”、邮箱 `lin.zhixia@example.test` 等全部为虚构，文件末尾写明“合成示例简历 · 姓名、学校、联系方式均为虚构 · 仅用于 CareerFlow 解析测试”）。来源为仓库已有合成夹具的副本，无真实个人隐私。
- 环境：真实 Streamlit 页面（隔离端口 8521、工作目录 `.runtime/p6a/real/run_resume`、`CAREERFLOW_STORAGE_BACKEND=memory`、三项 `EMBEDDING_*` 留空），独立无头 Edge 通过 CDP 做真实文件选择、点击、输入和等待；未用 AppTest 替代页面。
- 页面步骤与结果：
  1. 简历管理默认“上传 PDF”，通过文件输入选择上述 PDF，页面显示“已选择：synthetic_resume_a.pdf（107.2 KB）”。
  2. 点击“读取并检查”：页面显示“原始提取 429 字符 · 清洗后 428 字符”，提示“尚未发送给模型”；展开原文可读，此时 `resume_record.extracted=False`、`confirmed=None`。未同意发送前抽取按钮禁用（确认未发送）。
  3. 勾选授权“我已知悉并同意将清洗后的简历文本发送至外部模型”后按钮启用；点击“发送至模型并生成待确认画像”，真实 `deepseek-flash` 模型约 8.5 秒返回待确认画像，无原文证据校验警告。页面/表单值：姓名 林知夏、学校 青禾理工大学、专业 计算机科学与技术、年级 大三、意向岗位 AI 应用开发实习生、意向城市 杭州、上海、到岗时间 2027年7月；技能 Python/SQL/Git/Linux 4 项；项目 课程问答助手、实验数据整理脚本 2 项（带原文证据）。
  4. 未勾选“我已对照简历原文和校验提示核对画像…”时点击“保存并确认画像”，页面显示“请先核对画像和校验提示…”并拒绝；勾选后再次确认成功，页面显示“已确认最终画像，并在当前会话中保存只读快照。”，并出现“取消确认，保留草稿”。
  5. 切换到“已确认画像”页签：确认时间 **2026-12-20 22:42:53 中国标准时间（仅保存在当前浏览器会话）**；所有事实/技能/项目/意向字段来源显示“简历原文（已由用户确认）”。未写入数据库；关闭/重启会话会丢失（既有设计）。
- 结论：合成 PDF 从实际页面完整通过上传 → 本地解析清洗 → 授权 → 真实模型提取 → 人工核对确认；扫描版/加密/OCR 不在本轮范围。截图在 `.runtime/p6a/real/shots/p6a_0*.png`（忽略）。

## 5. Embedding / RAG / 长期记忆冒烟（2026-12-20 22:39 CST）

- .env 中三项 `EMBEDDING_*` 已配置（模型 `qwen3.7-text-embedding-flash`）；仅运行一次脚本，使用全新的临时 Chroma 目录 `.runtime/p6a/real/embedding_smoke_20261220_223927/chroma`，知识目录只放一份合成短资料，独立 user `p6a-smoke-user`。
- 结果（总耗时 4.05 秒）：索引 1 个知识片段；真实 `knowledge_tool` 检索 + 模型回答为“每周至少到岗两天，工作地点为成都”，并返回来源 `p6a_synthetic_smoke.txt`（与合成资料一致）。真实 `save_memory` 返回“已保存偏好”，`recall_memory` 返回“合成冒烟偏好：优先考虑成都的实习岗位。”。
- 既有 `.runtime/chroma` 在冒烟前后文件数 1、总字节 188,416、最新修改时间均为 2026-12-18 20:38:50（未被冒烟脚本改动）；冒烟不与真实 Chroma 共享目录/集合。未重建真实知识库、未写入真实用户偏好。
- 过程透明说明（向量库边界）：之后首次验证演示包装初版时，因导入 config 前没有先清空环境，进程曾以原配置打开默认 Chroma 的两个空集合，使该文件 mtime 刷新为 2026-12-21 08:40:00；修正为“先设置环境再导入 config”后再次验证，首屏为“基础对话模式”，不再启用向量。全量离线测试后该文件 mtime 为 08:53:53。结束时只读检查 §.runtime/chroma/chroma.sqlite3§：collections=2（knowledge/preferences）、embeddings=0、embedding_metadata=0、embeddings_queue=0，没有新增向量或偏好。

## 6. 可重复合成演示初始化

### 6.1 新增入口与数据

| 文件 | 作用 |
|---|---|
| `career/demo_seed.py` | 合成数据集构建、安全 MySQL 建库/DDL、写入邮件/事件/日程/简历副本，CLI `python -m career.demo_seed init` / `--reset-demo` |
| `demo/demo_app.py` | 演示专用 Streamlit 包装：实际只读校验 MySQL `p6a_demo_seed_meta`（owner/status/seed_version/synthetic），隔离真实 IMAP/向量，保留 OfferDao/JobRadar 配置并按需只读使用；预载 5 条合成手动岗位，把工作目录、检查点和对话历史改到演示运行目录 |
| `demo/assets/synthetic_resume_a.pdf` | 明确标注合成的 PDF 简历（无真实隐私） |
| `tests/test_p6a_demo_seed.py` | 7 项离线回归：合成标记/正文逐字证据、日期相对性/重叠、稳定 ID、库名与目录守卫、初始化拒绝真实库名、邮件 SQLite 往返与不覆盖已有文件、ScheduleRepository 写入 |
| `career/demo_jobs.py` + `demo/assets/synthetic_jobs.json` | 审查补充：5 条合成手动岗位（现有 `JobDraft` → `ManualJobService.prepare/confirm` → `ConfirmedImportJob`，manual source；不调用模型、不新增适配器、不改匹配逻辑） |
| `tests/test_p6a_demo_followup.py` | 审查补充：MySQL 元数据闸门（假连接 SELECT/失败场景）、岗位相对日期与 5 种匹配/偏好/硬条件/UNKNOWN 场景、`app.py` 手动岗位→Agent 状态 AppTest 共 9 项离线回归 |
| `app.py` | 审查补充的最小接线：`_sync_tool_context` 把当前会话的 manual 岗位同步到既有 `ToolSessionStore`，让 `match_jobs`/`explain_job_match` 可用 `manual:<uuid>`；不改变页面结构、不修改匹配规则 |

未新增依赖或修改页面结构（`pyproject.toml` / `uv.lock` 未变）。初版未改既有业务代码；审查补充只在 `app.py` 增加手动岗位→既有工具会话的内存接线（见第 10 节）。

### 6.2 数据内容（无真实快照岗位 ID）

- 以初始化当天（Asia/Shanghai）为 D，示例：本次验收 D=2026-12-21：
  - 固定课程 A（不可移动，course/fixed）：D+3 14:30–16:00；合成面试邀请（青禾合成科技，后端开发实习生（AI方向））：D+3 14:00–15:00，故意与课程 A 重叠。
  - 固定课程 B：D+5 10:30–12:00；合成面试邀请（星河合成数据，数据开发实习生）：D+5 10:00–11:00，故意与课程 B 重叠。
  - 合成改期通知：把第一个面试改到 D+4 15:00（青禾）；另有 3 封合成模拟回复（接受候选/接受重规划后的候选），可用来演练规划页人工选择回复并关联。
  - 本次实际写入：日程 **2** 条、邮件 **6** 封、预置事件 **6** 条；邮件 SQLite 无同步游标，无附件，全部为已读的本地合成数据，不含真实岗位来源/快照 ID。
- 所有邮件主题以 `[P6-A 合成演示]` 开头；正文首行是 `【P6-A 合成演示邮件｜非真实招聘方来信｜请勿回复】`；发件人使用 `example.invalid`。公司“青禾合成科技/星河合成数据”等、学校、姓名等均为虚构。事件带“合成演示预置事件，非真实模型识别结果，请人工核对”的 warning，状态为已抽取（待核对）；`evidence` 全部是正文逐字片段（初始化时即断言）。
- 日程标题以 `【合成演示】` 开头，note 写明合成演示数据；不创建真实投递、材料或真实招聘结果。演示数据不包含任何 L6 当天数据库主键、绝对路径或历史快照岗位 ID。
- 日期由 `build_demo_dataset(generated_at)` 以当天日期偏移生成，测试断言日期整体 +1 天时日程/事件也 +1 天；要在另一天刷新演示，使用 `--reset-demo` 重新生成即可（见 6.3）。

### 6.3 README 中的使用步骤（摘要）

1. 在同一个 PowerShell 窗口设置 **MySQL 连接**（账号需能创建新库，或在已有空演示库内有 DDL/DML 权限），并显式设一个演示库名（必须 `demo_` 前缀或 `_demo` 后缀）：
   ```powershell
   $env:CAREERFLOW_MYSQL_HOST = '127.0.0.1'
   $env:CAREERFLOW_MYSQL_PORT = '3306'
   $env:CAREERFLOW_MYSQL_USER = '<账号>'
   $env:CAREERFLOW_MYSQL_PASSWORD = '<密码>'
   $env:CAREERFLOW_MYSQL_DATABASE = 'careerflow_demo'
   ```
2. 初始化（创建 `careerflow_demo`：3 个既有 schema 的 12 张表 + `p6a_demo_seed_meta`，写入 2 条日程、6 封合成邮件、6 条预置事件、运行目录、合成简历副本，并复制 5 条合成岗位样例 JSON）：
   ```powershell
   uv run python -m career.demo_seed init
   ```
3. 保持同一窗口（`CAREERFLOW_MYSQL_DATABASE` 必须仍在进程环境里），启动演示：
   ```powershell
   uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531 --server.headless true
   ```
4. 重新初始化相对今天的日期（**只清除本工具创建且有归属标记的演示库与 `.runtime/demo/<database>` 演示目录**）：
   ```powershell
   uv run python -m career.demo_seed init --reset-demo
   ```

### 6.4 安全与区分机制

- **独立演示数据库**：只接受 `demo_` 前缀或 `_demo` 后缀的库名；库非空且没有 `p6a_demo_seed_meta` 的 `owner=careerflow-p6a-demo` 标记时拒绝写入/清空；不存在的库需账号有 CREATE 权限，或由管理员预先创建空演示库。`--reset-demo` 也只对带该归属标记的库生效。
- **独立运行目录**：每个演示库对应 `.runtime/demo/<database>/`：`mail.db`、`seed.json`、`synthetic_resume.pdf`、`synthetic_jobs.json` 和启动器创建的 `run/`。报告/运行产物均在被忽略的 `.runtime/`，不提交 Git。
- **演示启动器隔离与数据库侧归属校验**：`demo/demo_app.py` 在导入项目 config 前设置隔离环境：强制 `CAREERFLOW_STORAGE_BACKEND=mysql`，清空 `MAIL_IMAP_HOST/MAIL_USERNAME/MAIL_PASSWORD` 与三项 `EMBEDDING_*`，使用 `MAIL_DB_PATH=<演示目录>/mail.db`、`MAIL_ACCOUNT_ID=primary`、`MAIL_MAILBOX=INBOX`。`CHAT_*`、`JOBRADAR_HOME`、`OFFERDAO_API_KEY` 按本机 `.env`/进程环境生效：OfferDao 与 JobRadar 在演示中启用（真实来源，与合成手动岗位分开标识），不再清空；演示不自动查询或更新来源。启动前除演示库名与本地 `seed.json` 外，还必须实际只读查询目标库 `p6a_demo_seed_meta`，校验 `owner=careerflow-p6a-demo`、`status=complete`、`seed_version=p6a-demo-v1`、`synthetic=1`；任何失败均拒绝启动，不创建或修改业务数据。每个新演示会话还会预载 5 条显式标记的合成已确认手动岗位到 `manual_job_store`（既有 `JobDraft`/`ConfirmedImportJob`/manual source 数据模型，不调用模型、不写数据库）；`app.py` 仅将这些当前会话手动岗位同步到既有 `ToolSessionStore`，供 `match_jobs`/`explain_job_match` 使用，不修改匹配逻辑或新增适配器。
- **独立对话与检查点**：启动器把工作目录切到 `.runtime/demo/<database>/run`（相对路径 SQLite 检查点只落在该目录）；并把 `Conversation` 默认输出改到 `.runtime/demo/<database>/turns.jsonl`，不复用/不改真实 `.runtime/turns.jsonl`。
- **真实运行不变**：默认真实运行的 `.env` 中如果没有显式设置 `CAREERFLOW_STORAGE_BACKEND=mysql` 和 `CAREERFLOW_MYSQL_DATABASE`，仍按既有默认 `memory` 运行；默认 `.runtime/mail.db`、`.runtime/workflows`、`.runtime/turns.jsonl`、`.runtime/chroma` 不被演示初始化和演示启动器写入。
- .env 中不要写演示库连接作为默认真实库；演示所需库名字/连接只在演示终端进程中显式设置。

### 6.5 本轮真实初始化验证

- 由于本机 MySQL 8.0 服务处于停止状态且没有使用既有 3306 实例的密码，验收使用 `mysqld.exe` 在全新数据目录 `.runtime/p6a/mysql_demo_data` 启动独立 MySQL 8.0.44 进程（127.0.0.1:3317，仅绑定本机），未触碰原服务的实例/数据库。首次 `init` 创建并写入 `careerflow_p6a_demo`：13 张表（12 张既有表 + 1 张元数据表）、日程 2、邮件 6、事件 6；`seed_date=2026-12-21`；日期与 6.2 一致。
- 重复 `init`（不带 `--reset-demo`）：打印“已初始化，本次未修改数据”，`p6a_demo_seed_meta.generated_at` 前后相同（无修改）。
- `--reset-demo`：仅在成功归属的演示库上测试，重建后仍是 2 条日程、6 封邮件、6 条事件，`seed_date` 更新为 2026-12-21、`generated_at` 更新；旧演示内容已被本次显式重置替换。
- 拒绝用例：`careerflow_l6_test` 等无演示标记名在连接前被拒绝；一个已存在并含表 `keep_me` 的 `p6a_foreign_demo` 被拒绝（退出码 2），`keep_me` 与表保持原样，随后仅清理该验收临时库；未修改任何真实数据库。
- 演示页面验证（用最终版启动器、独立 Edge profile；端口 8531）：首屏为“基础对话模式（岗位搜索与匹配工具可用）”（确认三项 `EMBEDDING_*` 已被隔离清空），未显示真实 `.runtime/turns.jsonl` 的历史问答；邮件页显示“邮箱配置状态：未配置”、同步按钮禁用、本地 6 封合成邮件（全部合成主题/事件）；日程页显示“当前存储共有 2 条日程”及两条“【合成演示】固定课程 A/B（不可移动）”。全程未发送聊天消息，未改真实对话文件；演示页面最终验证时既有 `.runtime/chroma` 未再变化（文件数 1、188,416 字节、最新修改时间 2026-12-21 08:40:00；向量库边界与后续全量测试后的只读计数见第 5 节），`.runtime/turns.jsonl` 仍为 2026-12-18 20:37:48 的 25,646 字节。已于验证结束后停止本轮自建 Streamlit/Edge/MySQL 进程。

## 7. 测试结果

- 本轮新增离线回归：`.venv\Scripts\python.exe -X utf8 -m unittest tests.test_p6a_demo_seed -v` → **Ran 7 tests / OK**。
- 默认全量离线回归：`.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v` → **Ran 875 tests in 41.001s / OK (skipped=25)**（通过 850，失败 0；L6 基线 868 + 本轮新增 7 = 875）。跳过 25 = 既有 16 项真实 MySQL 专用 + 9 项既有真实模型/外部服务开关，均默认未启用，不计为通过，也未删除或放宽。
- 本轮真实调用只包含必要的真实 IMAP（两次同步 + 两次事件识别）、OfferDao 1 次查询、PDF 提取 1 次及 Embedding/RAG/记忆冒烟少数调用；不重复执行 L6 全部真实模型调用，不执行 `RUN_MYSQL_TESTS=1` 全部真实 MySQL 专项，未运行 `RUN_MAIL_LIVE_TESTS`/`RUN_MAIL_EVENT_LIVE_TESTS` 历史全量专项脚本（真实邮箱验收用本轮页面路径另行完成）。
- 没有新增依赖，未运行 L6 全部真实 MySQL 专项。初版未改既有业务代码与测试；审查补充只改了 `app.py`（手动岗位进入既有 Agent 岗位状态的内存接线）并新增演示模块/样例/离线测试，未改 `MatchingService` 与判定规则、未改动既有测试。

## 8. 仍未完成 / 不在本轮范围

| 项目 | 状态与原因 |
|---|---|
| 原始 INBOX 全量同步 | **未做**。INBOX 有大量个人邮件，为保护隐私只验证了新建的专用测试文件夹 `CareerFlow-P6A-Test`（两封明确合成的邮件）。不代表用户真实收件箱已通过验收。 |
| OfferDao 全量/翻页/并发额度 | **未做**。只做上述 1 次小查询；未测长期 Key 有效性、限流/429、全部页数据或大规模调用。 |
| PDF OCR/扫描版/加密/大文件、真实个人简历 | **未做**。只验证一份明确合成的单页文本型 PDF；无 OCR/加密/真实个人隐私样本。 |
| Embedding/RAG/长期记忆深度验收 | **只冒烟**。未重建真实知识库、未写入真实 Chroma/真实偏好，未做跨会话真实聊天的完整记忆验收。 |
| L6 全部真实模型调用 / 全部真实 MySQL 专项 | **按本轮要求不重复**；不把本轮未重跑的历史专项计作新增证据。 |
| 真 Demo 的 FastAPI、多用户、生产部署 | **未做/不在本轮范围**；演示验证使用 Streamlit，FastAPI 未接入演示启动器。 |
| 前端改造、P6-B、合并 PR | **未做**；PR 仅等待负责人审查，不自行合并。 |

## 9. 本地未提交配置说明

- 真实验收连接凭据只保存在本机未跟踪 `.env`（`MAIL_*`、`OFFERDAO_API_KEY`、`JOBRADAR_HOME` 等）与进程环境；本文不重述。验收后本机 `MAIL_MAILBOX` 指向专用 `CareerFlow-P6A-Test`，避免误同步个人 `INBOX`；如要回到真实其他文件夹由负责人自行修改本地配置。
- 验收脚本、截图、隔离 SQLite、Chroma 冒烟目录、演示 MySQL 数据目录等都在被忽略的 `.runtime/`；提交（同一 PR #29 的追加提交）包含：`career/demo_seed.py`（初版）、`demo/demo_app.py`、`demo/assets/synthetic_resume_a.pdf`、`tests/test_p6a_demo_seed.py`、审查补充的 `app.py` 局部接线、`career/demo_jobs.py`、`demo/assets/synthetic_jobs.json`、`tests/test_p6a_demo_followup.py`、本文件及 `README.md` 更新。

## 10. 审查后的最小补充（2026-12-21，追加在同一 PR #29）

### 10.1 启动前实际校验 MySQL 的 p6a_demo_seed_meta

- `career/demo_seed.py` 新增 `validate_demo_seed_meta(meta)` 与只读的 `verify_demo_database_meta(config)`：后者连接目标演示库并执行 `SELECT seed_key, seed_value FROM p6a_demo_seed_meta`，在业务启动前校验 `owner`、`status`、`seed_version` 及 `synthetic`；错误直接抛 `ValueError`。`demo/demo_app.py` 在确认运行环境之前调用它，校验通过后才 mkdir/切工作目录/启动 app；失败不运行 app，不初始化/清空数据库。
- `demo_app.py` 仍保留库名白名单（`demo_` 前缀或 `_demo` 后缀）与本地 `seed.json` 检查，但它们不再是唯一依据；数据库侧元数据才是归属/完成/版本的实际校验。
- 测试：`tests/test_p6a_demo_followup.py::DemoMetaGateTests` 用假连接验证只执行 SELECT、关闭连接，并覆盖空元数据、错误 owner、`status=in_progress`、旧 `seed_version`、`synthetic` 缺失以及表缺失/读错误均拒绝。
- 实库验证：把隔离 MySQL 演示库 `careerflow_p6a_demo` 的 `p6a_demo_seed_meta.status` 临时改为 `in_progress` 后直接运行 `demo/demo_app.py`：退出码 1，输出“演示启动已取消：目标 MySQL 演示库归属/初始化状态/版本校验失败，未启动：p6a_demo_seed_meta.status 不是 complete，演示库初始化未完成”；运行目录内全部文件列表/大小/mtime 前后一致（`files_changed=False`），`schedules` 仍为 2、`applications` 仍为 0；随后恢复 `status=complete`。未用真实业务库做此测试。

### 10.2 5 条与合成简历配套的手动岗位样例

- 新增 `demo/assets/synthetic_jobs.json`（`synthetic=true`，5 条）与 `career/demo_jobs.py`：每条在演示当天生成 `JobDraft`（日期为相对偏移），调用现有 `ManualJobService.prepare` + `confirm`（不调用模型、无模型证据）得到 `ConfirmedImportJob`，`job.source="manual"`，稳定 `record_id` 即 `manual:<UUID>`；不新增 Provider/适配器，不修改 `MatchingService`/criteria。
- 演示启动器在每个新浏览器会话创建 `manual_job_store` 时预载这 5 条快照；与「导入岗位」页确认的结构相同，全部主题/公司/原始 JD/有效期说明带“合成演示、虚构、非真实招聘”标记。`init` 也把 JSON 资产复制到演示运行目录，并打印“合成岗位样例：5 条”。
- 5 条岗位及用现有 `MatchingService().match(... as_of=2026-12-21)` 对与合成 PDF 意向一致的合成已确认简历（target_roles=`AI 应用开发实习生`、target_cities=`杭州、上海`）的预期：
  | 身份 | 公司/岗位/城市（摘要） | 匹配预期 |
  |---|---|---|
  | `manual:b52c24fb-5e13-55fd-afe0-50486fe6771b` | 青禾合成科技，AI 应用开发实习生，杭州 | hard_pass=true；无偏好差异；deadline PASS，学历/届次/招聘类型为 UNKNOWN |
  | `manual:c61f32be-8f40-5fa7-818e-4dec557bbbe2` | 星河合成数据，同标题，成都 | hard_pass=true；仅城市偏好不符 |
  | `manual:6778f063-d2c2-5f25-b6be-7c3f3d693d9c` | 云帆合成软件，同标题，杭州，截止日期=演示当天−1 天 | **hard_pass=false；deadline FAIL**（硬条件不符，非偏好差异） |
  | `manual:429a3ae1-68f8-5bb7-b9c2-4b21c82054ac` | 晨雾合成信息，同标题，未注明招聘类型/截止日期，要求硕士/2029 届 | hard_pass=true；仅 degree、grad_year 为 UNKNOWN，无 FAIL |
  | `manual:230712d1-d510-598c-8093-683f51c85819` | 星桥合成科技，AI 应用开发实习生（后端方向），上海 | hard_pass=true；仅 target_role 偏好不符（字面精确匹配） |
- 测试 `DemoJobSampleTests` 校验：5 条；全部 manual/合成；稳定身份；日期整体随演示日平移；现有匹配服务结果 4 个 hard_pass=true、1 个 false，覆盖 deadline FAIL、城市偏好、岗位名称偏好、degree/grad_year UNKNOWN、hard_pass+无偏好差异。
- 打通现有主线：`app.py` 的 `_sync_tool_context` 把当前 Streamlit 会话 `manual_job_store` 中 `source=manual` 的岗位（经既有 `collect_session_jobs()`）同步进当前对话的 `ToolSessionStore.remember_jobs`。因此 `导入岗位` 确认的手动岗位可被既有 `match_jobs`/`explain_job_match` 用 `manual:<uuid>` 读取；未改匹配规则、未新增适配器。新增 AppTest 回归 `ManualJobAgentWiringTests` 验证这 5 个身份确实进入当前对话岗位状态。
- OfferDao/JobRadar：`demo/demo_app.py` 已不再清空 `JOBRADAR_HOME`/`OFFERDAO_API_KEY`；本机已配置时演示的 `岗位搜索` 页显示 Job Radar 本地快照与 OfferDao 来源并可照常查询（真实来源，与 manual 合成岗位区分显示）。本次未重跑任何 OfferDao/JobRadar 真实查询验收，以避免重复外部 API 调用。未配置时不影响 5 条合成手动岗位主线。
- 实页面复验（2026-12-21，独立 profile，端口 8531）：启动校验通过后首屏为“基础对话模式”，未显示真实历史对话；`导入岗位` 页显示“当前会话已有 5 条已确认手动岗位”及全部合成标记与相对日期（示例截止日期 2027-01-04 / 2026-12-31 / 2026-12-20 / 未注明 / 2026-12-28，随当天为 2026-12-21）；`岗位搜索` 页显示 Job Radar/OfferDao 来源选项且无配置错误。未触发任何真实模型/外部 API 查询。README 的“复现主线”步骤覆盖简历确认 → 手工岗位匹配 prompt → 投递草稿 → 材料生成与确认 → 人工审批/模拟提交。

### 10.3 补充后的测试

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_p6a_demo_followup -v` → **Ran 9 tests in 3.357s / OK**（`DemoJobSampleTests` 3、`DemoMetaGateTests` 5、`ManualJobAgentWiringTests` 1）。
- 默认全量离线回归（补充后）：`python -X utf8 -m unittest discover -s tests -v` → **Ran 884 tests in 39.910s / OK (skipped=25)**（通过 859；跳过项未变，均为既有外部/MySQL 开关）。初版 875 + 本次新增 9 = 884；`tests/test_p6a_demo_seed` 7 项与既有测试继续通过。
- 未新增依赖；未重复真实邮箱、真实模型或 OfferDao/JobRadar 外部 API 验收；只运行了新增离线测试与默认全量回归。

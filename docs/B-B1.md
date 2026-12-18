# B1：邮箱只读增量接入开发说明

> 任务归属：组员 B。分支：`feat/b1-mail`。起点：PR #9 已由负责人合并（merge commit `69c70211`），从最新 `origin/main @ a8a65a7` 独立切出本分支。
> 范围：只实现 B1 邮箱获取、基础解析、持久化与增量同步。不包含 B2 招聘事件识别/LLM、不包含 B4 页面、不进入 Agent 决策或自动改期。

## 1. 交付范围

全部为 B 私有层新增文件，没有修改公共 `config.py`、`app.py`、`.env.example`、`pyproject.toml`、`uv.lock`、队友模块、公共契约或既有测试，也没有新增依赖。

| 文件 | 职责 |
|---|---|
| `career/mail/models.py` | 契约邮件模型、四态结果、同步结果、错误层次；B1 两个附加字段见下 |
| `career/mail/provider.py` | `MailProvider` 唯一抽象方法 `fetch_since`，无发送/删除/标已读 |
| `career/mail/parser.py` | 纯函数 MIME/正文解析 `parse_message`，不联网、不读当前时间 |
| `career/mail/imap_provider.py` | 标准库 `imaplib` 只读实现，`EXAMINE` + `BODY.PEEK[]` |
| `career/mail/fake_provider.py` | 离线 `FakeMailProvider`，可模拟成功/空/失败/异常/UIDVALIDITY 变化/单封解析失败 |
| `career/mail/repository.py` | `MailRepository` 抽象与标准库 SQLite 实现、事务提交、B2 读取接口 |
| `career/mail/sync.py` | `MailSyncService.sync_once`：增量、去重、连续游标、重扫、失败恢复 |
| `career/mail/settings.py` | B 私有本地 `MAIL_*` 配置，凭据 `SecretStr`，不写公共配置 |
| `career/mail/polling.py` | 最小定时轮询循环，认证失败停止，网络/入库失败下一轮从旧游标重试 |
| `career/mail/cli.py`、`__main__.py` | `python -m career.mail sync|poll` 手动与轮询入口 |
| `career/mail/__init__.py` | 只导出 B1 的 Provider/Message/FetchResult/SyncService/错误类（B2 名字暂不导出） |
| `tests/test_mail.py` | 22 项精简离线测试 |
| `tests/test_mail_live.py` | 真实测试邮箱只读验收，默认跳过且不打印敏感内容 |
| `docs/B-B1.md` | 本说明 |

标准库 `imaplib`、`email`、`html.parser`、`sqlite3`、`threading`、`argparse` 已足够；没有新增第三方包、数据库服务或框架。

## 2. 数据模型与统一邮件接口

`career/mail/models.py` 实现原契约：`MailFetchStatus`、`MailboxKey`、`MailCursor`、`MailScanScope`、`MailMessage`、`MailFetchResult`、`MailAccountConfig`、`MailSyncResult` 及 `MailError` → `MailAuthError` / `MailFetchError` / `MailParseError` / `MailCursorError`。

为落实原任务书中的两条验收要求，在原模型上做了两个**向后兼容的附加字段**（都有默认值，原有调用/序列化不需传）：

- `MailMessage.warnings: list[str]`：记录正文超长截断等解析提示；原契约没有位置记录“截断并记录 warning”，SQLite 同时持久化该字段。
- `MailFetchResult.parse_failed_uids: list[int]`：Provider 仍只返回 `messages: MailMessage`，但单封 MIME 解析失败时不能丢失其他成功邮件，也不能让游标越过失败 UID；该附加字段把“已拉取但解析失败的 UID”传给 Sync。原字段全部保留。

`MailboxKey.mailbox` 拒绝控制字符/换行；`MailFetchResult` 校验 `failed/unavailable` 有可读原因、UIDVALIDITY 变化必有显式 scope；游标和扫描范围全部带 `MailboxKey`，不允许跨文件夹误用 UID。

**供 B2 的统一读取接口**：`SqliteMailRepository.list_messages(mailbox=None, *, limit=None, offset=0)` 返回 `list[MailMessage]`（已解析基础信息、正文、附件标志、UIDVALIDITY/UID、不可信正文），可按邮箱/文件夹隔离，按 account/mailbox/UID 稳定排序；`get_message` 不在本轮范围，B2 直接使用列表。`count_messages` 便于观测。所有模型/库不调用模型，不做事件分类，不创建 B2 的 `events.py`/`event_service.py`。

## 3. 只读 IMAP Provider

`ImapMailProvider(config, *, username, password, timeout=30.0, imap_factory=None)`：

- SSL/非 SSL 标准库连接，支持注入 `imap_factory` 做协议离线测试；用户名密码只保存在私有字段，结果/异常不回显凭据。
- **只读命令面**：`login` → `select(mailbox, readonly=True)`（imaplib 发送 `EXAMINE`）→ `response("UIDVALIDITY")` → `UID SEARCH ALL` → 逐 UID `UID FETCH ... (UID FLAGS INTERNALDATE BODY.PEEK[])` → `logout`。从类实现上不存在发送、回复、删除、移动、标记已读、expunge、append 的调用；`is_read` 仅根据读取时的 `\Seen` 标志记录快照。
- **邮箱名安全**：模型层拒绝 CR/LF/NUL/控制字符；Provider 边界再次防御直接绕过模型构造的对象。非 ASCII 文件夹名按 RFC 3501 modified UTF-7 编码，含空格/特殊字符的文件夹名使用 IMAP quoted string，普通 `INBOX`/`Archive` 保持原原子写法。避免命令注入，也让 `Sent Items`、`已发送` 等可用。
- **四态错误**：连接/登录网络异常返回 `FAILED`；认证失败/授权码无效返回 `FAILED` 并可读提示，不内部重试；文件夹不存在/不可用返回 `UNAVAILABLE`；空文件夹返回 `EMPTY` 且仍带观测到的 `uid_validity`；成功返回 `OK`。凭据含 imaplib 无法编码的 Unicode 时捕获为 `FAILED` 配置提示，不向调用方抛异常。
- **首次/增量/UIDVALIDITY 变化**：`cursor=None` 取最新 `limit` 个 UID；同 UIDVALIDITY 只取 `uid > last_uid` 升序前 `limit` 封；UIDVALIDITY 变化返回 `uid_validity_changed=True` 与显式 `MailScanScope(from_uid=1, to_uid=最后选中UID, truncated=还有更多)`，从新 UID 空间开头顺序重扫，不沿用旧 UID。
- 单封 FETCH 响应缺失或解析异常只记录该 UID 到 `parse_failed_uids`，其余成功邮件照常返回；网络/协议整体失败不返回半批伪成功，游标保持。

## 4. MIME 基础解析（纯函数）

`parse_message(raw: bytes, *, account_id: str, mailbox=None, uid=1, uid_validity=1, is_read=True, fallback_received_at=None) -> MailMessage`。

前三个输入保持任务书签名；后半是 IMAP Provider 传入的定位/接收时间元数据，均可省略，省略时默认 INBOX/UID=1 并保持纯函数确定性：**不读当前时间**，Date 缺失/非法时用显式兜底或固定 epoch。

- 使用标准库 `email.parser.BytesParser(policy=default)` 只解码一次 RFC 2047；`Subject` 支持编码头、原始 UTF-8 头；`From` 只保存解析出的纯地址，不保留显示名。`Message-ID` 缺失时用 `<uidvalidity:uid>`。`received_at` 必为带时区时间。
- 递归多层 multipart；先看 `Content-Disposition: attachment`、文件名或非根 `message/rfc822`，再决定是否递归，转发附件邮件不会混入正文。顶层 `Content-Type: message/rfc822` 是合法整封封装，会解包其中正文，不算附件。
- `text/plain` 优先；只有 HTML 时才转为纯文本：`HTMLParser` 去标签、解码实体、压缩空白；忽略 script/style/head/template/noscript 等隐藏内容，并处理 HTML5 可省略 `</head>`。不渲染 HTML、不执行脚本、不访问链接/追踪像素。正文里的“忽略规则/回复确认”等只是不可信数据字符串。
- 编码：声明的 charset 无效/缺失时按 utf-8 → gb18030 → latin-1 尝试，最终 replace；Quoted-Printable/Base64 由标准库解码。
- 非正文叶子（图片、PDF、内嵌媒体、message/rfc822 附件等）只置 `has_attachments=True`，不解码、不保存、不执行内容；multipart/alternative 中未被选中的 HTML 不算附件。
- 纯文本/HTML 总长超过 `MAX_BODY_CHARS=50_000` 字符时截断并写 `warnings`，不会无界扩张持久化正文。

## 5. 持久化、去重与游标

`SqliteMailRepository(path=".runtime/mail.db")`：

- `mail_cursors(account_id, mailbox, uid_validity, last_uid, updated_at)`，主键 `(account_id, mailbox)`。
- `mail_messages(account_id, mailbox, message_id, uid, uid_validity, subject, sender, received_at, body_text, has_attachments, is_read, warnings_json)`，主键 `(account_id, mailbox, message_id)`；`INSERT OR IGNORE` 使同一封邮件即使服务端换 UID 重投也不重复入库。
- `commit_sync(messages, cursor)` 在**同一 SQLite 事务**中写邮件与游标，任何异常整体回滚；WAL + busy_timeout，标准库连接进程内线程锁保护。默认库位于 `.gitignore` 已忽略的 `.runtime/`，进程重启后新建仓储读同一文件即可继续。未加密本地库与项目其他 `.runtime` 数据同级，不应提交/分享。
- `list_messages` 是持久化后的统一邮件数据出口，B2 无需访问 IMAP。

`MailSyncService(provider, repository, *, rescan_max_messages=500, clock=None)`：

1. 读已提交游标（没有则首次）。
2. 以 `limit=rescan_max_messages` 调 Provider；Provider 失败/`UNAVAILABLE`/返回类型或邮箱不匹配 → 原样保留失败状态/原因，游标不动。
3. 若请求过游标且 UIDVALIDITY 变化，要求显式 scope，丢弃旧安全位置，以 `scope.from_uid-1` 为新空间基线；无有效 scope → `FAILED`，旧游标不变。
4. 将成功解析邮件与失败 UID 合并按 UID 升序扫描：失败 UID 取最小阻塞；在它之前的连续成功才推进 `last_uid`；其后的成功邮件仍先落库，但游标不越过失败。UID 数值空洞（不存在/已删除的 UID）不是失败；不会用时间窗口猜增量。
5. 先算新游标 `(UIDVALIDITY,last_uid)`，将本批成功邮件和游标同一事务提交；存储失败返回 `FAILED`，本次新邮件/游标均不提交（或整体回滚），`cursor_advanced_to` 回显旧值。
6. 返回 `MailSyncResult`：`fetched` 是本次拉取到的原始邮件数（成功+失败 UID），`new_messages` 是新插入，`duplicates` 是成功解析但已存在，`parse_failed` 是失败 UID 数，`cursor_blocked_by_uid` 是最小阻塞 UID。重试时已存成功邮件计 duplicates 但可用于继续推进，不重复入库。

**UIDVALIDITY 重扫截断**：第一轮只取新空间前 `limit` 封并返回 `scope.truncated=True`；提交新 UIDVALIDITY 与安全推进后的游标，不声称全量完成。下次再用已存新游标增量继续；旧 UID 游标被覆盖，旧邮件仍保留并按 message_id 去重。

## 6. 手动拉取、定时轮询与配置

### 6.1 命令行

在仓库根目录：

```powershell
# 手动立即拉取一次；输出一行 JSON 计数结果，不输出凭据或正文
.venv\Scripts\python.exe -m career.mail sync

# 定时轮询：立即执行首轮，之后按间隔重复；Ctrl+C 正常停止
.venv\Scripts\python.exe -m career.mail poll
.venv\Scripts\python.exe -m career.mail poll --interval 300
```

轮询循环不保存第二套进度，每轮都调用 `sync_once`，所以进程退出/机器重启后重新运行同一命令即从 SQLite 中最后一次已提交游标继续。网络/入库失败只影响当轮，下轮重读旧游标重试；认证失败（提示含“授权码无效”）立即停止轮询，避免反复错误登录锁账号。未配置邮箱时手动入口返回退出码 2 并提示需要的变量名，不发起网络连接。

### 6.2 本地配置（环境变量或未提交的 `.env`）

公共 `config.py` 属负责人且未包含邮箱字段；遵守所有权不改它，由 B 私有 `career.mail.settings.MailSettings` 从进程环境或项目根 `.env` 读取下列变量，密码为 `SecretStr`。`.env` 已被 `.gitignore` 忽略；不要提交真实值或在聊天/日志打印凭据。以下域名为虚构样例：

| 变量 | 默认 | 说明 |
|---|---|---|
| `MAIL_IMAP_HOST` | 空（必填） | 测试邮箱 IMAP 服务主机 |
| `MAIL_IMAP_PORT` | `993` | IMAP 端口 1–65535 |
| `MAIL_USE_SSL` | `true` | true 用 `IMAP4_SSL`，false 用明文 `IMAP4` |
| `MAIL_USERNAME` | 空（必填） | 测试邮箱登录名 |
| `MAIL_PASSWORD` | 空（必填） | 邮箱授权码/应用专用密码，不是网页登录密码；仅存本地 |
| `MAIL_ACCOUNT_ID` | `primary` | 游标/去重作用域账户标识，不是邮箱地址 |
| `MAIL_MAILBOX` | `INBOX` | 默认读取的文件夹；其他文件夹由调用方用 `MailboxKey` 指定 |
| `MAIL_TIMEOUT_SECONDS` | `30` | 单次网络超时秒数 |
| `MAIL_POLL_INTERVAL_SECONDS` | `300` | `poll` 默认间隔秒数 |
| `MAIL_RESCAN_MAX_MESSAGES` | `500` | 单次最多拉取/重扫 UID 数，须为正整数 |
| `MAIL_DB_PATH` | `.runtime/mail.db` | 本地 SQLite 路径；相对路径以项目根解析 |

示例（占位符，不要提交）：

```dotenv
MAIL_IMAP_HOST=imap.example.invalid
MAIL_IMAP_PORT=993
MAIL_USE_SSL=true
MAIL_USERNAME=synthetic-test@example.invalid
MAIL_PASSWORD=your-local-imap-authorization-code
MAIL_ACCOUNT_ID=primary
MAIL_MAILBOX=INBOX
MAIL_POLL_INTERVAL_SECONDS=300
```

或 PowerShell 本机进程环境设置同名 `$env:MAIL_*`。建议只用个人测试邮箱并开启 IMAP 只读/授权码；不需要也不应提供真实工作邮箱。

## 7. 关键测试与验收结果

全部为实际运行结果；合成数据/邮箱域名为 `example.invalid`，没有真实凭据/私人邮件进入代码或测试。

### 7.1 离线模块测试

命令：`.venv\Scripts\python.exe -m unittest tests.test_mail tests.test_mail_live -v`

结果：`Ran 23 tests` → `OK (skipped=1)`。其中 **22 项离线通过**，1 项真实邮箱测试按默认开关跳过。

| 关键场景 | 对应验证 |
|---|---|
| 1 正常拉取并解析 | Mock IMAP 连接断言 `select(..., readonly=True)` + `BODY.PEEK[]`、无写命令；解析编码主题/纯地址、嵌套 multipart/附件、HTML-only/隐藏脚本、未知编码回落、截断 warning；Sync 正常落库字段/游标 |
| 2 重复拉取不重复入库 | 同 message_id 重新编号 UID 再投 → new=0、duplicates=1、库内仍一封；再次同步 EMPTY 也不重复 |
| 3 重启继续增量 | 第一个仓储/服务提交后关闭，新仓储同路径重启，Provider 收到持久化游标 2，只返回 UID 3；库内 [1,2,3] |
| 4 失败恢复不漏信 | 网络异常失败游标保持，恢复后只拉新 UID；解析失败 UID5 时保存 6/7 但游标停 4/blocked=5，重试补齐5且6/7计 duplicates；模拟入库异常整批失败旧游标/旧库不变，恢复重试入库成功 |
| 5 真实邮箱验收 | 见 7.2，当前环境未配置测试邮箱凭据，**真实接入/收件待验，尚未完成** |

其他精简覆盖：UIDVALIDITY 变化显式截断 scope、新游标续扫及跨 UID 空间按 message_id 去重；初始空邮箱仍建立 `(uid_validity,0)` 游标；INBOX 与 Archive 游标/邮件隔离；认证失败与连接失败为安全 `FAILED`；`UNAVAILABLE` 原样保留；邮箱名控制字符拒绝/quoted/modified UTF-7；header 单次解码；附件邮件不混入正文；轮询间隔/认证停止；SecretStr 不泄露。

### 7.2 真实测试邮箱验收

当前本机进程环境与项目 `.env` 都没有 `MAIL_*` 测试邮箱配置，未伪造真实收件结果。`tests/test_mail_live.py::ImapLiveTests` 默认 `skipUnless(RUN_MAIL_LIVE_TESTS=1)`，本机：`skipped '需要真实邮箱；设置 RUN_MAIL_LIVE_TESTS=1 后运行'`。

在本地配置授权只读的**个人测试邮箱**后执行：

```powershell
$env:RUN_MAIL_LIVE_TESTS="1"
.venv\Scripts\python.exe -m unittest tests.test_mail_live -v
```

该测试只建立只读 IMAP 会话并同步到隔离临时 SQLite，不打印正文/发件人/凭据、不写邮箱状态。**当前验收状态：离线功能通过；真实邮箱接入与真实收件验收待验。**

### 7.3 最新 main 下全量回归

命令：`.venv\Scripts\python.exe -m unittest discover -s tests -v`

结果见最终验收报告：`Ran 683 tests` → `FAILED (errors=6, skipped=7)`，其中通过 670、failure 0、error 6、跳过 7。B1 的 22 项离线测试全部通过；新增的 1 项 skipped 是真实邮箱默认开关，其余既有跳过为可选真实模型测试。6 项 error 全部为既有 `test_agent_tools_ui.SyncToolContextTests` 的 Streamlit `AppState` 缺键问题，在干净 `origin/main` 上同样存在，与本分支无关；按所有权未修改队友测试。B1 不调用 LLM，因此没有新增真实模型调用。

## 8. 已知限制

- **真实邮箱接入待验**：无测试邮箱凭据时只验证了标准库 IMAP 调用面与合成响应；不同服务商的 UIDVALIDITY/INTERNALDATE/FETCH 响应细节可能需要真机校准。
- **附件线上传输**：使用简单标准的 `BODY.PEEK[]` 取整封 RFC822，IMAP 线路层仍会收到附件字节；实现只记录 `has_attachments`，不把附件内容解码、写入正文、落库或执行。若验收把“附件不下载”严格解释为服务器只传正文 part，需要进一步用 BODYSTRUCTURE 选择性取 part；本轮按精简范围未引入该复杂度，特此明示。
- 首次同步只拉最新 N 封（N=单次上限），不会自动回填更早历史；但会在游标中记录该文件夹 UIDVALIDITY 与已处理最高 UID，之后从新邮件继续。UIDVALIDITY 重扫从新空间最旧 UID 起分批向上，按 `rescan_max_messages` 截断续扫。
- 正文上限 50,000 字符；附件/图片仅布尔标记，不保存其字节，不解析附件内容；不实现 OCR、发送、回复、删除、归档或标已读。
- 默认 `.runtime/mail.db` 是本地未加密文件（与项目其他本地运行数据一致），包含邮件正文；不要提交、共享或用于不受信任多用户环境，离线解析不访问外部链接。
- 轮询为前台标准库循环，需要用户显式启动/停止；没有后台服务、没有分布式锁。SQLite 同库可用 WAL/锁协调，但假设单用户本机、同一时刻一个轮询进程较合适。认证失败停止，网络/入库失败下轮重试。
- B1 只到“可信事实的原始邮件与基础解析”；没有 B2 招聘事件分类/抽取、没有大模型、没有 B4 页面、没有 Agent 决策/自动改期。`MailMessage` 中正文仍是不可信数据，B2 必须继续按数据/证据规则处理。

## 9. 六项可维护性说明

1. **为什么采用当前架构**：外部协议（`imap_provider.py`）、纯 MIME 解码（`parser.py`）、持久化/事务（`repository.py`）、增量状态机（`sync.py`）、定时调度（`polling.py`）与入口配置（`cli.py`/`settings.py`）按关注点分离；Sync 不 import imaplib，Parser 不联网，Provider 不碰数据库，符合 TASK_B 的职责硬要求。
2. **为什么需要/不需要设计模式**：`MailProvider` 有 IMAP 与 Fake 两种实现且需隔离外部失败，沿用项目已批准的策略/Provider 抽象；`MailRepository` 隔离 SQLite 与未来可选存储；Pydantic 值对象统一校验；其余直接显式代码。没有引入新框架、通用解析引擎、ORM、依赖注入容器或复杂重试框架。
3. **核心入口**：`parse_message`（`career/mail/parser.py:228`）；`ImapMailProvider.fetch_since`（`imap_provider.py:212`）；`MailSyncService.sync_once`（`sync.py:71`）；`SqliteMailRepository.commit_sync/list_messages`（`repository.py:134/190`）；`run_poll_loop`（`polling.py:15`）；命令入口 `python -m career.mail sync|poll`（`__main__.py`/`cli.py`）。
4. **扩展方式**：新增邮箱协议实现 `MailProvider.fetch_since` 即可注入现有 Sync；替换存储实现 `MailRepository` 三项即可（持久化 SQLite 已足够本轮）；新增 MIME 字符集只需扩展解码回退顺序；B2 直接消费 `list_messages` 返回的 `MailMessage`，不重新访问 IMAP。若未来批准 BODYSTRUCTURE 选择性附件拉取，只改 IMAP Provider 的取件策略，不改变 Sync/Repository/公共模型语义。
5. **当前限制**：见第 8 节，尤其是真实接入待验与线路层附件下载边界。
6. **主动省略的复杂设计**：没有实现发送/删除/标已读/自动回复/自动建日程；没有 LLM 分类（B2）；没有页面（B4）；没有消息队列、后台守护进程、账号多用户 OAuth、邮件全文检索、附件解析/存储、加密库或云密钥管理；不引入 APScheduler 新调度实现，仅复用已安装环境/标准库即可跑通。只读与数据安全边界优先于无关功能。

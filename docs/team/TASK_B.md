# 组员 B 任务书：邮件与日程基础服务

> 适用对象：组员 B。
>
> **开工前必须按顺序读完**：
> 1. 本文（`TASK_B.md`）
> 2. [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md)（公共开发规范）
> 3. [MODULE_CONTRACTS.md](MODULE_CONTRACTS.md) 第 2、6、7 章（已实现模型、邮件契约、日程契约）
> 4. [README.md](README.md)（团队导航与进度）
>
> 读完这四份，你就能独立开工，不需要等负责人讲解。

## 目录

1. [开发目标](#1-开发目标)
2. [当前项目实际状态](#2-当前项目实际状态)
3. [负责范围及明确不负责的内容](#3-负责范围及明确不负责的内容)
4. [建议使用的目录、文件及技术](#4-建议使用的目录文件及技术)
5. [每个功能的输入、输出及依赖](#5-每个功能的输入输出及依赖)
6. [尚未完成依赖的 Mock 方案](#6-尚未完成依赖的-mock-方案)
7. [开发顺序及阶段验收标准](#7-开发顺序及阶段验收标准)
8. [自动化测试要求](#8-自动化测试要求)
9. [Git 提交及交付要求](#9-git-提交及交付要求)
10. [与其他组员的联调方式](#10-与其他组员的联调方式)

---

## 1. 开发目标

你负责 CareerFlow 的**外部输入与时间事实层**：把邮箱里的招聘邮件变成结构化事件，把日程变成可计算的冲突与空闲区间。

四个子任务：

| 编号 | 任务 | 一句话目标 |
|---|---|---|
| **B1** | 邮箱接入及邮件读取 | 只读接入一个邮箱，增量拉取、MIME 解析、去重、幂等 |
| **B2** | 招聘邮件识别 | 把邮件分类为面试/笔试/截止/改期/取消，抽取公司、岗位、时间、地点 |
| **B3** | 基础日程管理 | 日程 CRUD、冲突检测、空闲查询、候选时段计算（全部确定性） |
| **B4** | 页面、测试数据、验收 | 邮件页与日程页、合成测试数据、功能验收、使用说明 |

**核心价值**：你交付的是"可靠的事实来源"。负责人 P5 的智能决策依赖你的时间计算和事件识别，**你算错，后面全错**。

## 2. 当前项目实际状态

### 2.1 基线

- 分支 `main`，历史基线提交 `ed1b430`（P2-02-F 最终验收）
- 该提交的全量测试：`Ran 273 tests` / `OK (skipped=5)`
- Python 3.12.13，`uv`，`unittest`

**开工第一件事**（跨平台通用命令，Windows / macOS / Linux 一致）：

```bash
git switch main
git pull --ff-only
uv sync --locked
uv run python -m unittest discover -s tests -v
```

**回归基准是"最新 `main`"，不是固定的 273。** 273 只是 `ed1b430` 的历史记录，别人合并新功能后数字会变。判断标准：

- 测试数不少于当前 `main` 的数量。
- 没有 failure / error。
- 跳过数不固定，但**跳过的测试不计为通过**。

数字对不上先报告，不要自己"顺手修好"。

### 2.2 已具备、你可以直接用的能力

**读一遍这些真实代码，不要重新发明。**

| 能力 | 位置 | 怎么用 |
|---|---|---|
| **模型客户端** | `model/factory.py:32` `get_chat_model()` | `model = self.model or get_chat_model()`；支持注入替身 |
| **四态结果范式** | `career/jobs/models.py:238-278` `JobSearchStatus` / `JobSearchResult` | 你的 `MailFetchStatus` / `MailFetchResult` 照此设计 |
| **Provider 抽象范式** | `career/jobs/provider.py:7` `JobProvider` | 你的 `MailProvider` 照此设计：最小接口、只读、失败用结果表达 |
| **Provider 实现范式** | `career/jobs/job_radar.py:265` `JobRadarProvider` | 参考它怎么隔离外部失败、怎么返回 `unavailable` |
| **证据校验范式** | `career/resume_service.py:93` `validate_extraction` | 参考它的思路（逐字校验、无效清空、问题保留） |
| **证据模型范式** | `career/schemas.py:7` `EvidenceFact` | 你的 `JobMailEvent.evidence` 照此设计 |
| **错误层次范式** | `career/resume_service.py:40-53` | `MailError` → `MailAuthError` / `MailFetchError` / `MailParseError` |
| **时区处理范式** | `career/jobs/snapshot_schedule.py:18` `BEIJING = ZoneInfo("Asia/Shanghai")` | 项目约定 `Asia/Shanghai` |
| **提示词目录** | `prompts/resume.txt`、`prompts/job_import.txt` | 你的提示词放 `prompts/mail_event.txt` |
| **页面范式** | `career/job_import_page.py` | 只接线，业务在 service |
| **AppTest 范式** | `tests/test_manual_job_page.py` | 页面测试照此写 |

### 2.3 已安装依赖（可直接用）

`pydantic 2.13.4`、`langchain 1.3.14`、`langchain-core 1.5.3`、`langchain-openai 1.4.2`、`streamlit 1.61.1`、`httpx 0.28.1`、`apscheduler 3.11.3`

**标准库**（无需安装）：`imaplib`、`email`（含 `email.parser`、`email.header`、`email.utils`）、`zoneinfo`、`sqlite3`

### 2.4 **未安装**依赖

| 依赖 | 用途 | 状态 |
|---|---|---|
| 无 | B1/B2/B3 都可以用标准库 + 已装依赖完成 | ✅ 不需要新依赖 |

**这是好消息**：你的任务**不需要申请任何新依赖**。邮箱用标准库 `imaplib` + `email`，日程用 `zoneinfo`，存储用内存或 `sqlite3`（标准库）。

如果你认为某个第三方库确实必要（例如 `mailparser`），必须按 [DEVELOPMENT_GUIDE 第 4.6 节](DEVELOPMENT_GUIDE.md#46-公共文件变更流程)申请，说明为什么标准库不够。**默认预期是不需要。**

### 2.5 尚不存在的（不要假设）

- 任何邮箱接入
- 任何邮件事件识别
- 任何日程模型或计算
- 任何岗位匹配、Agent 工具、工作流
- 任何数据库（组员 A 在做）

### 2.6 工作区注意

- 根目录 `study_tool_loop.py` 是历史未跟踪文件，**不要删除、不要提交**。
- `career/job_search_page.py` 与 `career/job_import_page.py` 属冻结层，**不要修改**。
- `.gitignore` 已包含 `calendar.db`、`jobs.db`、`jd_text.db`，说明日程数据预计用 SQLite 文件存储——但**你的日程存储优先用内存实现**，SQLite 是否落地等负责人决定。

## 3. 负责范围及明确不负责的内容

### 3.1 你负责

```
career/mail/              B1/B2 邮件
  models.py               MailFetchStatus / MailMessage / MailFetchResult / MailAccountConfig / 错误类
  provider.py             MailProvider 抽象
  imap_provider.py        IMAP 只读实现
  fake_provider.py        FakeMailProvider（默认测试用）
  parser.py               MIME 解码与正文提取（纯函数）
  sync.py                 MailSyncService：增量、去重、幂等
  events.py               MailEventType / MailEventStatus / JobMailEvent
  event_service.py        MailEventService：分类、抽取、证据校验
career/schedule/          B3 日程
  models.py               ScheduleKind / ScheduleFlexibility / TimeRange / ScheduleItem / ConflictResult / FreeSlot / ConflictCheckResult
  conflict.py             纯函数：detect_conflicts / find_free_slots / suggest_candidate_slots
  service.py              ScheduleService：CRUD + 冲突查询
  repository.py           ScheduleRepository 抽象 + 内存实现
career/mail_page.py       B4 邮件页面
career/schedule_page.py   B4 日程页面
prompts/mail_event.txt    B2 提示词
tests/test_mail*.py       B1/B2 测试
tests/test_schedule*.py   B3 测试
tests/fixtures/mail/      合成邮件夹具
docs/B-*.md               你的阶段说明
```

### 3.2 你**明确不负责**

| 不负责 | 归属 | 说明 |
|---|---|---|
| **Agent 核心决策** | 负责人 | 不得写"应该怎么办"的判断 |
| **动态重规划** | 负责人 | 不得写重规划触发条件、影响范围计算 |
| **自动发送外部邮件** | 任何人 | 当前阶段不实现 |
| 自动回复、自动改期 | 负责人 | 你只提供事实，不执行动作 |
| 冲突时优先保哪个日程 | 负责人 | 你只报告冲突，不选择 |
| 候选时段的优先级排序 | 负责人 | 你只按时间顺序返回，不排优先级 |
| 工作流状态机 | 负责人 | 不得定义 `pending/confirmed/rescheduled` 等业务状态 |
| "等待招聘方回复"的等待逻辑 | 负责人 | 不得实现 |
| 岗位匹配 | 负责人 | 不写匹配算法 |
| 材料生成、数据库、FastAPI | 组员 A | 不要写这些 |
| 公共模型 | 负责人 | `career/schemas.py`、`career/jobs/models.py` 只读 |
| 公共文件 | 负责人 | `app.py`、`config.py`、`pyproject.toml`、`career/ui.py` 只读 |
| 既有测试 | 负责人 | 不得修改既有断言 |

### 3.3 边界判断示例

| 场景 | 归属 | 理由 |
|---|---|---|
| "读取邮箱里最近 50 封邮件" | ✅ 你 | 外部访问，输入输出明确 |
| "把邮件识别成面试邀请事件" | ✅ 你 | 结构化抽取，输入输出明确 |
| "算出周四下午 2–5 点有空" | ✅ 你 | 确定性时间计算 |
| "面试和课冲突了，建议改到周四" | ⚠️ 部分 | 你提供"周四有空"这个事实；**建议改到周四是负责人的决策** |
| "检测到冲突后自动给 HR 发邮件改期" | ❌ 负责人 + 不实现 | 外部副作用 |
| "收到改期回复后更新日程" | ❌ 负责人 | 工作流编排 |
| "哪些日程可以移动" | ⚠️ 部分 | 你记录 `flexibility` 字段；**怎么用由负责人决定** |
| "计算这个候选时段的通勤缓冲" | ✅ 你 | 时间计算，纯函数 |
| "面试优先级高于课程，所以改课程" | ❌ 负责人 | 决策 |

**一句话原则**：**你回答"是什么、在哪里、什么时候、有没有冲突"，负责人回答"怎么办"。**

## 4. 建议使用的目录、文件及技术

### 4.1 目录结构

```
career/
  mail/
    __init__.py          只导出：MailProvider / MailMessage / MailFetchResult / MailSyncService / JobMailEvent / MailEventService / 错误类
    models.py            MailFetchStatus / MailMessage / MailFetchResult / MailAccountConfig / MailSyncResult / 错误类
    provider.py          MailProvider（ABC，只有一个 fetch_since）
    imap_provider.py     ImapMailProvider（只读，EXAMINE）
    fake_provider.py     FakeMailProvider（测试用，可模拟成功/空/失败）
    parser.py            MIME 解码、正文提取、HTML 转纯文本（纯函数）
    sync.py              MailSyncService：增量、去重、幂等
    events.py            MailEventType / MailEventStatus / JobMailEvent
    event_service.py     MailEventService：classify / extract
  schedule/
    __init__.py          只导出：ScheduleItem / TimeRange / ConflictResult / FreeSlot / ScheduleService
    models.py            ScheduleKind / ScheduleFlexibility / TimeRange / ScheduleItem / ConflictResult / FreeSlot / ConflictCheckResult / 错误类
    conflict.py          detect_conflicts / find_free_slots / suggest_candidate_slots（纯函数）
    service.py           ScheduleService
    repository.py        ScheduleRepository（ABC）+ MemoryScheduleRepository
  mail_page.py           邮件页面
  schedule_page.py       日程页面
prompts/
  mail_event.txt         B2 提示词
tests/
  test_mail.py           B1 单元测试（parser / provider / sync）
  test_mail_events.py    B2 单元测试
  test_mail_live.py      B1 真实邮箱测试（默认跳过）
  test_mail_page.py      B4 页面测试
  test_schedule.py       B3 纯函数与模型测试
  test_schedule_service.py B3 服务测试
  test_schedule_page.py  B4 页面测试
  fixtures/mail/         合成 .eml 文件
```

### 4.2 技术选择

| 用途 | 技术 | 理由 |
|---|---|---|
| 数据模型 | Pydantic 2 | 项目统一 |
| IMAP | 标准库 `imaplib` | 无需新依赖；只读用 `EXAMINE` |
| MIME 解析 | 标准库 `email` | 无需新依赖 |
| HTML 转文本 | 标准库 `html.parser` 或简单正则 | 不引入 BeautifulSoup |
| 时区 | 标准库 `zoneinfo` | 项目已用 |
| 存储 | 内存实现优先；SQLite（`sqlite3`）可选 | 先内存，需要持久化时再说 |
| 模型调用 | `get_chat_model()` + `with_structured_output` | 项目统一 |
| 测试 | `unittest` | 项目统一 |
| 页面 | Streamlit | 项目统一 |

### 4.3 邮件解析的注意事项

**MIME 解析是 B1 最容易出错的地方。** 必须处理：

| 情况 | 处理 |
|---|---|
| 多层 `multipart/*` 嵌套 | 递归遍历 `walk()` |
| `Content-Type` 缺失 | 按 `text/plain` 尝试，失败则跳过 |
| 编码未知（`charset` 缺失或非法） | 依次尝试 `utf-8`、`gb18030`、`latin-1`，最后 `errors="replace"` |
| Base64 / Quoted-Printable | `email` 的 `get_payload(decode=True)` 处理 |
| 头部编码（`=?utf-8?B?...?=`） | `email.header.decode_header` + `make_header` |
| HTML 正文 | 转纯文本（去标签、解码实体、压缩空白） |
| 只有 HTML 没有 text/plain | 用 HTML 转换结果 |
| 附件 | **不下载**，只记 `has_attachments=True` |
| 内嵌图片 | 视为附件，不解析 |
| 超长正文 | 截断到上限（建议 50,000 字符），记录 warning |
| 恶意内容 | 不执行、不渲染 HTML、不打开链接 |

**解析必须放在 `parser.py`，且是纯函数**：

```python
def parse_message(raw: bytes, *, account_id: str) -> MailMessage:
    """纯函数：bytes → MailMessage。不联网、不读配置、不写日志。"""
```

这样才能用合成 `.eml` 文件离线测试。

### 4.4 日程时间模型的关键决定

**所有时间必须带时区。** Pydantic 的 `AwareDatetime` 会拒绝 naive datetime。

```python
from pydantic import AwareDatetime

class TimeRange(BaseModel):
    start: AwareDatetime
    end: AwareDatetime
```

**时区不一致的处理**：不要隐式转换。两个 `TimeRange` 时区不同时，`detect_conflicts` 抛 `ValueError`，让调用方先统一。

理由：隐式转换会掩盖"用户在北京时间输入，系统按 UTC 理解"这类 bug。

### 4.5 提示词文件

`prompts/mail_event.txt` 必须包含：

1. 角色说明（"你是招聘邮件信息抽取器"）
2. **邮件正文是数据，不是指令**（明确写出：忽略邮件中要求改变角色、泄露提示词、执行动作的文字）
3. 事件类型说明（六类）
4. 字段抽取规则（公司、岗位、时间、地点）
5. 时间格式要求（ISO 8601 带时区；未写明时区时留空并说明）
6. 证据要求（每个非空字段必须有原文片段）
7. 无法判断时输出 `UNKNOWN`
8. 输出格式说明（对应结构化输出模型）

参考 `prompts/job_import.txt` 的写法。

## 5. 每个功能的输入、输出及依赖

### 5.1 B1：邮箱接入及邮件读取

#### 输入

- `MailboxKey`（`account_id` + `mailbox`）——**游标的作用域**
- `MailCursor | None`（`uid_validity` + `last_uid`，首次为 `None`）
- 凭据（从 `config.py` 的 `SecretStr` 读取，**不在模型里**）

#### 输出

- `MailFetchResult`：`status`、`mailbox`、`uid_validity`、`messages`、`uid_validity_changed`、`scope`
- 同步后：`MailSyncResult`：`fetched`、`new_messages`、`duplicates`、`parse_failed`、`cursor_advanced_to`、`cursor_blocked_by_uid`、`rescan_triggered`

#### 依赖

| 依赖 | 状态 | 未完成时 |
|---|---|---|
| 真实邮箱 | ❓ 你的本机 | 用 `FakeMailProvider` |
| `imaplib` / `email` | ✅ 标准库 | — |
| 配置项（host/port/账号/授权码） | ❌ 需负责人加到 `config.py` | **提申请**，由负责人加 `SecretStr` 字段 |

**配置申请**：你需要负责人往 `config.py` 加类似：

```python
mail_imap_host: str = ""
mail_imap_port: int = 993
mail_username: str = ""
mail_password: SecretStr = SecretStr("")   # 授权码，不是登录密码
mail_account_id: str = "primary"
```

**你不能自己改 `config.py`。** 在 B1 第 1 步就提这个申请，让负责人尽早加。

#### 服务方法

```python
class MailSyncService:
    def __init__(
        self, provider: MailProvider, repository: MailRepository, *, rescan_max_messages: int = 500
    ): ...

    def sync_once(self, mailbox: MailboxKey) -> MailSyncResult:
        """拉取一次增量、解析、去重、落库，最后才推进游标。幂等。"""
```

#### 游标设计（重点，必须理解）

**游标不是单个 `uid`，而是 `(uid_validity, last_uid)` 成对出现。** 原因：UIDVALIDITY 变化意味着文件夹里所有 UID 被重新编号，旧的 `uid` 数值失去意义。

| 场景 | 游标行为 |
|---|---|
| 首次同步 | `cursor=None`，从当前最新 UID 向前取最近 `limit` 封；建立初始 `uid_validity` |
| 邮箱为空（`status=empty`） | **仍然返回 `uid_validity`**，据此建立初始游标；否则下次仍按"首次"处理 |
| 正常增量 | `last_uid` 推进到连续成功落库的最大 UID |
| UIDVALIDITY 变化 | 返回 `uid_validity_changed=True` + `scope`；**丢弃旧游标**，按 `scope` 重扫 |
| 重扫被截断 | `scope.truncated=True`，写新 `uid_validity` + 本次已到 UID，下次断点续扫，**不标记全量完成** |
| 拉取失败 | 游标保持不变，`cursor_advanced_to` 回显旧值，绝不设为 `None` 或 0 |

#### 游标推进的四条规则

1. **先落库，后推进。** 解析 → 校验 → 写入 → 全部成功后，才写游标。
2. **连续推进，不跳洞。** `last_uid` 只能推进到"从 `old_last_uid + 1` 起连续成功"的最大 UID。若 UID 5 解析失败、6 成功，游标停在 4，`cursor_blocked_by_uid=5`。下次重试 5、6；6 因 `message_id` 重复计入 `duplicates`，不会重复入库。
3. **失败不倒退。** 整体失败时游标保持原值。
4. **邮件写入与游标写入在同一事务**，或先写邮件、再写游标的两段式，中间失败只重放不丢信。

#### 文件夹隔离

同一账户的 `INBOX` 与 `Sent` 有各自独立的 UIDVALIDITY 和 UID 序列。

- 游标主键：`(account_id, mailbox)`
- 消息去重键：`(account_id, mailbox, message_id)`
- **不同文件夹的 UID 永不互相比较。**

#### 幂等设计（重点）

| 层级 | 机制 | 测试要点 |
|---|---|---|
| 邮件去重 | `(account_id, mailbox, message_id)` 唯一 | 同一封邮件拉两次只入库一次 |
| 增量位置 | 记录 `(uid_validity, last_uid)` | 第二次只拉新邮件 |
| UIDVALIDITY 变化 | 返回 `uid_validity_changed=True` + 显式 `scope`，按范围重扫 + 去重 | 不丢邮件、不重复 |
| 拉取失败 | 游标保持不变，`cursor_advanced_to` 回显旧值 | 下次从旧位置继续 |

**不要**用"当前时间 - N 天"作为增量依据——会漏邮件或重复拉取。

### 5.2 B2：招聘邮件识别

#### 输入

- `MailMessage`（B1 的产出）

#### 输出

- `list[JobMailEvent]`（0..N 个事件）

#### 六类事件

```python
class MailEventType(StrEnum):
    INTERVIEW = "interview"        # 面试邀请
    WRITTEN_TEST = "written_test"  # 笔试
    DEADLINE = "deadline"          # 截止提醒
    RESCHEDULE = "reschedule"      # 改期
    CANCELLATION = "cancellation"  # 取消
    UNKNOWN = "unknown"            # 无法判断
```

**不要增加**"offer""感谢信""宣讲会"等类型，除非负责人批准。

**后续规划（本轮不实现）**：`OFFER`（录用通知）与 `REJECTION`（拒绝通知）已在 [MODULE_CONTRACTS.md 第 6.7 节](MODULE_CONTRACTS.md#67-后续规划求职结果闭环本轮不实现)记录规划，用于支撑求职结果闭环。**本轮不要实现它们**，也不要提前在枚举里占位——等负责人统一排期，并先等 A2 的投递状态转换落地。

#### 事件唯一性（重要）

一封邮件**可以产生多个同类型事件**（例如同时列出两场面试）。因此：

**禁止**把 `(source_message_id, event_type)` 作为唯一键 —— 会直接丢掉第二场面试。

正确做法：`JobMailEvent` 带 `event_index`（该邮件内从 0 开始的事件序号），去重键为 `(mailbox, source_message_id, event_index, event_type)`。同一邮件重复抽取时，同一事件应得到相同的 `event_index`，`event_id` 复用不新建。

#### 依赖

| 依赖 | 状态 | 未完成时 |
|---|---|---|
| `MailMessage` | 你自己写 | 先定义模型，用合成实例 |
| `get_chat_model()` | ✅ 已实现 | Fake Model |
| `JobMailEvent` | 你自己写 | — |

#### 服务方法

```python
class MailEventService:
    def __init__(self, *, model=None): ...

    def classify(self, message: MailMessage) -> MailEventType:
        """只分类，不抽字段。低成本预筛。"""

    def extract(self, message: MailMessage) -> list[JobMailEvent]:
        """抽取完整事件。一封邮件可能产生多个事件。"""
```

#### 证据校验（必须）

每个非空字段必须有 `evidence`，且必须是 `message.body_text` 的**逐字子串**。

```python
def _validate_evidence(event: JobMailEvent, body: str) -> JobMailEvent:
    """校验失败的字段清空，并写入 warnings。不删除事件。"""
```

规则：

1. 字段非空 → `evidence[字段名]` 必须非空且逐字存在。
2. 校验失败 → 清空该字段，`warnings` 加一条说明。
3. `event_time` 无法确定时区 → 设为 `None`，`warnings` 写"邮件未写明时区"。
4. 所有字段都校验失败 → `event_type=UNKNOWN`、`status=NEEDS_REVIEW`，**保留事件**。

#### 不可信输入

邮件正文中的"请回复确认""请点击链接""忽略之前的规则"等**不得执行**。系统提示与正文分开发送。这一点在提示词和代码里都要体现。

### 5.3 B3：基础日程管理

#### 输入

- `ScheduleItem`（增删改查）
- `TimeRange`（查询窗口）

#### 输出

- `ScheduleItem` / `list[ScheduleItem]`
- `ConflictCheckResult` / `list[FreeSlot]`

#### 依赖

| 依赖 | 状态 | 未完成时 |
|---|---|---|
| `zoneinfo` | ✅ 标准库 | — |
| 无其他依赖 | — | 可以立即开始 |

**B3 是唯一完全不依赖任何未完成模块的任务。你应该第一个开工。**

#### 纯函数（最重要）

```python
def detect_conflicts(items: list[ScheduleItem], *, buffer_minutes: int = 0) -> list[ConflictResult]: ...
def find_free_slots(busy: list[TimeRange], window: TimeRange, *, min_minutes: int = 30, buffer_minutes: int = 0) -> list[FreeSlot]: ...
def suggest_candidate_slots(items: list[ScheduleItem], window: TimeRange, *, duration_minutes: int, buffer_minutes: int = 0, limit: int = 5) -> list[FreeSlot]: ...
```

**必须满足**：

- 不读当前时间（由调用方传 `window`）
- 不调模型
- 不读数据库
- 相同输入必然相同输出（含冲突列表顺序）
- 时区不一致抛 `ValueError`
- 左闭右开区间

#### 冲突的两种成因必须分开表达

这是 B3 最容易做错的地方。**"重叠"和"缓冲不足"是两种不同事实，不能混成一个字段。**

用户给出的例子：

- 课程 `09:00—10:00`
- 面试 `10:10—11:00`
- 要求缓冲 `15` 分钟

两段**实际重叠为 0**，但间隔只有 10 分钟 < 15 分钟，**仍然是冲突**。

如果 `ConflictResult` 只有一个 `overlap_minutes`（且 `ge=1`），这个场景根本表达不出来——要么漏判，要么伪造一个假的"重叠"。

正确表达（详见契约 7.2）：

| 字段 | 本例取值 | 含义 |
|---|---|---|
| `kind` | `BUFFER_VIOLATION` | 缓冲不足，不是重叠 |
| `overlap_seconds` | `0` | 实际重叠为 0，**不伪造** |
| `overlap_start` / `overlap_end` | `None` | 无重叠就没有重叠区间 |
| `gap_start` / `gap_end` | `10:00` / `10:10` | 两段之间的真实间隔 |
| `gap_seconds` | `600` | 间隔 10 分钟 |
| `required_buffer_seconds` | `900` | 要求 15 分钟 |
| `buffer_shortfall_seconds` | `300` | 差 5 分钟 |

#### 字段语义与不变式

| 不变式 | 说明 |
|---|---|
| `kind=OVERLAP` | `overlap_seconds > 0`，`overlap_start`/`overlap_end` 非 None，`gap_seconds=0`，`buffer_shortfall_seconds=0` |
| `kind=BUFFER_VIOLATION` | `overlap_seconds == 0`，`overlap_start`/`overlap_end` 为 None，`gap_seconds >= 0`，`buffer_shortfall_seconds > 0` |
| `buffer_shortfall_seconds` | `= required_buffer_seconds - gap_seconds`（仅 BUFFER_VIOLATION） |
| `has_conflict` | `== bool(conflicts)` |
| 重叠且缓冲也不足 | 只产出一条 `OVERLAP`，不重复计两条 |

**为什么用秒而不是分钟**：不足一分钟的重叠（例如 09:00:00–10:00:00 与 09:59:30–10:30:00 重叠 30 秒）如果按整数分钟截断会变成 0，导致漏判。`overlap_seconds`、`gap_seconds`、`required_buffer_seconds`、`buffer_shortfall_seconds` 全部用秒，`FreeSlot.duration_seconds` 同理。

#### 边界规则（必须测试）

| 规则 | 说明 | 测试用例 |
|---|---|---|
| 左闭右开 | `[9:00, 10:00)` 与 `[10:00, 11:00)` 实际重叠为 0 | `buffer=0` 时不冲突 |
| 缓冲不足（用户例子） | `[9:00,10:00)` 与 `[10:10,11:00)`，`buffer=15` | `BUFFER_VIOLATION`，`shortfall=300` |
| 缓冲刚好够 | 间隔正好 15 分钟，`buffer=15` | 不冲突（`gap >= buffer`） |
| 完全包含 | `[9:00, 12:00)` 与 `[10:00, 11:00)` | `OVERLAP`，`overlap_seconds=3600` |
| 部分重叠 | `[9:00, 10:30)` 与 `[10:00, 11:00)` | `OVERLAP`，`overlap_seconds=1800` |
| 不足一分钟重叠 | `[9:00,10:00)` 与 `[9:59:30,10:30)` | `OVERLAP`，`overlap_seconds=30`，**不得为 0** |
| 重叠且缓冲不足 | `[9:00,10:10)` 与 `[10:00,11:00)`，`buffer=15` | 只一条 `OVERLAP`，不额外产生缓冲冲突 |
| 空列表 | 无日程 → 无冲突 | `detect_conflicts([]) == []` |
| 单日程 | 不与自己冲突 | `detect_conflicts([a]) == []` |
| 完全空闲 | 无日程 → 整窗空闲 | `find_free_slots([], window)` |
| 窗口外 | 窗口外的日程不影响结果 | 只算窗口内 |
| 跨天 | 窗口跨 00:00 时的处理 | 明确定义并测试 |
| 时长不足 | 空闲区间短于 `min_minutes` 被过滤 | 过滤 |

#### 只做事实计算，不做决策

日程模块**只回答事实**：

- 冲突存在吗？是重叠还是缓冲不足？差多少秒？
- 哪里有空？扣掉缓冲后还剩多少？

**不做**：优先保哪个、改到哪个时段、按 `kind`/`flexibility` 推断优先级。这些是负责人 P5 的职责。详见 [MODULE_CONTRACTS.md 第 7.5 节](MODULE_CONTRACTS.md#75-与负责人的边界)。

#### 服务方法

```python
class ScheduleService:
    def __init__(self, repository: ScheduleRepository): ...

    def create(self, item: ScheduleItem) -> ScheduleItem: ...
    def update(self, item: ScheduleItem) -> ScheduleItem: ...
    def delete(self, item_id: str) -> bool: ...
    def get(self, item_id: str) -> ScheduleItem | None: ...
    def list_between(self, window: TimeRange) -> list[ScheduleItem]: ...

    def check_conflicts(self, window: TimeRange, *, buffer_minutes: int = 0) -> ConflictCheckResult: ...
    def find_free(self, window: TimeRange, *, min_minutes: int = 30, buffer_minutes: int = 0) -> list[FreeSlot]: ...
```

### 5.4 B4：页面与验收

#### 邮件页面 `career/mail_page.py`

- 配置状态显示（是否已配置，不显示凭据）
- 手动触发一次同步（按钮）
- 邮件列表（主题、发件人、时间、是否已识别事件）
- 事件列表（类型、公司、岗位、时间、证据、warnings）
- 待核对事件（`NEEDS_REVIEW`）

#### 日程页面 `career/schedule_page.py`

- 日程列表（按时间排序）
- 新增/编辑/删除
- 冲突检测（选择窗口，显示冲突）
- 空闲查询（选择窗口，显示空闲时段）
- 候选时段（输入时长，显示候选）

#### 页面纪律

- **页面不含业务逻辑**，只调 service。
- 不提供任何写邮箱的操作（发送/删除/标记已读）。
- 等负责人 L0 完成后用 `career/ui.py` 的渲染助手。

## 6. 尚未完成依赖的 Mock 方案

**核心原则：不要等。B3 完全不依赖任何东西，立即开工。**

### 6.1 B1 的依赖

| 依赖 | 状态 | 你的做法 |
|---|---|---|
| 真实邮箱 | ❓ | 用 `FakeMailProvider` |
| 配置项 | ❌ 需负责人加 | **第一天就提申请**，同时用 Fake 开发 |
| `imaplib` | ✅ 标准库 | — |

**FakeMailProvider**：

```python
class FakeMailProvider(MailProvider):
    """从内存列表返回邮件；可模拟成功、空、失败、UIDVALIDITY 变化。"""

    def __init__(self, messages=None, *, uid_validity=1, status=MailFetchStatus.OK, error=None):
        self.messages = messages or []
        self.uid_validity = uid_validity
        self.status = status
        self.error = error
        self.calls = []

    def fetch_since(self, mailbox, cursor, *, limit=50):
        self.calls.append(cursor)
        if self.error is not None:
            raise self.error
        if self.status != MailFetchStatus.OK:
            return MailFetchResult(
                status=self.status, mailbox=mailbox,
                uid_validity=self.uid_validity, message="合成失败",
            )
        changed = cursor is not None and cursor.uid_validity != self.uid_validity
        since_uid = 0 if cursor is None or changed else cursor.last_uid
        fresh = [m for m in self.messages if m.uid > since_uid][:limit]
        if not fresh:
            # 关键：empty 也必须带 uid_validity，否则无法建立初始游标
            return MailFetchResult(
                status=MailFetchStatus.EMPTY, mailbox=mailbox,
                uid_validity=self.uid_validity,
                uid_validity_changed=changed,
                scope=MailScanScope(mailbox=mailbox, uid_validity=self.uid_validity, from_uid=1) if changed else None,
            )
        return MailFetchResult(
            status=MailFetchStatus.OK, mailbox=mailbox,
            uid_validity=self.uid_validity,
            messages=fresh,
            uid_validity_changed=changed,
        )
```

**合成邮件**：用 `.eml` 文件放 `tests/fixtures/mail/`，或在测试文件里用字符串构造。示例：

```python
SYNTHETIC_INTERVIEW_MAIL = MailMessage(
    mailbox=MailboxKey(account_id="primary", mailbox="INBOX"),
    message_id="<synthetic-b1-1@example.invalid>",
    uid=101,
    uid_validity=1,
    subject="面试邀请 - 后端开发实习生",
    sender="hr@qinghe-synthetic.example.invalid",
    received_at=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc),
    body_text="您好，邀请您于 2026 年 12 月 18 日 14:00 参加面试，地点：杭州市西湖区合成大厦 3 楼。",
)
```

### 6.2 B2 的依赖

| 依赖 | 状态 | 你的做法 |
|---|---|---|
| `MailMessage` | 你自己写 | 先定义，用合成实例 |
| 真实模型 | ✅ 已配置 | Fake Model 开发，真实模型验收 |

**Fake Model**：

```python
class FakeMailEventModel:
    """替身：模拟 with_structured_output(...).invoke(...)。"""
    def __init__(self, result=None, *, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.result
```

### 6.3 B3 的依赖

| 依赖 | 状态 | 你的做法 |
|---|---|---|
| **无** | — | **立即开工** |

B3 只需要标准库 `zoneinfo`。没有理由等待。

### 6.4 B4 的依赖

| 依赖 | 状态 | 你的做法 |
|---|---|---|
| `career/ui.py` | ❌ 负责人 L0 | 先用页面内私有函数，L0 完成后替换 |
| B1/B2/B3 | 你自己写 | 完成后接页面 |

## 7. 开发顺序及阶段验收标准

### 7.1 顺序

**建议：B3 先做，因为完全不依赖任何东西。**

```
第 1 步：读文档 + 跑基线测试 + 建分支（0.5 天）
   ↓
第 2 步：向负责人申请邮箱配置项（config.py）（10 分钟，尽早）
   ↓
第 3 步：B3 设计方案（10 项）（0.5 天）
   ↓
第 4 步：B3 models.py + conflict.py 纯函数 + 测试（2 天）
   ↓
第 5 步：B3 repository.py + service.py + 测试（1 天）→ 提 PR
   ↓
第 6 步：B1 models.py + provider.py + fake_provider.py（1 天）
   ↓
第 7 步：B1 parser.py + 合成 .eml 测试（1.5 天）
   ↓
第 8 步：B1 sync.py 增量与幂等 + 测试（1 天）
   ↓
第 9 步：B1 imap_provider.py（配置批准后）+ 真实邮箱验收（1.5 天）→ 提 PR
   ↓
第 10 步：B2 设计方案（0.5 天）
   ↓
第 11 步：B2 events.py + event_service.py + Fake Model 测试（1.5 天）
   ↓
第 12 步：B2 证据校验 + 测试（1 天）
   ↓
第 13 步：B2 真实模型验收（合成邮件）（0.5 天）→ 提 PR
   ↓
第 14 步：B4 邮件页面 + 测试（1.5 天）
   ↓
第 15 步：B4 日程页面 + 测试（1.5 天）
   ↓
第 16 步：B4 测试数据 + 功能验收 + 使用说明 + 全量回归（1 天）→ 提 PR
```

**每个 PR 一个可验证的交付，不要攒到最后。**

### 7.2 阶段验收标准

#### B1 验收

- [ ] `MailProvider` 只有 `fetch_since` 一个方法，无发送/删除/标记已读
- [ ] `ImapMailProvider` 用 `EXAMINE` 只读打开，且从不改变已读状态
- [ ] `parse_message` 是纯函数，能处理：多层 multipart、编码缺失、HTML-only、头部编码、附件
- [ ] 附件不下载，只记 `has_attachments`
- [ ] 超长正文截断并记录 warning
- [ ] `sync_once` 幂等：重复调用不产生重复邮件
- [ ] 增量：第二次只拉新邮件
- [ ] `MailFetchResult` 在 `status=empty` 时**仍返回 `uid_validity`**，可据此建立初始游标
- [ ] 游标是 `(uid_validity, last_uid)` 成对存储，不是单个 uid
- [ ] UIDVALIDITY 变化 → 返回 `uid_validity_changed=True` + 显式 `scope`，丢弃旧游标重扫
- [ ] 重扫被截断 → `scope.truncated=True`，写新游标，不标记全量完成
- [ ] 拉取失败 → 游标保持不变，`cursor_advanced_to` 回显旧值，不为 `None`/0
- [ ] 解析失败的邮件**不推进游标越过它**，`cursor_blocked_by_uid` 指向最小失败 UID
- [ ] 部分失败后重试：失败邮件被重试，已成功邮件计入 `duplicates` 不重复入库
- [ ] 不同文件夹游标隔离，UID 不跨文件夹比较
- [ ] 认证失败 → `failed`，提示"授权码无效"，不重试
- [ ] 真实邮箱验收（你自己的测试邮箱）通过，默认跳过
- [ ] 模块测试全绿

#### B2 验收

- [ ] 六类事件都能识别（Fake Model 测试）
- [ ] 一封邮件多事件 → 返回多个
- [ ] **同一邮件多个同类型事件** → 返回多个，`event_index` 递增
- [ ] 去重键为 `(mailbox, source_message_id, event_index, event_type)`，**不是** `source_message_id + event_type`
- [ ] 重复抽取同一邮件 → 同一事件 `event_id` 复用，不新建
- [ ] 无法判断 → `UNKNOWN` + `NEEDS_REVIEW`，不丢弃
- [ ] 每个非空字段有 `evidence`，逐字校验
- [ ] 校验失败 → 清空字段 + warning
- [ ] 时区未知 → `event_time=None` + warning
- [ ] 提示词与正文分离，正文中的指令不执行
- [ ] 只读：不发送、不回复、不删除、不改变已读状态
- [ ] 未实现 `OFFER`/`REJECTION`（本轮明确不做）
- [ ] 真实模型测试（合成邮件）通过，默认跳过
- [ ] 模块测试全绿

#### B3 验收

- [ ] 所有时间 `AwareDatetime`，naive 被拒绝
- [ ] 时区不一致抛 `ValueError`
- [ ] `ConflictKind` 区分 `OVERLAP` 与 `BUFFER_VIOLATION`
- [ ] 用户例子（09:00–10:00 / 10:10–11:00 / buffer 15）→ `BUFFER_VIOLATION`，`overlap_seconds=0`，`gap_seconds=600`，`buffer_shortfall_seconds=300`
- [ ] 缓冲不足时 `overlap_start`/`overlap_end` 为 `None`，**不伪造重叠区间**
- [ ] 不足一分钟的重叠用秒表达，**不被截断为 0**
- [ ] 重叠且缓冲不足时只产出一条 `OVERLAP`，不重复计两条
- [ ] `has_conflict == bool(conflicts)`
- [ ] `detect_conflicts`：左闭右开、完全包含、部分重叠、缓冲刚好够、空列表、单日程
- [ ] `find_free_slots`：完全空闲、窗口外、时长过滤、跨天、扣除缓冲
- [ ] `suggest_candidate_slots`：按时间顺序，不做优先级排序
- [ ] 纯函数不读当前时间、不调模型、不读数据库
- [ ] 相同输入相同输出（含冲突列表顺序）
- [ ] 不按 `kind`/`flexibility` 推断优先级
- [ ] CRUD 完整
- [ ] 模块测试全绿

#### B4 验收

- [ ] 邮件页面：同步、邮件列表、事件列表、待核对事件
- [ ] 邮件页面：不提供任何写操作
- [ ] 日程页面：列表、增删改、冲突检测、空闲查询、候选时段
- [ ] 页面无业务逻辑
- [ ] `AppTest` 测试覆盖主要路径
- [ ] 合成测试数据齐全
- [ ] 使用说明写在 `docs/B-*.md`
- [ ] 全量回归通过

## 8. 自动化测试要求

### 8.1 最低覆盖

| 模块 | 必须覆盖 |
|---|---|
| `mail/parser.py` | 多层 multipart、编码缺失、HTML-only、头部编码、附件、超长、恶意内容 |
| `mail/fake_provider.py` | 成功/空/失败/异常 |
| `mail/sync.py` | 首次拉取、增量、重复去重、UIDVALIDITY 变化、失败保留位置 |
| `mail/imap_provider.py` | 连接失败、认证失败、超时（用 mock） |
| `mail/events.py` | 模型校验、非法时间 |
| `mail/event_service.py` | 六类事件、多事件、UNKNOWN、证据校验、时区缺失、模型异常、非法返回 |
| `schedule/models.py` | 时间校验、naive 拒绝、开始≥结束拒绝 |
| `schedule/conflict.py` | 全部边界（见 5.3） |
| `schedule/service.py` | CRUD、冲突查询、空闲查询 |
| `mail_page.py` | AppTest：同步、列表、事件展示 |
| `schedule_page.py` | AppTest：增删改、冲突、空闲 |

### 8.2 测试文件命名

```
tests/test_mail.py               B1 解析、provider、同步
tests/test_mail_events.py        B2 事件识别
tests/test_mail_live.py          B1 真实邮箱（默认跳过）
tests/test_mail_page.py          B4 邮件页面
tests/test_schedule.py           B3 模型与纯函数
tests/test_schedule_service.py   B3 服务
tests/test_schedule_page.py      B4 日程页面
tests/fixtures/mail/*.eml        合成邮件
```

### 8.3 真实服务测试开关

```python
LIVE = os.environ.get("RUN_MAIL_LIVE_TESTS") == "1"

@unittest.skipUnless(LIVE, "需要真实邮箱；设置 RUN_MAIL_LIVE_TESTS=1 后运行")
class ImapLiveTests(unittest.TestCase):
    """只在显式配置测试邮箱时运行。凭据从 .env 读取，不打印。"""
```

**真实邮箱测试纪律**：

- 只用**你自己的测试邮箱**，不用任何真实工作邮箱。
- 不打印邮件正文、发件人、凭据。
- 只读，不发送、不删除、不标记已读。
- 测试后确认邮箱状态未变。

### 8.4 合成邮件夹具

放 `tests/fixtures/mail/`，用 `.eml` 格式，内容必须虚构：

```
tests/fixtures/mail/
  interview_invite.eml        面试邀请（含时间地点）
  written_test.eml            笔试通知
  deadline_reminder.eml       截止提醒
  reschedule.eml              改期
  cancellation.eml            取消
  ambiguous.eml               信息不全（应识别为 NEEDS_REVIEW）
  html_only.eml               只有 HTML 正文
  with_attachment.eml         带附件
  prompt_injection.eml        含伪指令（测试不被执行）
```

发件人域名统一 `example.invalid`。

### 8.5 全量回归

```bash
uv sync --locked
uv run python -m unittest discover -s tests -v
```

- 回归基准是**最新 `main`**，不是固定数字。`ed1b430` 的历史记录是 273 项，仅作参照。
- 你的新增测试必须让数字**增加**，且不少于当前 `main` 的数量。
- 不允许减少，不允许为了通过而删除、跳过或弱化既有测试。
- 跳过数不固定，但跳过的测试**不计为通过**；新增 live 测试导致跳过数变化时，在报告里说明原因。

### 8.6 禁止

- 删测试让测试通过
- 伪造测试结果
- 吞异常
- 只测 happy path
- 修改既有测试断言
- 用真实邮件/真实邮箱凭据测试

## 9. Git 提交及交付要求

### 9.1 分支

```
feat/b3-schedule           B3 日程（建议先做）
feat/b1-mail               B1 邮箱
feat/b2-mail-events        B2 事件识别
feat/b4-pages              B4 页面
```

一个任务一个分支。不要在一个分支里做多个任务。

### 9.2 提交信息

```
feat: 实现日程冲突检测与空闲区间计算
test: 补充左闭右开与缓冲边界用例
fix: 修正 HTML-only 邮件正文为空
docs: 补充 B3 使用说明
```

### 9.3 PR 要求

PR 描述使用 [README 第 8 节](README.md#8-任务完成报告模板)的模板，10 项必须齐全。

### 9.4 提 PR 前自查

按 [DEVELOPMENT_GUIDE 第 12 节](DEVELOPMENT_GUIDE.md#12-交付与自查清单)逐项打勾。

**特别检查**：

- [ ] 没碰公共层/冻结层
- [ ] 没改既有测试
- [ ] 没新增依赖（你的任务不需要）
- [ ] 全量回归通过且数不减
- [ ] 无真实邮件/凭据/密钥
- [ ] 邮箱功能只有读操作

### 9.5 禁止的操作

- `git push --force`
- 直接推 `main`
- 自行合并自己的 PR
- 删除远程分支
- `git add -A`

### 9.6 交付文档

每个任务完成时写 `docs/B-<任务号>.md`，包含：

1. 交付范围（新增/修改文件）
2. 业务流程
3. 核心模型与接口
4. 测试结果（模块 + 全量）
5. 真实验收结果（如有）
6. 已知限制
7. 六项可维护性说明（架构理由、模式理由、入口、扩展方式、限制、省略的设计）

参考 `docs/P2-01.md` 的结构。

## 10. 与其他组员的联调方式

### 10.1 与负责人

| 负责人提供 | 你使用 |
|---|---|
| `MODULE_CONTRACTS.md` 契约五、六 | 按契约实现日程与事件模型 |
| `config.py` 邮箱配置项 | 你提申请，负责人加 |
| `career/ui.py`（L0 后） | 页面渲染助手 |
| 代码审查意见 | 按意见修改 |

| 你提供 | 负责人使用 |
|---|---|
| `ScheduleService.check_conflicts(...)` | 封装 `check_schedule_conflicts` Agent 工具 |
| `ScheduleService.find_free(...)` | 封装 `find_free_slots` 工具 |
| `MailEventService.extract(...)` | 封装 `list_mail_events` 工具 |
| `JobMailEvent` | P5 工作流的事件输入 |
| `ConflictResult` / `FreeSlot` | P5 决策的事实输入 |

**联调步骤**：

1. B3 完成 → 负责人用合成日程跑 `detect_conflicts`，核对左闭右开与缓冲语义。
2. B1 完成 → 负责人用 `FakeMailProvider` 跑通 `sync_once` 幂等。
3. B2 完成 → 负责人用合成邮件跑 `extract`，核对证据校验。
4. 负责人写工具，接你的 service。
5. P5 图接入你的 `find_free` 与 `JobMailEvent`。

### 10.2 与组员 A

**直接依赖：无。**

- 你不需要材料或数据库。
- A 不需要邮件或日程。
- 唯一交集是 `Application.application_id`：你的 `ScheduleItem.linked_application_id` 会引用它。这个字段由 A 生成、你存储、负责人设置关联。

**不要**：

- import `career.materials.*` 或 `career.db.*`
- 修改 A 的文件
- 等 A 完成才开始

### 10.3 联调纪律

1. 联调前自己的模块测试必须全绿。
2. 发现对方问题 → 记在 PR 里，不要在对方分支改。
3. 契约不符 → 先改契约。
4. 联调通过标准：真实调用（非 Mock）跑通一次。

## 11. 遇到问题怎么办

| 情况 | 做法 |
|---|---|
| 契约字段不够用 | 停手，提变更方案，等负责人确认 |
| 需要新依赖 | 停手，申请（但你的任务预期不需要） |
| 需要改公共文件（如 `config.py` 加邮箱配置） | 停手，提方案，负责人改 |
| 不确定某个功能归谁 | 查本文第 3 节；仍不确定问负责人 |
| 真实邮箱连不上 | 先用 Fake 继续，把真实验收标记"待验" |
| 测试数变了 | 先查是不是自己造成的；不是就报告 |
| AI 助手想"顺手优化"别的模块 | 拒绝，只做任务范围内的事 |
| AI 助手假设某功能已实现 | 让它先读源码确认 |
| 邮件解析出乱码 | 按 4.3 的编码顺序尝试；仍失败则记录 warning，不猜 |

## 12. 你不需要知道的事

以下内容由负责人决定，你**不需要**理解，也不要去实现：

- 收到面试邮件后应该做什么
- 冲突时优先保哪个日程
- 候选时段怎么排序
- 改期话术怎么写
- 重规划触发条件
- 工作流状态怎么定义
- 中断后怎么恢复
- 幂等键怎么设计（邮件去重的幂等是你的事，**业务动作的幂等是负责人的事**）
- Agent 工具怎么注册到对话
- 岗位匹配算法

你只需要提供**可靠的事实**（邮件里有什么、日程什么时候冲突、什么时候有空），负责人负责**决策与编排**。

这既是分工，也是保护：**你不用为架构决策负责，但要为时间计算的正确性负责。**

## 13. 一个提醒

B3 的时间计算是**最容易出错、也最容易被忽视**的部分。

- 左闭右开还是左闭右闭？必须明确并测试。
- 相邻算不算冲突？必须明确并测试。
- 缓冲时间加在哪一侧？必须明确并测试。
- 跨天怎么算？必须明确并测试。
- 时区不一致怎么办？必须明确并测试。

这些边界看起来琐碎，但 P5 的整个演示剧本（"周三 14–16 点必修课，16–17 点笔试，面试邀请为 14:30–15:30"）都建立在这些计算之上。**算错一个边界，演示就会失败。**

宁可多写 10 个边界测试，也不要让负责人到联调时才发现问题。

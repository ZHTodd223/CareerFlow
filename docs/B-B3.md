# B3：基础日程管理与冲突检测交付说明

> 任务归属：组员 B。分支：`feat/b3-schedule`，PR #9。
> 初始实现基于 `main @ 0c885695`（提交 `569e159`）；PR 复审整改时已合入最新 `origin/main @ 889f892`（合并提交 `e9a9e4a`）。
> 本文说明 B3 实现、PR #9 复审整改与验证证据；不包含 B1、B2、B4，也不代表负责人已完成复审或合并。

## 1. 交付范围

B3 只新增以下文件，没有修改公共层、冻结层、既有测试、依赖清单或配置：

- `career/schedule/models.py`：日程值模型、冲突/空闲结果模型、日程错误层次。
- `career/schedule/conflict.py`：时间校验、时间重叠、缓冲冲突、空闲区间、候选时段的确定性纯函数。
- `career/schedule/repository.py`：`ScheduleRepository` 抽象与 `MemoryScheduleRepository`。
- `career/schedule/service.py`：`ScheduleService` 编排增删改查与两类查询，写入门槛与时间计算复用同一校验。
- `career/schedule/__init__.py`：按任务书只导出 `ScheduleItem`、`TimeRange`、`ConflictResult`、`FreeSlot`、`ScheduleService`。
- `tests/test_schedule.py`：模型、纯函数、边界、精度、时区、夏令时、重复 ID、极端缓冲与错误类测试。
- `tests/test_schedule_service.py`：内存仓储、日程服务、写入原子性、窗口边缘缓冲与跨记录时区校验测试。
- `docs/B-B3.md`：本交付说明与整改记录。

实现只使用标准库（含 `zoneinfo`、`datetime`、`functools.lru_cache`）与项目既有 Pydantic 2；未新增依赖，未调用大模型。合并 upstream 时只带入队友已合并的 main 变更，B3 自身没有修改其他队友模块或 `pyproject.toml` / `uv.lock` / `MODULE_CONTRACTS.md` 等公共文件。

## 2. 业务流程

### 2.1 日程增删改查与统一写入校验

1. 调用方构造完整的 `ScheduleItem`，Pydantic 校验标题长度、枚举、带时区时间、`start < end` 等结构约束。
2. `ScheduleService.create(item)` 不直接落库：先用计算侧同一套 `_normalize_schedule_items` 校验“既有日程 + 新日程”的**结果状态**。
3. `ScheduleService.update(item)` 同样校验“用新版本替换旧版本后的整库状态”，校验通过才委托 Repository 整体替换。`create/update` 校验或仓储写入失败时，旧记录、既有记录均保持不变。
4. 写入门槛校验的是日程占用时间 `time_range`：必须带时区、整秒精度、年份 1900–2200、真实时刻 `start < end`，且整库时间能被同一个时区规则解释。`created_at`、`updated_at` 等元数据只需满足模型的 aware 约束，不强制整秒，也不参与占用时间计算。
5. 校验不截断微秒、不转换调用方时区；成功的写入保留原始偏移与秒值。仅整库状态可被某个统一规则解释时才允许写入，避免写成功却让后续读取全部报错。
6. 内存仓储对写入和读出的对象做深拷贝。修改外部对象或查询结果不会改变库内日程。
7. `list_between(window)` 返回与窗口有非空交集（半开区间）的日程，按真实开始时刻、结束时刻、`item_id` 排序。
8. `create` 对重复 `item_id` 抛出 `ScheduleConflictError`；`update` 不存在时抛内置 `KeyError`；`delete` 不存在返回 `False`；`get` 不存在返回 `None`。

### 2.2 冲突检测与窗口边界语义

`ScheduleService.check_conflicts(window, buffer_minutes=...)`：

1. 读取一次库内全部日程并校验（同时保留查询窗口自带的时区规则作为参考），得到 UTC 真实区间。
2. **窗口内日程**：与 `window` 有非空交集的日程，和 `list_between(window)` 的定义完全一致。
3. **候选集合**：对每一条窗口内日程自身的完整区间向两侧各扩张 `buffer_minutes × 60` 秒，取这些扩张区间的并集；任何与其中至少一个区间有非空交集的日程进入候选集合。这样既包含窗口内的全部日程，也包含：
   - 紧邻窗口边界的外部日程；
   - 位于某条窗口内日程延伸出窗口的部分旁（重叠或缓冲不足）的外部日程。
4. 用纯函数 `detect_conflicts` 对候选集合做两两检查；随后只保留至少一方属于窗口内日程的冲突。
5. 返回范围：**报告所有至少一方与窗口有非空交集的冲突**，包括该方与窗口外邻居的冲突；**两条均在窗口外、彼此冲突但与窗口内日程无关的组合不返回**。每个无序对最多一条，不重复计数，不修改 `ConflictResult` 模型。
6. 用可注入时钟记录 `checked_at`（默认当前 UTC），组装 `ConflictCheckResult`。

对每一对日程（每个无序对只检查一次）：

- 先比较真实时刻：有正时长交集则为 `OVERLAP`。`overlap_seconds` 是精确整数秒，`gap_seconds=0`、`buffer_shortfall_seconds=0`，`required_buffer_seconds` 仍回显本次配置。
- 没有实际重叠时，取较早一段结束到较晚一段开始的真实间隔 `gap_seconds`。若 `gap_seconds < buffer_minutes × 60`，则为 `BUFFER_VIOLATION`；`overlap_*` 保持 `None/0`，`buffer_shortfall_seconds = required_buffer_seconds - gap_seconds > 0`。
- 既重叠又缓冲不足仍只产生一条 `OVERLAP`，不会重复计两条。
- 结果按 `(first_item_id, second_item_id)` 稳定排序；同一对中的 `first`/`second` 取候选按开始时刻、结束时刻、`item_id` 稳定排序后的输入先后顺序。

核心边界：

- 左闭右开：`[09:00,10:00)` 与 `[10:00,11:00)` 实际重叠为 0；`buffer=0` 不冲突，`buffer>0` 因间隔 `0 < buffer` 为 `BUFFER_VIOLATION`。
- 课程 `[09:00,10:00)`、面试 `[10:10,11:00)`、`buffer=15`：`BUFFER_VIOLATION`，`overlap_seconds=0`，`gap_seconds=600`，`required_buffer_seconds=900`，`buffer_shortfall_seconds=300`。
- 只查询面试 `[10:10,11:00)` 窗口时，`list_between` 仍只返回面试；`check_conflicts(..., buffer_minutes=15)` 把窗口前十分钟结束的课程作为面试的前邻接候选，报告同一条 300 秒缓冲不足。后邻接、刚好满足缓冲（无冲突）、差 1 秒（报告 1 秒不足）、窗口外长日程与邻项冲突，以及两条纯窗口外冲突被过滤均有测试。
- 不足一分钟的重叠（如 30 秒）仍为 `OVERLAP`，用秒计量，不按分钟截断。

### 2.3 空闲区间

`find_free_slots(busy, window, min_minutes=..., buffer_minutes=...)`：

1. 校验输入后把所有时间换算为 UTC 真实时刻。
2. 把每个忙区间向两侧各扩张 `buffer_minutes × 60` 秒，裁到窗口内；完全在窗口外的扩张后区间丢弃。
3. 对扩张后的区间按开始时刻排序并合并重叠/相接部分。
4. 取窗口内的补集；保留实际时长 `>= min_minutes × 60` 的区间，返回 `duration_seconds` 为实际整秒数。输出优先恢复窗口原时区；若该区间跨时区偏移变化，使原时区的原生比较/相减会与真实秒数不一致，则该区间的起止改用 UTC 表示。

`ScheduleService.find_free(...)` 把仓储内全部日程交给纯函数：窗口外的远处日程不影响窗口；紧邻窗口的日程虽然本体在窗口外，其缓冲仍可能伸入窗口，因此也必须预留。

### 2.4 候选时段

`suggest_candidate_slots(items, window, duration_minutes=..., buffer_minutes=..., limit=...)`：

- 复用 `find_free_slots` 计算空闲，过滤出实际时长足以容纳 `duration_minutes` 的空档。
- 按时间升序返回前 `limit` 个完整空档，`FreeSlot.duration_seconds` 是空档的实际可用秒数，不裁剪成需求时长。
- 所有日程只按占用时间参与计算，不按 `kind`/`flexibility` 改变结果，不评分、不推荐、不排序优先级。

### 2.5 时区、秒级精度与缓冲范围规则

- 模型层使用 `AwareDatetime`；naive datetime 被拒绝。`TimeRange` 校验 1900–2200 年范围，并按真实时刻检查 `start < end`。
- 计算函数要求同一组输入能被同一个时区规则解释，判定与输入顺序无关：先尝试输入自身提供的 `tzinfo`；仅当它们无法解释全部真实时刻时，才按需在标准 IANA 时区库中查找能统一解释全部样本的规则（结果只读缓存）。因此纽约冬季固定 `-05:00` 与夏季固定 `-04:00`、固定偏移与对应 IANA 表示、`UTC`/`Etc/UTC` 等等价别名可共存；上海与纽约/UTC 等不同真实偏移无法由同一规则解释时抛 `ScheduleValidationError`，不隐式改写输入。
- **写入校验与读取/计算使用同一规则与相同的推断能力**：只要服务接受过写入，使用固定偏移窗口或 IANA 窗口的 `list_between`、`check_conflicts`、`find_free` 都可读取；纯函数也使用同一规则。窗口本身若有跨季节的固定偏移声明，它也必须与所查数据一起被某个规则解释（例如整年固定 `-05:00` 的窗口与七月实际 `-04:00` 固定偏移记录不能同时成立）。
- 内部比较、相减、缓冲扩张统一在 UTC 时刻上完成；夏令时回拨、跳变按真实经过时间计算，不按墙钟差误算。普通区间输出调用方时区；若输出区间跨该时区的偏移变化（回拨时墙钟甚至可能倒退），则该区间起止改用 UTC，保证 `start < end`、`end - start` 与 `duration_seconds`/`overlap_seconds`/`gap_seconds` 一致。
- 参与计算的时间必须 `microsecond == 0`；带微秒输入在 `create/update` 写入前或纯函数入口明确抛 `ScheduleValidationError`，不静默截断，因此不存在“0.5 秒重叠被截断成 0”的漏判。元数据时间不在此限制内。
- 缓冲必须是非负整数分钟，且不超过 `MAX_BUFFER_MINUTES`（由 1900–2200 年允许时间范围与 `datetime` 可表示范围推导，约 9.98 亿分钟）。`detect_conflicts`、`find_free_slots`、`suggest_candidate_slots`、`check_conflicts` 共用 `_buffer_padding`，超大值统一抛 `ScheduleValidationError`，不泄漏 `OverflowError`。

## 3. 核心模型与接口

### 3.1 模型（`career/schedule/models.py`）

- 错误层次：`ScheduleError(ValueError)` → `ScheduleValidationError`、`ScheduleConflictError`。`ScheduleConflictError` 用于写入时的重复身份冲突，以及 `detect_conflicts` 收到重复 `item_id`；时间重叠/缓冲不足不是异常，而是 `ConflictResult` 事实。
- 枚举：`ScheduleKind`（`course/exam/interview/personal/other`）、`ScheduleFlexibility`（`fixed/negotiable/preferred`）、`ConflictKind`（`overlap/buffer_violation`）。
- `TimeRange`：`start`、`end`，禁止额外字段，带时区、年份 1900–2200、按真实时刻有序；整秒精度由统一计算/写入校验执行，模型不含微秒截断或自动时区转换。
- `ScheduleItem`：契约全部字段；标题 1–200，地点 ≤200，备注 ≤1000，默认 `OTHER` / `NEGOTIABLE`。
- `ConflictResult`：额外校验两类冲突的字段组合与数量关系，拒绝伪造重叠区间或自相矛盾的结果。
- `FreeSlot`：`start`、`end`、`duration_seconds ≥ 1`。
- `ConflictCheckResult`：校验 `has_conflict == bool(conflicts)`，并校验每条冲突回显的 `required_buffer_seconds == buffer_minutes × 60`。

### 3.2 纯函数（`career/schedule/conflict.py`）

- `detect_conflicts(items, *, buffer_minutes=0) -> list[ConflictResult]`
- `find_free_slots(busy, window, *, min_minutes=30, buffer_minutes=0) -> list[FreeSlot]`
- `suggest_candidate_slots(items, window, *, duration_minutes, buffer_minutes=0, limit=5) -> list[FreeSlot]`

三个函数均不读当前时间、不调模型、不访问数据库或仓储、不修改入参。非法整数参数（负数、`bool`、浮点等）或超出范围的缓冲抛 `ScheduleValidationError`；`duration_minutes` 必须 ≥1，`limit`、`min_minutes` 必须为非负整数，缓冲必须为 0..`MAX_BUFFER_MINUTES`。`detect_conflicts` 收到重复 `item_id` 在计算任何一对之前抛 `ScheduleConflictError`；空列表、单日程仍返回 `[]`。

### 3.3 仓储与服务（`repository.py`、`service.py`）

- `ScheduleRepository`：`create`、`update`、`delete`、`get`、`list_all`。
- `MemoryScheduleRepository`：字典保存、深拷贝隔离、插入顺序稳定；不持久化也不做时间算法；Service 是写入合法性的统一入口。
- `ScheduleService(repository, *, clock=None)`：`create`、`update`、`delete`、`get`、`list_between`、`check_conflicts`、`find_free`。
- 写入合法性：`create/update` 调用 `_normalize_schedule_items(..., infer_iana_rules=True)` 校验整库结果状态；`list_between/check_conflicts/find_free` 与纯函数使用同一推断规则。对绕过 Service 直接放入内存仓储的遗留非法数据，查询侧仍做防御并在使用前拒绝。
- `clock` 只提供 `checked_at`，不参与时间计算；调用方日程的 `created_at`/`updated_at` 原样保存，服务不改写用户元数据。

## 4. 测试结果

环境：锁定依赖、`.venv` 中 Python 3.12.13；全部为离线、虚构合成数据，不需要 API Key、模型、邮箱、数据库或 Streamlit。以下均为实际执行结果。

### 4.1 初始实现基线（历史记录）

开工时最新 `main @ 0c885695`：`Ran 407 tests` → `OK (skipped=6)`。初始实现提交 `569e159` 的 B3 模块测试为 111 项通过、全量 518 项通过（跳过 6）。这些是整改前记录，不是当前数量。

### 4.2 B3 整改后模块测试

命令：`.venv\Scripts\python.exe -m unittest tests.test_schedule tests.test_schedule_service -v`

结果：`Ran 134 tests in 0.181s` → `OK`（134 通过，0 失败/错误，0 跳过；其中整改新增 23 项，原有测试没有删除或跳过）。

- 模型与纯函数：原有全部边界继续覆盖；新增重复 ID 拒绝、极端缓冲统一校验、最大合法缓冲可计算、全固定季节偏移的纯函数推断与固定偏移窗口。
- 写入校验：新增整秒/µs 端点拒绝且不落库、更新拒绝后旧记录逐字段不变、构造出的逆序/相等/naive/年份越界/混合时区 `TimeRange` 拒绝、元数据微秒允许、写入保留原偏移和秒值、跨记录纽约+上海写入拒绝且库仍可查询、跨记录修改拒绝且旧状态不变、整库可一致改变表示、`check_conflicts` 极端缓冲。
- 服务冲突窗口：新增点名复现（前邻接/后邻接）、恰好 15 分钟无冲突、差 1 秒补齐、仅窗口外双方冲突过滤、窗口内项与前后邻居各报一次、窗口内长日程与窗外延伸部分的重叠/前缓冲/后缓冲。
- 遗留数据防御：查询仍拒绝直接塞入仓储的微秒/混合时区非法数据；这类测试只把“允许 Service 写入非法数据”的旧前置步骤改成直接模拟遗留存储，不减少查询校验断言，并另增写入拒绝测试。

### 4.3 合入最新 main 后全量回归

已用 `git fetch origin main` 获取最新 `origin/main @ 889f892`，在功能分支用 `git merge --no-edit origin/main` 合并（没有 rebase/强推，没有修改队友文件），`uv sync --locked` 同步新增锁定依赖后执行：

`.venv\Scripts\python.exe -m unittest discover -s tests -v`

结果：`Ran 603 tests in 18.167s` → `FAILED (errors=6, skipped=6)`。

- **通过：591 项**（603 − 6 errors − 6 skipped）。
- **失败：0 项 failure；6 项 error**，全部是队友 L3-A 的 `tests.test_agent_tools_ui.SyncToolContextTests`（Streamlit `AppTest` 后 `session_state` 缺少脚本应写入的键）。
- **跳过：6 项**，均为既有可选真实模型测试，不计为通过。
- **B3：134 / 134 通过**，日志中逐项确认全部通过。

既有 6 项 error 的归因：在独立干净 worktree 的 `origin/main @ 889f892`（未含任何 B3 整改）上单跑同一模块，同样 `Ran 6 tests / FAILED (errors=6)`，错误栈相同。它们不是 B3 引入，按所有权约束未修改队友测试或业务代码；已记录供负责人处理。

说明：本会话沙箱限制 Python 在系统临时目录创建子目录，因此运行既有测试时仅把进程的临时目录环境变量指向工作区内被本地忽略的工具目录；没有修改仓库代码、配置或测试来绕过问题。

## 5. 真实验收结果

B3 是确定性纯函数与内存存储，不接入外部服务、不调用模型，因此没有需要真实邮箱、真实模型或真实数据库的验收项。验收证据是上述 134 项合成数据离线测试与合入 main 后的全量回归。B1/B2/B4、真实页面、负责人 P5 联调不在本轮范围，均未声称完成。

## 6. 已知限制

- 存储仅进程内内存，进程退出即丢失；不跨进程同步，不提供事务或并发锁；校验与仓储赋值的原子性是单进程顺序语义。
- 可计算占用时间限定为带时区的 1900–2200 年整秒时间；微秒/纳秒精度触发 `ScheduleValidationError`，不估算或舍入。元数据时间不参与计算，可带微秒。
- 同一组输入必须能被同一时区规则（输入自身规则或标准 IANA 规则）解释；读写两侧规则一致，服务不自动把上海时间转成 UTC 再保存。窗口自身也要与数据一起可解释，跨季节却固定单一偏移的窗口不代表真实 IANA 规则。
- 写入校验会为跨记录时区一致性检查整库时间；当前面向单用户个人日程，未做大型库性能优化。IANA 推断只在已观察规则不足时触发，并对标准规则做只读缓存。
- 缓冲上限由允许时间范围推导，约 9.98 亿分钟；超过或非整数统一抛 `ScheduleValidationError`。
- `detect_conflicts` 为两两检查 `O(n²)`，面向单用户个人日程规模，未做大规模索引优化。
- `check_conflicts` 报告所有至少一方与窗口有非空交集的冲突（会带入与该方相关的外部邻居，即使冲突发生在窗口外延伸段）；两条均不与窗口相交的日程之间不报告，`list_between` 仍严格只返回原始相交日程。`find_free` 会预留邻近日程缓冲。
- 不提供候选评分、优先级、自动改期、改期沟通或业务状态机；`flexibility` 只保存。
- `ScheduleService` 不自动生成或重写 `created_at`/`updated_at`，由调用方提供；仅 `checked_at` 由可注入时钟产生。

## 7. 六项可维护性说明

1. **为什么采用当前架构**：按变化原因分层——`models.py` 只承载数据与结构约束；`conflict.py` 集中一份时间校验与可独立验证的时间算术；`repository.py` 只管存取；`service.py` 只做整库写入门槛、查询投影、时钟注入与编排。写入和计算复用同一 `_normalize_range` / `_normalize_schedule_items`，避免出现两个漂移的合法性标准。
2. **为什么需要/不需要设计模式**：沿用任务书指定的 Repository、Service 与 Pydantic 值对象；没有新增策略、工厂、规则引擎、工作流或数据库抽象。IANA 推断只是复用标准库规则的一次有界查找与只读缓存，不是新的业务框架。`MAX_BUFFER_MINUTES`、`_buffer_padding` 与 `_normalize_schedule_items` 都直接服务于同一条校验/算术职责。
3. **核心入口**：`detect_conflicts`（`career/schedule/conflict.py:223`）、`find_free_slots`（`conflict.py:315`）、`suggest_candidate_slots`（`conflict.py:392`）；统一校验 `_buffer_padding`（`conflict.py:192`）、`_normalize_schedule_items`（`conflict.py:202`）；仓储 `ScheduleRepository` / `MemoryScheduleRepository`（`repository.py:14/38`）；`ScheduleService.create/update/_validate_stored_state/list_between/check_conflicts/find_free`（`service.py:44/49/68/112/136/207`）。
4. **扩展方式**：换持久化只需新增 `ScheduleRepository` 实现并在构造服务时注入；新增日程类型通常只改 `ScheduleKind`，时间算法无需改；新增时间事实（如新的冲突成因）需先经负责人批准契约，再在 `ConflictKind`/`ConflictResult`、`detect_conflicts` 和测试同步；新增候选排序/取舍属于负责人 P5 决策层，不进入本模块。
5. **当前限制**：见第 6 节，核心是内存非持久、整秒占用时间、统一时区规则、缓冲有界、`O(n²)`、只报告事实。
6. **主动省略的复杂设计**：没有 SQLite、ORM、事务/锁、异步队列、依赖注入框架、通用规则引擎、业务缓存、模型调用、自动时间戳改写、优先级评分、工作流状态机、自动改期或外部副作用；IANA 规则缓存是只读标准数据。没有为单个缓冲上限引入配置系统，也没有为重复 ID 在纯函数里新增第二套错误类，复用 `ScheduleConflictError`。

## 8. PR #9 复审整改记录

审查基线：`569e15949e4dec726db4ad8705060cbcd93698fd`。负责人认可整体架构、Repository、纯函数与核心算术；本轮仅修复以下三项，没有大规模重构，不进入 B1/B2/B4，不新增依赖或公共接口。

### 8.1 统一写入与计算的数据校验

**原因**：`TimeRange` 模型允许微秒及可绕过的构造，`conflict.py` 的 `_normalize_range` 却拒绝非整秒；旧 `ScheduleService.create/update` 直接委托 Repository，完全不调用该校验。于是可以写入带微秒或逆序/混合时区的日程，直到查询才报错；更进一步，不同时区规则的单条日程可分别写入，却让整库之后无法计算。

**修改位置**：
- `career/schedule/conflict.py`：抽取 `_normalize_schedule_items` 作为写入与纯函数共用的区间校验入口；`_TimezoneContext.validate` 在已观察规则不足时按需匹配标准 IANA 规则并使用 `lru_cache(maxsize=1)` 只读缓存；`_normalize_range` 保持唯一的具体校验实现。
- `career/schedule/service.py`：`create` 校验既有日程 + 新日程；`update` 校验替换后的整库状态（排除旧版本）；新增 `_validate_stored_state`。校验发生在任何 Repository 写调用之前。

**修复前**：`create`/`update` 接受微秒、naive/逆序的绕过构造或端点规则不一致的时间；之后 `list_between/check_conflicts/find_free` 才抛 `ScheduleValidationError`，非法记录已留在库中。纽约与上海两条可分别成功写入，随后任何查询失败。

**修复后**：非法日程在写入前抛 `ScheduleValidationError`，失败新增不留下记录、失败修改不改变旧记录；跨记录不兼容同样在写入前拒绝，库内成功写入的状态在读取路径与纯函数中采用同一规则并保持可计算。元数据微秒保留，时间不截断、不转时区；整秒合法输入保留原偏移和秒值。遗留直接塞入仓储的非法数据仍由查询侧防御拒绝。

**测试调整说明**：此前 `test_stored_fractional_or_mixed_timezone_is_rejected_by_conflict_query`、`test_list_between_rejects_mixed_timezone_or_fractional_stored_time`、`test_find_free_rejects_mismatched_timezone_or_fractional_stored_range` 为验证读取防御，曾用 `service.create` 写入微秒记录并期待后续查询报错。批准的行为变化后，`service.create` 本身会拒绝微秒，因此仅把非法旧数据的前置注入改为直接写入内存仓模拟遗留数据，读取拒绝断言原样保留；另新增写入拒绝、无残留、不破坏旧值、元数据例外、跨记录拒绝等测试，覆盖未削弱。跨 DST 显式固定偏移的合法单条日程通过 IANA 规则仍可正常写入；固定偏移季节性混用也仍被接受与读取。

**新增测试**：`test_create_rejects_fractional_start_or_end_without_leaving_record`、`test_update_rejects_fractional_time_and_keeps_old_record_intact`、`test_create_rejects_constructed_invalid_ranges_without_writing`、`test_update_rejects_constructed_invalid_range_and_keeps_old_record`、`test_metadata_timestamps_are_not_forced_to_whole_seconds`、`test_valid_write_preserves_original_offset_and_seconds_without_conversion`、`test_create_rejects_cross_record_timezone_conflict_without_leaving_record`、`test_update_rejects_cross_record_timezone_conflict_and_keeps_old_state`、`test_update_may_change_timezone_when_resulting_repository_is_consistent`；纯函数补充全固定季节偏移在固定窗口下的读/计算一致性测试。

### 8.2 查询窗口边缘的缓冲冲突遗漏

**原因**：旧 `check_conflicts` 只把 `list_between(window)` 原始相交的日程交给 `detect_conflicts`。课程 `09:00—10:00` 实际与面试 `10:10—11:00` 缓冲不足，但只查面试窗口 `[10:10,11:00)` 时课程不与窗口相交被排除，导致漏报。

**修改位置**：`career/schedule/service.py` 的 `_normalized_snapshot`、`_is_overlapping`、`_chronological_key`、`check_conflicts`。`list_between` 保持原左闭右开交集语义，只改为复用同一快照/排序助手。

**修复前**：面试窗口 `buffer_minutes=15` 返回 `has_conflict=False`、`conflicts=[]`。

**修复后**：同一查询返回一条 `BUFFER_VIOLATION`：课程为 `first_item_id`、面试为 `second_item_id`，`overlap_seconds=0`、`gap_seconds=600`、`required_buffer_seconds=900`、`buffer_shortfall_seconds=300`；`list_between` 仍只返回面试。候选由每条窗口内日程的完整区间各自扩展缓冲后取并集，因此窗口内长日程与延伸出窗口部分的邻居冲突也不会漏。仅窗口外双方之间的冲突会被过滤；每无序对只检测一次；核心 `ConflictResult` 未改。

**新增测试**：`test_window_edge_predecessor_buffer_violation_is_reported`、`test_window_edge_successor_buffer_violation_is_reported`、`test_window_edge_buffer_exactly_satisfied_on_both_sides`、`test_window_edge_one_second_short_buffer_is_reported_both_directions`、`test_outside_only_conflicts_are_filtered_even_when_within_expanded_window`、`test_window_item_reports_both_adjacent_neighbors_once`、`test_long_in_window_item_reports_overlap_outside_window_extension`、`test_long_in_window_item_reports_buffer_conflict_with_predecessor`、`test_long_in_window_item_reports_buffer_conflict_with_successor`。

### 8.3 防御性处理：重复 ID 与极端缓冲

- **重复 `item_id`**：旧 `detect_conflicts` 对两条同 ID 日程按不同输入项比较，可能产出一条与自身冲突的结果。现在 `_detect_conflicts` 在归一化/配对前检查已见 ID，重复即抛 `ScheduleConflictError`（`ScheduleError`/`ValueError` 子类），不返回伪冲突；公共 `detect_conflicts` 与 Service 使用的内部入口共享该检查。回归：`test_duplicate_item_ids_are_rejected_instead_of_self_conflict`。
- **极端缓冲参数**：旧 `find_free_slots` 在 `try` 之外构造 `timedelta` 可泄漏 `OverflowError`，极大但可构造的缓冲还可能在日期加减时溢出；`detect_conflicts` 则可能接受任意大整数，行为不一致。现在 `conflict.py` 定义由允许日期范围与 `datetime` 范围推导的 `MAX_BUFFER_MINUTES`，统一 `_buffer_padding` 校验类型、非负与上界；超限或超出可表示范围一律抛 `ScheduleValidationError`，合法最大值仍可计算。`detect_conflicts`、`find_free_slots`、`suggest_candidate_slots`（经空闲计算）与 `ScheduleService.check_conflicts` 均使用它。回归：`test_extreme_buffer_parameters_are_validation_errors_not_overflow`、`test_largest_supported_buffer_remains_computable_without_overflow`、`test_extreme_buffer_is_parameter_validation_error_for_check_conflicts`。

### 8.4 整改后交付状态

- B3 模块：134 通过 / 0 失败 / 0 跳过。
- 合入最新 main @ 889f892 后全量：603 项中 591 通过、0 failure、6 error（均为干净 main 同样复现的既有 `test_agent_tools_ui` 问题，不归因于 B3）、6 跳过。
- 整改正常追加提交并推送到 fork 的原 PR #9，不重写已推送历史、不强推、不自行合并；最终提交哈希与 PR 复审状态见 PR 页面/验收报告。

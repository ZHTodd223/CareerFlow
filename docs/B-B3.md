# B3：基础日程管理与冲突检测交付说明

> 任务归属：组员 B。分支：`feat/b3-schedule`。基线：`main @ 0c885695`。
> 本文只说明已实现并自测的 B3；不包含 B1、B2、B4，也不代表负责人已完成联调或合并。

## 1. 交付范围

仅新增以下文件，没有修改公共层、冻结层、既有测试、依赖清单或配置：

- `career/schedule/models.py`：日程值模型、冲突/空闲结果模型、日程错误层次。
- `career/schedule/conflict.py`：时间重叠、缓冲冲突、空闲区间、候选时段的确定性纯函数。
- `career/schedule/repository.py`：`ScheduleRepository` 抽象与 `MemoryScheduleRepository`。
- `career/schedule/service.py`：`ScheduleService` 编排增删改查与两类查询。
- `career/schedule/__init__.py`：按任务书只导出 `ScheduleItem`、`TimeRange`、`ConflictResult`、`FreeSlot`、`ScheduleService`。
- `tests/test_schedule.py`：模型、纯函数、边界、精度、时区、夏令时与错误类测试。
- `tests/test_schedule_service.py`：内存仓储和日程服务测试。
- `docs/B-B3.md`：本交付说明。

实现只使用标准库 `zoneinfo`、`datetime`、`abc`、`dataclasses` 与项目既有 Pydantic 2；未新增依赖，未调用大模型。

## 2. 业务流程

### 2.1 日程增删改查

1. 调用方构造完整的 `ScheduleItem`，Pydantic 校验标题长度、枚举、带时区时间、`start < end` 等约束。
2. `ScheduleService.create/update/get/delete` 委托给注入的 `ScheduleRepository`。
3. 内存仓储对写入和读出的对象做深拷贝。修改外部对象或查询结果不会悄悄改变库内日程。
4. `list_between(window)` 返回与窗口有非空交集（半开区间）的日程，按真实开始时刻、结束时刻、`item_id` 排序。
5. `create` 对重复 `item_id` 抛出 `ScheduleConflictError`；`update` 不存在时抛内置 `KeyError`；`delete` 不存在返回 `False`；`get` 不存在返回 `None`。

### 2.2 冲突检测

`ScheduleService.check_conflicts(window, buffer_minutes=...)`：

1. 取出与窗口有非空交集的日程。
2. 调用纯函数 `detect_conflicts(items, buffer_minutes=...)` 做两两检查。
3. 用可注入时钟记录 `checked_at`（默认当前 UTC），组装 `ConflictCheckResult`。

对每一对日程（每个无序对只检查一次）：

- 先比较真实时刻：有正时长交集则为 `OVERLAP`。`overlap_seconds` 是精确整数秒，`gap_seconds=0`、`buffer_shortfall_seconds=0`，`required_buffer_seconds` 仍回显本次配置。
- 没有实际重叠时，取较早一段结束到较晚一段开始的真实间隔 `gap_seconds`。若 `gap_seconds < buffer_minutes × 60`，则为 `BUFFER_VIOLATION`；`overlap_*` 保持 `None/0`，`buffer_shortfall_seconds = required_buffer_seconds - gap_seconds > 0`。
- 既重叠又缓冲不足仍只产生一条 `OVERLAP`，不会重复计两条。
- 结果按 `(first_item_id, second_item_id)` 稳定排序；同一对中的 `first`/`second` 取输入列表先后顺序。

核心边界：

- 左闭右开：`[09:00,10:00)` 与 `[10:00,11:00)` 实际重叠为 0；`buffer=0` 不冲突，`buffer>0` 因间隔 `0 < buffer` 为 `BUFFER_VIOLATION`。
- 课程 `[09:00,10:00)`、面试 `[10:10,11:00)`、`buffer=15`：`BUFFER_VIOLATION`，`overlap_seconds=0`，`gap_seconds=600`，`required_buffer_seconds=900`，`buffer_shortfall_seconds=300`。
- 不足一分钟的重叠（如 30 秒）仍为 `OVERLAP`，用秒计量，不按分钟截断。

### 2.3 空闲区间

`find_free_slots(busy, window, min_minutes=..., buffer_minutes=...)`：

1. 校验输入后把所有时间换算为 UTC 真实时刻。
2. 把每个忙区间向两侧各扩张 `buffer_minutes`，裁到窗口内；完全在窗口外的扩张后区间丢弃。
3. 对扩张后的区间按开始时刻排序并合并重叠/相接部分。
4. 取窗口内的补集；保留实际时长 `>= min_minutes × 60` 的区间，返回 `duration_seconds` 为实际整秒数。输出优先恢复窗口原时区；若该区间跨时区偏移变化，使原时区的原生比较/相减会与真实秒数不一致，则该区间的起止改用 UTC 表示。

`ScheduleService.find_free(...)` 把仓储内全部日程交给纯函数：窗口外的远处日程不影响窗口；紧邻窗口的日程虽然本体在窗口外，其缓冲仍可能伸入窗口，因此也必须预留。

### 2.4 候选时段

`suggest_candidate_slots(items, window, duration_minutes=..., buffer_minutes=..., limit=...)`：

- 复用 `find_free_slots` 计算空闲，过滤出实际时长足以容纳 `duration_minutes` 的空档。
- 按时间升序返回前 `limit` 个完整空档，`FreeSlot.duration_seconds` 是空档的实际可用秒数，不裁剪成需求时长。
- 所有日程只按占用时间参与计算，不按 `kind`/`flexibility` 改变结果，不评分、不推荐、不排序优先级。

### 2.5 时区与秒级精度规则

- 模型层使用 `AwareDatetime`；naive datetime 被拒绝。`TimeRange` 校验 1900–2200 年范围，并按真实时刻检查 `start < end`。
- 计算函数要求同一组输入能被同一个时区规则解释，判定与输入顺序无关：同一时刻偏移与 IANA 规则吻合的固定偏移可共存（例如纽约冬季的固定 `-05:00` 与纽约夏季的 IANA 时间），`UTC`/`Etc/UTC` 这类规则相同的别名也可共存；不同真实偏移且无法由同一规则解释时抛 `ScheduleValidationError`，不隐式改写输入。服务的冲突/空闲查询会把查询窗口自带的 IANA 规则作为共同上下文，因此窗口覆盖冬夏时，各日期用对应固定偏移表示的日程仍可正常查询。
- 内部比较、相减、缓冲扩张统一在 UTC 时刻上完成；夏令时回拨、跳变按真实经过时间计算，不按墙钟差误算。普通区间输出调用方时区；若输出区间跨该时区的偏移变化（回拨时墙钟甚至可能倒退），则该区间起止改用 UTC，保证 `start < end`、`end - start` 与 `duration_seconds`/`overlap_seconds`/`gap_seconds` 一致。
- 参与计算的时间必须 `microsecond == 0`；带微秒输入明确抛 `ScheduleValidationError`，不静默截断，因此不存在“0.5 秒重叠被截断成 0”的漏判。

## 3. 核心模型与接口

### 3.1 模型（`career/schedule/models.py`）

- 错误层次：`ScheduleError(ValueError)` → `ScheduleValidationError`、`ScheduleConflictError`。`ScheduleConflictError` 只表示写入时的重复身份冲突，不用于时间冲突；时间冲突是 `ConflictResult` 事实，不抛异常。
- 枚举：`ScheduleKind`（`course/exam/interview/personal/other`）、`ScheduleFlexibility`（`fixed/negotiable/preferred`）、`ConflictKind`（`overlap/buffer_violation`）。
- `TimeRange`：`start`、`end`，禁止额外字段，带时区、年份 1900–2200、按真实时刻有序；整秒精度由计算函数校验。
- `ScheduleItem`：契约全部字段；标题 1–200，地点 ≤200，备注 ≤1000，默认 `OTHER` / `NEGOTIABLE`。
- `ConflictResult`：额外校验两类冲突的字段组合与数量关系，拒绝伪造重叠区间或自相矛盾的结果。
- `FreeSlot`：`start`、`end`、`duration_seconds ≥ 1`。
- `ConflictCheckResult`：校验 `has_conflict == bool(conflicts)`，并校验每条冲突回显的 `required_buffer_seconds == buffer_minutes × 60`。

### 3.2 纯函数（`career/schedule/conflict.py`）

- `detect_conflicts(items, *, buffer_minutes=0) -> list[ConflictResult]`
- `find_free_slots(busy, window, *, min_minutes=30, buffer_minutes=0) -> list[FreeSlot]`
- `suggest_candidate_slots(items, window, *, duration_minutes, buffer_minutes=0, limit=5) -> list[FreeSlot]`

三个函数均不读当前时间、不调模型、不访问数据库或仓储、不修改入参。非法整数参数（负数、`bool`、浮点等）抛 `ScheduleValidationError`；`duration_minutes` 必须 ≥1，`limit`、`min_minutes`、`buffer_minutes` 必须为非负整数。

### 3.3 仓储与服务（`repository.py`、`service.py`）

- `ScheduleRepository`：`create`、`update`、`delete`、`get`、`list_all`。
- `MemoryScheduleRepository`：字典保存、深拷贝隔离、插入顺序稳定；不持久化。
- `ScheduleService(repository, *, clock=None)`：`create`、`update`、`delete`、`get`、`list_between`、`check_conflicts`、`find_free`。
- `clock` 只提供 `checked_at`，不参与时间计算；调用方日程的 `created_at`/`updated_at` 原样保存，服务不偷偷改写用户数据。

## 4. 测试结果

环境：项目锁定依赖、`.venv` 中 Python 3.12.13；全部为离线、虚构合成数据，不需要 API Key、模型、邮箱、数据库或 Streamlit。

### 4.1 实现前基线（最新 main）

命令：`.venv\Scripts\python.exe -m unittest discover -s tests -v`

结果：`Ran 407 tests in 15.584s` → `OK (skipped=6)`。6 项为既有可选真实模型测试，不计为通过；无 failure/error。

### 4.2 B3 模块测试

命令：`.venv\Scripts\python.exe -m unittest tests.test_schedule tests.test_schedule_service -v`

结果：`Ran 111 tests in 0.015s` → `OK`。覆盖：

- 模型：naive 拒绝、零/反向时长拒绝、年份边界、枚举与文本长度、额外字段、三类结果模型不变式、公开导出、错误层次。
- 冲突：空/单条、左闭右开、相邻缓冲、用户指定示例、缓冲刚好够与差 1 秒、包含、部分重叠、30 秒/1 秒/整段重叠、重叠优先且只报一次、反向输入与稳定排序、非法数值、时区不一致、微秒拒绝、夏令时回拨/跳变、跨季节固定偏移与 IANA 混合的顺序无关性、等价 IANA 别名。
- 空闲：完全空闲、阈值包含边界与差 1 秒、窗口外、边界相接、部分覆盖、完全覆盖、两侧缓冲、窗口外缓冲伸入、乱序/重叠/被包含区间合并、缓冲区间合并、跨午夜、1 秒空档、不修改入参、异常输入。
- 候选：整窗返回、按时间顺序、忽略 kind/flexibility 优先级、阈值、limit、缓冲、跨午夜、确定性、非法参数、时区/微秒拒绝。
- CRUD：抽象不可直接实例化、深拷贝隔离、重复 ID、缺失更新、幂等删除、整体更新、窗口半开相交与稳定排序、等价 UTC 表示、跨季节混合时区（含全部为固定偏移的日程）在服务内的验证/冲突/空闲查询一致性、跨夏令时的单条显式偏移日程不与自身冲突、注入时钟与非法时钟、冲突/空闲查询经过仓储与服务后语义一致。

### 4.3 实现后全量回归

命令：`.venv\Scripts\python.exe -m unittest discover -s tests -v`

结果：`Ran 518 tests in 15.153s` → `OK (skipped=6)`。比最新 main 的 407 多 111 项，全部为 B3 新增测试；其中 111 项 B3 测试全部通过。

说明：本会话沙箱限制 Python 在系统临时目录创建子目录，因此运行既有测试时仅把进程的临时目录环境变量指向工作区内被本地忽略的工具目录；没有修改仓库代码、配置或测试来绕过问题。

## 5. 真实验收结果

B3 是确定性纯函数与内存存储，不接入外部服务、不调用模型，因此没有需要真实邮箱、真实模型或真实数据库的验收项。验收证据是上述 111 项合成数据离线测试与全量回归。B1/B2/B4、真实页面、负责人 P5 联调不在本轮范围，均未声称完成。

## 6. 已知限制

- 存储仅进程内内存，进程退出即丢失；不跨进程同步，不提供事务或并发锁。
- 可计算时间限定为带时区的 1900–2200 年整秒时间；微秒/纳秒精度触发 `ScheduleValidationError`，不估算或舍入。
- 同一组输入必须能被同一时区规则解释（允许在对应时刻偏移吻合的固定偏移与 IANA 表示）；无法由同一规则解释的混合输入会被拒绝，服务不自动把上海时间转成 UTC 再保存。
- `detect_conflicts` 为两两检查 `O(n²)`，面向单用户个人日程规模，未做大规模索引优化。
- `check_conflicts` 只检查与本窗口有非空交集的日程；窗口外日程即使彼此冲突也不在本窗口报告。`find_free` 则会把邻近日程的缓冲计入窗口。
- 不提供候选评分、优先级、自动改期、改期沟通或业务状态机；`flexibility` 只保存。
- `ScheduleService` 不自动生成或重写 `created_at`/`updated_at`，由调用方提供；仅 `checked_at` 由可注入时钟产生。

## 7. 六项可维护性说明

1. **为什么采用当前架构**：按变化原因分层——`models.py` 只承载数据与结构约束，`conflict.py` 只做可独立验证的时间算术，`repository.py` 只管存取，`service.py` 只做查询投影、时钟注入与编排；负责人 P5 可以只复用纯函数或通过服务调用，不依赖 Streamlit/模型/数据库。
2. **为什么需要/不需要设计模式**：采用任务书指定的 Repository，使服务只依赖存储抽象，内存实现可替换为未来批准的 SQLite 等；模型继续用项目统一 Pydantic 值对象；Service 只是薄编排。没有引入策略、工厂、规则引擎、工作流或缓存，因为当前只有一种确定性时间规则和一种内存存储，直接显式代码更易审查。
3. **核心入口**：`detect_conflicts`（`career/schedule/conflict.py:123`）、`find_free_slots`（`conflict.py:202`）、`suggest_candidate_slots`（`conflict.py:278`）；`ScheduleRepository` / `MemoryScheduleRepository`（`repository.py:14/38`）；`ScheduleService.create/update/delete/get/list_between/check_conflicts/find_free`（`service.py:42/46/50/54/58/87/111`）。
4. **扩展方式**：换持久化只需新增 `ScheduleRepository` 实现并在构造服务时注入，不改纯函数；新增日程类型通常只改 `ScheduleKind`，时间算法无需改；新增时间事实（如新的冲突成因）需要先经负责人批准契约，再在 `ConflictKind`/`ConflictResult`、`detect_conflicts` 和测试中同步，不在页面里打补丁；新增候选排序/取舍属于负责人决策层，不应加进本模块。
5. **当前限制**：见第 6 节，核心是内存非持久、整秒输入、统一时区、`O(n²)`、只报告事实。
6. **主动省略的复杂设计**：没有 SQLite、ORM、事务/锁、异步队列、依赖注入框架、通用规则引擎、缓存、时区换算服务、模型调用、自动时间戳改写、优先级评分、工作流状态机、自动改期或外部副作用；这些不是 B3 的当前需求，做了会扩大接口与测试面，甚至越过负责人职责边界。

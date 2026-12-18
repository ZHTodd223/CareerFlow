# A1 实现说明：个性化求职材料生成

## 1. 交付范围

新增：
- `career/materials/__init__.py`：只导出契约中的公开名称。
- `career/materials/models.py`：材料类型、事实、草稿、确认快照、记录、错误层次与内部结构化输出模型。
- `career/materials/prompts.py`：提示词文件映射、装载与系统/数据消息分离。
- `career/materials/facts.py`：事实依据校验、正文与事实列表一致性检查、修改后重新核验。
- `career/materials/service.py`：`MaterialService` 生成、修改、确认。
- `prompts/materials/*.txt`：六类材料提示词。
- `tests/test_materials.py`、`tests/test_materials_live.py`：离线测试与默认跳过的真实模型测试。

未修改公共模型、公共文件、其他成员目录与既有测试；未新增依赖。

## 2. 业务流程

`generate`：输入校验 → 授权（`consented is True`，在模型工厂之前）→ 深拷贝简历与岗位 → 构造系统提示 + 数据消息 → 惰性获取模型并调用一次 → 校验结构化输出 → 校验事实 → 生成 `MaterialDraft` / `MaterialRecord`。

`update_draft`：校验记录与内容 → 校验简历 `confirmed_at` 与草稿一致 → 对比新旧内容，保留完整未变化断言，对新增/修改片段重新核验 → 重建 `facts` / `unsupported_claims` → 确认失效、版本号增加；不调用模型。

`confirm`：检查草稿存在、无未解决断言、`acknowledged is True` → 生成深拷贝 `ConfirmedMaterial`，继承 `resume_confirmed_at` 与 `job_identity`；重复确认同一未修改草稿保持幂等。

## 3. 事实校验与重新核验

- 路径约定：内部结构化输出 `GeneratedMaterialFact.resume_field` 用 `Literal`（`GeneratedResumeField`）限制为契约标准路径：`profile.name/school/major/grade/work_experience_years`、`profile.skills`、`profile.projects`、`preferences.target_roles/target_cities/availability`，以及空字符串（无法定位）。模型不再输出 `[0]`、`.name` 等下标/子字段。校验器保留对旧草稿中合法索引路径（如 `profile.projects[0]`）的归一化兼容，索引必须落在当前列表范围内，证据只能取自该索引对应列表项。
- 证据非空：必须是对应字段/对应列表项证据的逐字子串。技能必须命中当前技能列表项，且证据必须来自该技能自身；项目必须命中当前项目，证据必须来自该项目自身，并核对项目描述/技术栈/原文证据与附加经验/量化断言；有原文证据时来源标记为 `user_supplied=False`。
- 证据为空：路径必须在 `ConfirmedResume.user_fields`，且当前具体值必须出现在断言中；列表路径逐项核对当前列表值，已删除项不通过。
- 复合断言：整句可整体核对通过时保留整句；否则按从句拆分，每个从句都必须有依据，且每个列表项证据必须绑定到断言提到的具体项。仅命中一个技能名（或用 Python 的证据支撑 FastAPI 断言）不能放行整句。
- 普通文案（text 块）校验的简化规则：
  - 以冒号结尾的引出句放行（如“在技术技能方面，我掌握的内容包括：”）；
  - 以过渡/转折词开头且不含数字的句子放行（如“这段经历让我熟悉了……”“除了技能学习，我也参与过项目实践。”“为了把所学用于实践，我参与过一个具体项目。”）；
  - 其余文案只要不含明显个人事实断言（`PERSONAL_CLAIM_PATTERN`：我叫/年龄/曾在某公司任职/工作 N 年/掌握某技能/参与过某项目等，即 `我叫|名字|年龄|岁|曾在|曾任职|曾任|曾担任|曾负责|曾参与|曾获得|获得过|曾获|荣获|工作 N 年|任职 N 年|实习 N|工作经历|实习经历|项目经历|项目经验|开发经验|商业经验|工作经验|毕业于|就读于|主修|掌握|熟悉|精通|擅长|熟练|参与过`）就放行；
  - 含明显个人事实断言的仍进入 `unsupported_claims`，因此“您好，我曾在某公司任职三年”“我叫王小明，今年24岁”仍被拦截。
  - 该豁免只用于 text 块；fact 块仍按证据与路径校验。纯过渡语和岗位要求转述（如“该岗位重视 Python 基础……”“我关注到贵公司正在招聘……”）不再误报。
- 项目断言不再要求模型逐字复述简历短语，允许“参与过”“负责过”等正常中文表述；仍核对项目名称、技术栈、量化成果、工作年限、奖项等关键内容。
- 工作年限/量化成果/奖项模式检查：“三年 Java 商业开发经验”即使声称在技能字段中也会进入 `unsupported_claims`。
- 正文与 facts 一致性：内部输出 `MaterialGenerationOutput` 只包含按阅读顺序排列的 `blocks`，每个块为普通文案（`text`）或一条事实候选（`fact`）之一。服务按模型给出的块顺序直接拼接正文，不再把所有事实集中放到某个固定位置；标了占位符但非“【请补充：…】”的真实断言不获得豁免。占位符在正文可见并标记 `is_placeholder=True`。自我介绍的口头版与文字版分别由各自的标题、事实块和文案块组成，两个版本都有完整内容。
- 提示词同步：六类材料提示词都写明 `resume_field` 的标准路径清单（不写 `[0]`/`.name` 等下标或子字段），并说明 text 块只写不含具体个人事实的文案/过渡语，个人事实一律放 fact 块。
- 确认防绕过：`MaterialRecord` 增加内部字段 `unsupported_statements`（服务维护的无依据断言语句列表，不写入快照）。`confirm` 会重新核对：仍存在 `draft.unsupported_claims`、`unsupported_statements` 中记录的无依据断言仍出现在正文、或正文含未声明来源的事实断言时，抛 `MaterialUnresolvedClaims`；仅清空 `unsupported_claims` 不能绕过。
- `update_draft`：旧断言的完整句子在新正文中仍存在时保留原判定；新增、扩写、修改产生的片段重新核验，`unsupported_claims` 由本次结果重建。

## 4. 测试与验收

- 模块测试：`uv run python -m unittest tests.test_materials tests.test_materials_live -v` → 69 项，68 通过，1 项真实模型测试默认跳过。
- 全量回归：`uv run python -m unittest discover -s tests` → 417 项，411 通过，6 项跳过（含新增真实模型测试 1 项），无失败、无错误。
- 真实模型验收：本地未找到 `.env` 的 `CHAT_*` 配置，`RUN_MATERIAL_LIVE_TESTS=1` 真实调用未执行；真实模型测试代码已提供，默认跳过。真实模型测试在存在 `unsupported_claims` 时显式失败并列出断言，而不是跳过确认后报告成功。

### 真实模型失败样本回归（LiveFailureSampleTests）

直接使用 PR #5 中 deepseek-flash 真实模型验收失败报告里的样本：
- 14 条被误判的过渡语/连接语/岗位要求转述（如“这段经历让我熟悉了……”“我关注到贵公司正在招聘……”“项目经历方面，我曾参与一个贴近实际业务场景的实践：”）不再进入 `unsupported_claims`；
- “参与过”项目表述配合标准路径 `profile.projects` 正常通过；
- “您好，我曾在某公司任职三年”“我叫王小明，今年24岁”仍被拦截；
- 结构化输出模型中 `resume_field` 仅允许标准路径，`profile.projects[0]`、`profile.skills[0].name` 等会在 Pydantic 校验阶段被拒绝。

### 审核回归测试（ReviewRegressionTests）

覆盖负责人 5 项审核问题：
1. 清空 `unsupported_claims` 后确认仍被拦截（`MaterialUnresolvedClaims`）。
2. 技能/项目断言与证据必须绑定同一列表项：“我掌握 FastAPI”引用“技能：Python”判无依据；项目借用其他项目证据同样判无依据；修改后错误引用未知技能判无依据。
3. 含硬性个人事实信号的问候语/自我介绍不因非事实关键词豁免：“您好，我曾在某公司任职三年”“我叫王小明，今年24岁”进入 `unsupported_claims`。
4. 正文拼装顺序：求职信事实位于落款之前；自我介绍口头版与文字版各自包含完整的事实内容与文案，正文与 facts 一致；单个版本中的无依据断言仍进入 `unsupported_claims`。
5. 真实模型闭环 helper 在存在 `unsupported_claims` 时显式抛 `AssertionError`（“闭环未完成”），合法输出时确认成功。

## 5. 已知限制

- 程序校验只能依据字符/规则，不能识别所有语义偷换（如“了解”改成“精通”、伪造恰好存在的证据、遗漏事实）；仍需用户逐条核对确认。
- 非事实分类采用简单关键词与句式规则，可能误拦正常文案或漏过未含关键词的陈述；本轮已按真实模型验收结果放宽普通连接语、岗位兴趣表达并保留明显虚假个人经历拦截。
- 复合断言拆分基于标点和连接词，复杂改写可能无法完整识别。
- 确认防绕过依赖服务维护的 `unsupported_statements`；直接构造并篡改记录后调用 `confirm` 的场景由 `confirm` 重新核对当前正文和未带来源的事实断言覆盖，未引入指纹或防篡改框架。
- 调用方仍可以修改 `MaterialRecord` / `MaterialDraft` 等内存模型（例如清空 `unsupported_claims` 或改写 `facts`）。A1 的确认前复查只是防御性检查，不是可信边界；材料的可信状态、持久化与访问控制由 A2/A3 阶段通过服务端可信记录解决。

## 6. 扩展第七种材料

1. 负责人更新契约并在 `MaterialType` 增加枚举值；
2. 在 `prompts/materials/` 新增对应提示词文件；
3. 在 `career/materials/prompts.py` 的 `PROMPT_FILES` 增加映射；
4. 如存在新材料类型专属的非事实句规则，在 `facts.py` 对应判断中补齐；
5. 补充参数化测试与（可选）真实模型测试；服务主流程无需新增分支。

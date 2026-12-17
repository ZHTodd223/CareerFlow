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

`confirm`：检查草稿存在、无 `unsupported_claims`、`acknowledged is True` → 生成深拷贝 `ConfirmedMaterial`，继承 `resume_confirmed_at` 与 `job_identity`；重复确认同一未修改草稿保持幂等。

## 3. 事实校验与重新核验

- 合法路径：`profile.name/school/major/grade/work_experience_years`、`profile.skills`、`profile.projects`、`preferences.target_roles/target_cities/availability`。
- 证据非空：必须是对应字段/对应列表项证据的逐字子串；技能必须命中当前技能列表项，项目必须是当前项目列表中的项目并核对描述、技术栈、原文证据与附加经验/量化断言；有原文证据时来源标记为 `user_supplied=False`。
- 证据为空：路径必须在 `ConfirmedResume.user_fields`，且当前具体值必须出现在断言中；列表路径逐项核对当前列表值，已删除项不通过。
- 复合断言按从句拆分，每个从句都必须有依据；仅命中一个技能名不能放行整句。启用常识性工作年限/量化成果/奖项模式检查，例如“三年 Java 商业开发经验”即使声称在技能字段中也会进入 `unsupported_claims`。
- 正文与 facts 一致性：模型输出拆分为 `parts`（普通文案）与 `facts`（事实候选），正文由服务组装。普通文案中出现未申报的事实信号会进入 `unsupported_claims`；标注占位符但不是“【请补充：…】”的真实断言不获得豁免。占位符在正文中可见并标记 `is_placeholder=True`，不视为已确认个人事实。
- 非事实内容：问候语、标题、连接语、求职意愿、面试问题、明确建议按材料类型/句式识别，不一律拦截。
- `update_draft`：旧断言的完整句子在新正文中仍存在时保留原判定；新增、扩写、修改产生的片段重新核验，`unsupported_claims` 由本次结果重建。

## 4. 测试与验收

- 模块测试：`uv run python -m unittest tests.test_materials tests.test_materials_live -v` → 51 项，50 通过，1 项真实模型测试默认跳过。
- 全量回归：`uv run python -m unittest discover -s tests` → 399 项，393 通过，6 项跳过（含新增真实模型测试 1 项），无失败、无错误。
- 真实模型验收：本地未找到 `.env` 的 `CHAT_*` 配置，`RUN_MATERIAL_LIVE_TESTS=1` 真实调用未执行；真实模型测试代码已提供，默认跳过。

## 5. 已知限制

- 程序校验只能依据字符/规则，不能识别所有语义偷换（如“了解”改成“精通”、伪造恰好存在的证据、遗漏事实）；仍需用户逐条核对确认。
- 事实/非事实分类采用简单关键词与句式规则，可能误拦正常文案或漏过未含关键词的陈述。
- 复合断言拆分基于标点和连接词，复杂改写可能无法完整识别。
- 简历版本绑定严格按契约使用 `confirmed_at`，未引入指纹或防篡改框架。

## 6. 扩展第七种材料

1. 负责人更新契约并在 `MaterialType` 增加枚举值；
2. 在 `prompts/materials/` 新增对应提示词文件；
3. 在 `career/materials/prompts.py` 的 `PROMPT_FILES` 增加映射；
4. 如存在新材料类型专属的非事实句规则，在 `facts.py` 对应判断中补齐；
5. 补充参数化测试与（可选）真实模型测试；服务主流程无需新增分支。

# 验收报告与证据索引

本文件收敛历史阶段验收结论与最终验收结果。执行时间：2026-12-24；环境：Windows + Python 3.12 + Node.js 22；所有验证均在离线/本地模拟条件下完成，**未调用付费模型、未访问真实外部服务、未操作正式业务数据**。

## 1. 最终验收结果

| 验收项 | 命令/范围 | 结果 |
|---|---|---|
| 离线后端全量测试 | `CAREERFLOW_STORAGE_BACKEND=memory python -m unittest discover -s tests -q` | **通过**：Ran 1132 tests，OK（skipped=42） |
| MySQL 集成测试 | 7 个套件分别在独立 `*_test` 空库运行，初始化/升级脚本幂等 | **通过**：24 tests 全部 OK |
| 前端类型检查与构建 | `npm run typecheck && npm run build && npm run build:mock` | **通过**；仅 Vite 提示构建 chunk >500 kB（非错误） |
| Web 主线浏览器验收（memory） | `node scripts/acceptance/a2_web_mainline_acceptance.mjs --backend memory` | **通过**：173/173 断言 PASS |
| Web 主线浏览器验收（MySQL） | 同上，`--backend mysql --reset-mysql`，隔离库 `careerflow_a2_web_test` | **通过**：173/173 断言 PASS |
| 七个核心页面冒烟（真实模式 + 受控 Fake 模型） | 工作台/助手/简历/岗位/投递/日程/复盘 | **通过**：7/7 页面关键内容加载成功 |

说明：

- 离线全量中的 42 项跳过均为需外部条件用例（真实模型、真实 IMAP、`RUN_MYSQL_TESTS` 外部开关等），未删减或弱化任何既有测试。
- MySQL 集成套件：`test_db_mysql`(9)、`test_application_management_mysql`(1)、`test_job_exploration_mysql`(3)、`test_course_import_mysql`(6)、`test_p6c7_review_mysql`(1)、`test_p6c8_dashboard_mysql`(1)、`test_settings_mysql`(3)。
- 浏览器验收报告写入已忽略的 `.runtime/a2-web-acceptance-*/screenshots/acceptance-report.json`；`consoleErrors` 仅来自脚本主动模拟真实接口失败的负向分支，不影响断言结果。

## 2. 关键链路验证清单

| 验证点 | 覆盖方式与结论 |
|---|---|
| 待审批任务重启恢复 | `tests.test_application_approval` / `tests.test_approval_workflow` 覆盖检查点续跑、旧检查点不二次提交、首次决定优先；MySQL `test_trusted_creation_materials_approval_receipt_and_restart_consistency` 覆盖重启后状态/回执一致 |
| 数据隔离 | 仓储按 user_id 过滤；助手按「会话 × 5 scope」隔离且授权默认不跨重启恢复；运行目录/数据库名隔离，演示库校验标记与归属；`test_assistant_*`、`test_db_mysql`、`test_job_exploration_mysql`、`test_course_import_mysql` 均通过 |
| 审批幂等 | 首次决定与唯一 `channel=simulated` 回执；拒绝不产生状态转换与回执；重复批准/刷新/并发恢复不重复；浏览器验收与 MySQL 套件均验证“一条状态事件 + 一份回执” |
| 授权边界 | 简历提取/材料生成/岗位抽取/邮件事件/复盘均在服务层严格检查 `is True` 且先于模型客户端创建；Agent 无审批决定/授权变更/可信上下文写入权限；`CAREERFLOW_HOST_TOKEN` 未配置即 403；对应单测与 API 测试通过 |
| 敏感信息 | 设置中心密钥不回显且保存原子；构建产物不含宿主令牌；Dashboard 已移除 `audit_detail` 且 `source` 改为面向用户的来源文案；扫描未发现提交的 `sk-`/`ghp_`/私钥或非示例文件中的宿主令牌 |
| 废弃引用 | `career/api/services.py`、`PlaceholderView.vue`、旧占位定义、历史阶段报告与预研脚本已删除；全仓检查无 `api.services`、`PlaceholderView`、`MODULE_CONTRACTS`、`DEVELOPMENT_GUIDE`、旧阶段文档文件名等失效引用（`AGENTS.md`、`docs/CODEBASE_MAP.md`、`docs/modules/`、`study_tool_loop.py` 等原有未跟踪学习文件保持未改动） |
| 材料事实标点重复 | `validate_generated_facts` / `revalidate_after_edit` 使用去除空白与中英文标点后的归一化键去重；新增单测 `test_duplicate_facts_differing_only_by_punctuation_are_merged` 通过 |
| 验收截图弹窗动画残影 | 复核历史证据中全部弹窗/抽屉截图（p6c3 上传与授权弹窗、p6c5 向导与移动端弹窗、p6c9 未保存守卫弹窗），均为动画结束后的稳定帧，无残影或半透明副本；本轮新截图落在 `.runtime/`（不提交），未修改历史证据图片 |
| 列表截断提示 | 日程工作区新增 `notices` 提示近期待面试/规划列表与 500 条读取上限截断；复盘概览新增 `applications_truncated` / `feedbacks_truncated`，前端不再在截断时显示“全部”；Dashboard 待办同时汇总不可用与不完整说明；相关单测与浏览器渲染正常 |
| MySQL 模式与降级边界 | 缺表/缺库/连接失败返回明确错误（API 503），不降级内存、不自动 DDL；`test_settings_mysql`、`test_db_mysql`、`test_course_import_mysql` 验证幂等脚本与失败不产生副作用 |

## 3. 历史阶段收敛摘要

- **数据源预研 P2-02-A**：Job Radar 快照适合作为主源（结构化字段、字段覆盖与时间边界明确）；OfferDao 官方 REST API 适合补充实习岗位但在配额、角色筛选和类型混合上有限制，需保守展示与来源标注；JobHunter 公开接口未归一化、字段与分类不足，不接入正式 Provider。脱敏证据见 `docs/evidence/P2-02-A/`。
- **A 系列**：简历确认快照与版本切换、投递/材料/收藏、工作区聚合与可信上下文、材料人工确认与选择审批就绪。
- **B 系列**：日程冲突/空闲算法与时区语义、课程表导入草稿/确认/替换、日程页与邮件只读同步/事件派生状态。
- **I / L 系列**：memory/MySQL 双仓储与隔离升级脚本、保留的 Streamlit 页面会话共享、审批与规划 LangGraph 工作流及检查点恢复、模拟沟通与回复版本绑定。
- **P2 / P3 / P5 / P6 系列**：岗位探索双源与手动 JD、ReactAgent 与实时授权/工具边界、Structured Output 材料生成与事实依据、SSE 助手/导出、复盘与提醒、求职工作台、系统设置、最终迁移与验收。旧逐阶段报告已按收敛要求删除，有效结论保留在本文件与 `docs/ARCHITECTURE.md`。

## 4. 验收证据索引（`docs/evidence/`）

| 目录 | 内容 |
|---|---|
| `P2-02-A/` | Job Radar / OfferDao / JobHunter 预研脱敏 JSON、来源与许可说明、`sources.md`；预研临时脚本已移除 |
| `p6c2b/` | 助手 Markdown 安全、真实 API 失败、Mock/移动端初始验收截图 |
| `p6c3/` | 简历上传/授权/确认快照真实模式验收截图 |
| `p6c5/` | 材料生成、人工确认、409 冲突、审批与模拟回执、技术详情/来源链接收起、助手交接等验收截图 |
| `p6c6/` | 智能日程主页面真实/Mock 与移动端验收截图 |
| `p6c9/` | 系统设置密钥保护、保存生效、连接失败、重启恢复、未保存守卫、Mock 模式验收截图 |

## 5. 已知限制与风险

- 简历只做 PDF 文本提取，无 OCR；扫描版 PDF/纯图片需要手动粘贴文本。
- 材料事实校验只证明语句出现在已确认简历原文中，不保证模型未曲解、漏抽或夸大；人工核对与确认不可省略。
- 单用户本机工具，无登录与多租户鉴权；仅绑定 `127.0.0.1` 使用，不可直接暴露公网。
- 真实模型、真实 IMAP、OfferDao/Job Radar 在线数据验收不在本轮范围内，另行安排；未配置时相关能力明确不可用。
- MySQL 建表/升级由运维按文档显式执行，应用不自动 DDL；缺少任一表会明确报错。
- 前端生产构建存在 >500 kB 单 chunk 警告，属于可优化项，不影响功能验收。
- 若本机全局设置 `PYTHONUTF8=1` 且 Git Bash 路径优先，Windows 权限探测相关单测（`test_settings_*`）可能因 `whoami/icacls` 输出编码/命令解析差异失败；属于测试运行环境影响，建议在默认系统编码与系统 PATH 下运行。
- 历史证据截图中的合成数据仅用于验收，不代表真实业务记录或当前最新 UI 文案。

## 6. 回退方式

- C1（架构整改）：`git revert <C1 合并提交>`，或回退 `refactor/c1-schedule-assembly` 分支上的提交；业务数据模型与 API 契约未变。
- C2（清理与文档）：`git revert <C2 合并提交>` / 回退 `refactor/c2-cleanup-docs`（依赖 C1 分支，需先保留 C1 或在同一提交链上回退）；文档收敛与清理项可按提交粒度单独 revert。
- 所有变更不修改现有数据库结构、不删除正式业务数据、不引入新依赖；回退不影响既有业务记录与运行目录数据。

# OfferPilot（职航）前端

P6-C1/P6-C2A/P6-C2B/P6-C3/P6-C4/P6-C5/P6-C6：前端工程初始化、公共导航布局、求职工作台首页、AI 助手页、「我的简历」页、「岗位探索」页、「投递管理」页与「智能日程」页。助手、简历、岗位、投递管理与智能日程默认接入真实 FastAPI；首页仍为 Mock 数据；Mock 演示模式通过显式配置保留。

## 技术栈

- Vue 3 + TypeScript + Vite
- Tailwind CSS v4 + shadcn-vue 风格组件（基于 reka-ui）
- Vue Router、Lucide Vue Next
- marked + DOMPurify（AI 助手 Markdown 渲染与 HTML 清理）

## 本地运行

```bash
cd frontend
npm install
npm run dev
npm run dev:mock
npm run typecheck
npm run build
npm run build:mock
```

开发地址：`http://127.0.0.1:5173`（端口被占用时 Vite 会自动切换并打印实际地址）。真实模式需要 FastAPI 运行在 `http://127.0.0.1:8000`；Vite 将 `/api` 代理到 `VITE_API_PROXY_TARGET`（默认该地址），也可用 `VITE_API_BASE_URL` 指定同源/受控 API 基地址。

## 目录说明

- `src/components/layout`：公共侧边栏、移动端抽屉、页面标题、快速导航搜索
- `src/components/dashboard`：工作台首页的欢迎区、指标、待办、日历、进展、AI 入口
- `src/components/assistant`：AI 助手历史栏、聊天消息、输入区、工具/授权/审批及结构化结果组件
- `src/components/ui`：shadcn-vue 风格基础组件
- `src/data`：导航配置、32 条本地每日寄语与助手范围定义
- `src/mocks`、`src/services`：Mock 数据、真实 HTTP/SSE 客户端（`assistantApi.ts`、`resumeApi.ts`）与展示格式化
- `src/composables`：`useAssistantSession` 按 `src/config/assistantMode.ts` 选择 `useRealAssistantSession`（会话 CRUD、SSE reducer、授权/审批）或 `useMockAssistantSession`（保留原演示状态机）
- `src/components/resume`：简历摘要/空状态、四步状态、结构化编辑、原文证据面板、上传/授权/确认/版本记录弹窗
- `src/components/applications`：投递管理三阶段向导、SVG 求职进程曲线与右侧详情抽屉；`src/components/ui/select` 是基于 reka-ui 的 shadcn-vue 风格 Select（白色菜单、淡紫选中、勾选标记与状态圆点），页面不依赖原生 select 下拉。
- `src/composables`：`useResumeWorkspace` 按 `src/config/resumeMode.ts` 选择 `useRealResumeWorkspace`（真实 `/api/resumes/*`）或 `useMockResumeWorkspace`（合成数据、内存状态）
- `src/components/schedule`：周/月日历、日程表单与详情、课程表导入草稿核验、邮件证据/授权、规划工作流与准备任务建议
- `src/composables`：`useScheduleWorkspace` 按 `src/config/scheduleMode.ts` 选择真实 `/api/schedule/*` 或显式 Mock；真实模式失败只显示错误、不回退演示数据
- `src/views`：首页、AI 助手页、我的简历页、智能日程页及轻量占位页

## 边界说明

- 首页所有数值、待办与日程均为 Mock 示例；“累计投递”与“草稿”的统计口径未在 UI 侧作业务定义，接入后端时需单独确认。
- 首页 AI 输入仅支持填写、快捷指令预填和会话内临时状态带入 AI 助手页，不写入 URL。
- 真实模式：历史对话来自后端，回复/工具状态/授权/审批/结构化结果来自真实接口；接口失败显示真实错误，不会自动回退 Mock。历史与实时授权由后端 SQLite 持久化，授权重启后不自动恢复。
- Mock 模式：`npm run dev:mock` 或 `npm run build:mock` 读取 `.env.mock` 的 `VITE_ASSISTANT_MODE=mock`、`VITE_RESUME_MODE=mock`，页面明显显示“演示模式”，数据只存在当前页面内存；与真实模式的会话、授权和业务状态不混用。
- 数据授权按对话隔离，5 个 scope 独立管理：简历、投递记录、招聘邮件事件、日程、材料生成。简历/材料授权绑定当前简历确认版本；撤销只停止后续依赖步骤，不删除已展示的历史结果。审批卡片只记录本地模拟结果，不向企业发送真实简历或邮件。
- 其他业务页面仅保留路由和“模块准备中”占位。
- **投递管理（P6-C5）**：`/applications` 默认真实模式，统计、列表筛选/排序、求职进程、详情时间线、材料版本、反馈、招聘事件、审批与回执都来自 `/api/applications/workspace`、`/api/applications/{id}/detail`、`/api/applications/from-trusted-job`、`/api/applications/{id}/assistant-handoff` 与既有审批/状态接口；`VITE_APPLICATIONS_MODE=real|mock` 独立控制模式（未设继承助手模式）。`npm run dev:mock` 同时启用 `VITE_APPLICATIONS_MODE=mock`，使用标注清楚的合成数据与本地状态机演示，不请求 `/api` 或模型；真实接口失败只显示错误并可重试，不回退 Mock。
- 投递管理页面边界：待投递 → 已投递必须走人工审批与有效本地模拟回执；视觉上的「笔试」节点暂未独立统计，显示“—”而不是 0；拒绝/撤回保留在结束记录；下一步行动只来自明确关联的日程与有效审批，按名称精确匹配但未确认的招聘事件只作为待核对候选；详情中的审批 UUID、岗位 identity、原始回执等技术信息收纳在可展开的审计详情中；AI 助手入口复用精确可信岗位目标绑定并只预填意图，不能静默替换快照、不自动授权投递读取、不自动发送或建审批。
- **我的简历**：`/resume` 支持 PDF 上传解析、先授权后 AI 提取、编辑/取消/保存、字段与真实原文证据联动、人工确认和只读版本记录。编辑或新上传只改草稿，确认成功后才切换生效版本；用户补充字段清除旧证据并显示“用户补充”。真实模式的接口错误只展示真实原因，不自动降级 Mock。
- 简历 Mock 模式：`npm run dev:mock` 读取 `.env.mock` 的 `VITE_RESUME_MODE=mock`，显著显示“演示模式”，使用合成原文/画像与内存版本，不调用 `/api` 或外部模型，也不与真实模式共享数据。
- **智能日程**：`/schedule` 读取真实 `/api/schedule/workspace`，周视图按真实分钟定位、重叠并排、后端冲突与空闲计算；课程导入草稿不是正式日程，确认后写入，截图识别受当前模型视觉能力与独立授权约束。移除课程表发送页面持有的 `expected_revision`，模拟招聘方回复发送页面看到的 `plan_version`/`communication_id`；后端判定过期时显示冲突错误且不推进。招聘事件中心按后端 `event_states`（待核对、待规划、等待人工确认、已完成、已过期等）展示，规划/邮件读取异常显示错误或“状态不可用”，不伪装成零条。日程/规划交接只调用 `/api/schedule/assistant-handoff` 生成提示词并填入助手输入框，不自动发送。Mock 模式由 `VITE_SCHEDULE_MODE=mock`（未设时继承助手模式）启用，使用页面内存中的合成数据与契约对齐的本地模拟；真实接口失败不回退 Mock。
- 简历原文/证据 API：`/api/resumes/workspace`、`/draft`、`/upload`、`/draft/extract`、`/draft/confirm`、`/draft/source`、`/draft/pages/{page}`、`/active`、`/versions`、`/versions/{id}`。浏览器只携带业务数据与显式布尔授权，不携带任何宿主令牌。

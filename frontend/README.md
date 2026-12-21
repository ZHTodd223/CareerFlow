# OfferPilot（职航）前端

P6-C1/P6-C2A 阶段：前端工程初始化、公共导航布局、求职工作台首页与 AI 助手演示页。当前只使用本地 Mock 数据，不连接后端、模型、招聘平台或邮箱。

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
npm run typecheck
npm run build
```

开发地址：`http://127.0.0.1:5173`（端口被占用时 Vite 会自动切换并打印实际地址）。

## 目录说明

- `src/components/layout`：公共侧边栏、移动端抽屉、页面标题、快速导航搜索
- `src/components/dashboard`：工作台首页的欢迎区、指标、待办、日历、进展、AI 入口
- `src/components/assistant`：AI 助手历史栏、聊天消息、输入区、工具/授权/审批及结构化结果组件
- `src/components/ui`：shadcn-vue 风格基础组件
- `src/data`：导航配置、32 条本地每日寄语与助手范围定义
- `src/mocks`、`src/services`：Mock 数据、会话场景规则与数据访问边界
- `src/composables`：会话状态、Mock 生成/取消/重试及授权流程编排
- `src/views`：首页、AI 助手页及轻量占位页

## 边界说明

- 首页所有数值、待办与日程均为 Mock 示例；“累计投递”与“草稿”的统计口径未在 UI 侧作业务定义，接入后端时需单独确认。
- 首页 AI 输入仅支持填写、快捷指令预填和会话内临时状态带入 AI 助手页，不写入 URL。
- AI 助手为本地 Mock 演示：不调用真实模型、招聘平台或邮箱；聊天正文、角色设定与业务状态只保存在当前页面内存中，localStorage 仅保存历史栏折叠偏好。
- 数据授权按对话隔离，新建对话不继承旧授权；拒绝授权后不会读取对应 Mock 数据。审批卡片只记录演示审批结果，不发送真实简历或邮件。
- 其他业务页面仅保留路由和“模块准备中”占位。

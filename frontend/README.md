# OfferPilot（职航）前端

P6-C1 阶段：前端工程初始化、公共导航布局和求职工作台首页。当前只使用本地 Mock 数据，不连接后端、模型、招聘平台或邮箱。

## 技术栈

- Vue 3 + TypeScript + Vite
- Tailwind CSS v4 + shadcn-vue 风格组件（基于 reka-ui）
- Vue Router、Lucide Vue Next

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
- `src/components/ui`：shadcn-vue 风格基础组件
- `src/data`：导航配置与 32 条本地每日寄语
- `src/mocks`、`src/services`：Mock 数据与 UI 数据访问边界
- `src/views`：首页及轻量占位页

## 边界说明

- 首页所有数值、待办与日程均为 Mock 示例；“累计投递”与“草稿”的统计口径未在 UI 侧作业务定义，接入后端时需单独确认。
- 首页 AI 输入仅支持填写、快捷指令预填和会话内临时状态带入占位页，不写入 URL，不生成或伪造 AI 回复。
- 其他业务页面仅保留路由和“模块准备中”占位。

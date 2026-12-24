# 第三方组件与数据源声明

本项目仅供本机学习与求职流程演练。以下清单基于当前 `pyproject.toml`、`uv.lock`、`frontend/package.json` 与本机已安装依赖元数据整理，便于合规自查，不构成法律意见。实际发布/分发时应以锁定文件和上游许可证原文为准，并随分发保留相应版权与许可文本。

## 1. Python 直接依赖

| 组件 | 约束/已安装版本 | 许可证 | 用途 |
|---|---|---|---|
| langchain | `>=1.3.14,<2` / 1.3.14 | MIT | Agent 与工具抽象 |
| langchain-openai | `>=1.4.2,<2` / 1.4.2 | MIT | OpenAI 兼容聊天/嵌入适配 |
| langchain-chroma | `>=1.1.0,<2` / 1.1.0 | MIT | 本地 Chroma 向量库适配 |
| langchain-text-splitters | `>=1,<2` / 1.1.2 | MIT | 知识库文本切分 |
| langgraph | `>=1.2.10,<2` / 1.2.10 | MIT | 审批与规划工作流 |
| langgraph-checkpoint-sqlite | `==3.1.1` | MIT | LangGraph SQLite 检查点 |
| pydantic-settings | `>=2.15,<3` / 2.15.0 | MIT | 配置加载与校验 |
| pypdf | `>=6.15,<7` / 6.15.0 | BSD-3-Clause | PDF 原文提取（无 OCR） |
| streamlit | `>=1.61,<2` / 1.61.1 | Apache-2.0 | 保留的 Streamlit 学习入口与演示应用 |
| jobsearchradar | `==3.0.0` | MIT | Job Radar 本地快照查询 SDK |
| httpx | `>=0.28.1,<1` / 0.28.1 | BSD-3-Clause | OfferDao 官方 REST API 客户端 |
| apscheduler | `>=3.11,<4` / 3.11.3 | MIT | Job Radar 快照每日定时更新调度 |
| pymysql | `>=1.1,<2` / 1.2.4 | MIT | MySQL 仓储连接 |
| fastapi | `>=0.115,<0.164` / 0.163.2 | MIT | 本地后端 API |
| uvicorn | `>=0.32,<1` / 0.52.1 | BSD-3-Clause | ASGI 服务器 |
| python-multipart | `>=0.0.20,<1` / 0.0.32 | Apache-2.0 | 上传表单解析 |
| openpyxl | `>=3.1,<4` / 3.1.5 | MIT | 课程表 xlsx 读写 |

以上包会带入传递依赖（如 pydantic、chromadb、langchain-core 等），其许可证以 `uv.lock` 解析出的版本及上游发行包为准。

## 2. 前端直接依赖

| 组件 | 约束/已安装版本 | 许可证 | 用途 |
|---|---|---|---|
| vue | `^3.5.47` / 3.5.48 | MIT | 前端框架 |
| vue-router | `^4.6.5` / 4.6.5 | MIT | 路由 |
| lucide-vue-next | `^0.577.0` / 0.577.0 | ISC | 图标 |
| marked | `^18.4.2` / 18.4.2 | MIT | Markdown 渲染 |
| dompurify | `^3.5.2` / 3.5.2 | MPL-2.0 OR Apache-2.0 | Markdown HTML 清洗 |
| reka-ui | `^2.12.0` / 2.12.0 | MIT | 无头 UI 原语 |
| clsx | `^2.1.1` / 2.1.1 | MIT | 类名拼接 |
| tailwind-merge | `^3.7.3` / 3.7.3 | MIT | Tailwind 类名合并 |
| class-variance-authority | `^0.7.1` / 0.7.1 | Apache-2.0 | 组件变体 |
| vite | `^8.4.3` / 8.4.4 | MIT | 构建工具 |
| typescript | `~6.0.3` / 6.0.3 | Apache-2.0 | 类型系统 |
| vue-tsc | `^3.4.1` / 3.4.4 | MIT | Vue 类型检查 |
| tailwindcss | `^4.3.5` / 4.3.5 | MIT | 样式框架 |
| @vitejs/plugin-vue | `^6.1.1` / 6.1.2 | MIT | Vue 编译插件 |
| @tailwindcss/vite | `^4.3.5` | MIT | Tailwind Vite 集成 |
| tw-animate-css | `^1.5.0` | MIT | 动画工具类 |
| @types/node、@vue/tsconfig | 开发类型/配置 | MIT | 开发期类型与配置 |

## 3. 外部服务、数据源与条款

项目不会自动调用任何付费/外部服务；只有在用户显式配置并授权/触发时才会访问以下服务。使用者需自行遵守对应服务条款、隐私政策与数据使用限制：

- **OpenAI 兼容聊天/嵌入服务**：由用户配置 `CHAT_*` / `EMBEDDING_*`（或设置页）指向自己的服务商。发送简历、岗位、邮件或复盘材料前均在服务层检查用户明确授权；实际数据处理与留存由所选服务商条款约束。
- **Job Radar / `jobsearchradar`**：本地快照查询以 MIT 许可的 `jobsearchradar` SDK 完成；上游数据另有 `COMPLIANCE.md` 与 `DATA-LICENSE.md`，使用者应遵守其快照分发、使用范围及更新规则。本项目不提交真实快照、原始 JD 或账户信息。
- **OfferDao 官方 REST API**：使用用户个人 API Key 访问官方 `GET https://offerdao.ai/api/v1/postings/search`；额度、缓存、展示与数据使用受 OfferDao 服务条款（`https://offerdao.ai/terms`）、隐私政策（`https://offerdao.ai/privacy`）及字段参考文档约束。未配置 Key 时不发送请求。本项目不提交真实 Key 或完整原始招聘响应。
- **IMAP 邮箱**：使用用户自己的邮箱凭据只读同步；不发送、不回复、不删除、不移动邮件。邮件正文、发件人、线程 ID 属于个人数据，不提交真实邮件；测试仅使用合成 `.eml`。
- **JobHunter 预研**：`docs/evidence/P2-02-A/sources.md` 记录了对公开仓库 `Bynlk/JobHunter`（MIT）的只读接口与字段调研；项目未复制或打包其代码，调研脚本已从交付物移除，仅保留脱敏证据 JSON。
- **本机浏览器与截图**：验收截图只保存在已忽略的 `.runtime/` 或脱敏证据目录，不包含真实简历、真实邮箱或密钥。

## 4. 合规使用提醒

1. 不爬取需登录页面、不绕过反爬、不高频请求招聘平台。
2. 所有投递、招聘方回复、审批与沟通均为本地模拟；不向真实企业发送简历或邮件。
3. 模型输出只作为待核验建议，不能替代人工核对；证据校验仅证明文字出现在原文中，不保证模型未曲解或漏抽。
4. 不提交 `.env`、密钥、真实简历/邮件/岗位原始数据、`.runtime/` 或任何个人隐私信息。

# 职序 · CareerFlow

**给自己用的本地求职助手。** 把简历、岗位、投递记录和面试日程放在一起，打开工作台就能看到今天要处理什么。

[快速体验](#快速体验) · [功能导览](#功能导览) · [接入自己的数据](#接入自己的数据) · [开发指南](docs/DEVELOPMENT.md)

![求职工作台，左侧列出待办，右侧显示月历和当日安排，下方汇总投递进度](docs/images/dashboard.png)

> 仓库名是 CareerFlow，网页里的产品名是 OfferPilot。本文截图来自演示模式，使用合成数据。**投递和招聘方回复均为本地模拟**，不会向企业提交简历或发送邮件。

## 快速体验

只想先看看界面，准备好 **Node.js 22.12+** 和 npm 即可。在终端运行以下命令：

```bash
git clone https://github.com/ZHTodd223/CareerFlow.git
cd CareerFlow/frontend
npm ci
npm run dev:mock
```

打开终端显示的地址，通常是 [http://127.0.0.1:5173](http://127.0.0.1:5173)。演示模式不需要 Python、数据库或 API Key。

**推荐先试这两个操作**

- 在「AI 助手」的历史对话里打开「Java 后端实习岗位筛选」，看看助手如何区分已有的项目经验和还需要核实的岗位要求。
- 打开「智能日程」，在右侧事务中心找出时间冲突，再对照周历看看哪些时段可以调整。

## 功能导览

### 从简历里找出岗位需要的证据

比如你想找一份后端实习，岗位要求写着“熟悉 SQL”。先在「我的简历」里对照 PDF 原文，确认哪个项目实际用过 SQL，再去「岗位探索」看职责和要求。遇到搜索结果以外的岗位，也可以手动导入职位描述。

| 我的简历 · 核对项目经历 | 岗位探索 · 查看岗位要求 |
| --- | --- |
| [![简历项目经历与 PDF 原文并排显示](docs/images/resume.png)](docs/images/resume.png) | [![岗位列表与选中的 Java 后端开发实习岗位详情](docs/images/jobs.png)](docs/images/jobs.png) |

简历支持保留多个确认版本。上传新 PDF 后可以先改草稿，确认后再切换生效版本。当前只提取 PDF 中已有的文字，扫描件需要先做文字识别。

### 让 AI 解释匹配依据

> 帮我找一下杭州或上海的 Java 后端实习机会，想优先看能发挥项目经验的方向。

助手会展示调用过的工具、匹配依据和待核实条件。你可以据此判断哪段经历值得写进材料，哪些信息还得问招聘方。要使用简历等个人数据时，由你在会话中授权。

![AI 助手对照两份后端实习岗位，分别列出已有条件、待核实项和下一步建议](docs/images/assistant.png)

### 跟踪投递，安排面试

「投递管理」按岗位保留材料、进度和下一步行动。材料草稿可以修改并重新核验，人工确认和模拟投递审批分开进行。

收到面试邀请后，可以只读同步邮箱，逐封授权提取时间与地点，再用课程表和已有日程检查冲突。**是否登记或改期，由你确认。**

| 投递管理 · 每份申请的下一步 | 智能日程 · 课程、笔试与面试 |
| --- | --- |
| [![投递记录按公司和岗位列出当前阶段及下一步行动](docs/images/applications.png)](docs/images/applications.png) | [![智能日程周视图和右侧的邮件、冲突与待办事项](docs/images/schedule.png)](docs/images/schedule.png) |

### 回看哪些尝试有结果

「求职复盘」可以按时间范围查看投递阶段分布和反馈记录。先看哪些岗位走到了面试，再对照当时的反馈，决定下一次该改搜索条件、补材料，还是多准备一轮技术面。

![求职复盘展示近七天的阶段分布与反馈时间线](docs/images/review.png)

## 接入自己的数据

需要 **Python 3.12+、uv、Node.js 22.12+ 和 npm**。如果正在运行演示模式，先用 `Ctrl+C` 停掉它。下面两个终端都从项目根目录开始。

**终端一 · 启动 FastAPI 后端**

```bash
uv sync --locked
uv run uvicorn career.api.app:app --host 127.0.0.1 --port 8000
```

**终端二 · 启动 Vue 前端**

```bash
cd frontend
npm ci
npm run dev
```

打开网页后进入「系统设置」，按需配置要用的功能。也可以参考 [环境变量示例](.env.example) 创建本地 `.env`。设置页保存的配置优先于环境变量和 `.env`。

| 想做什么 | 需要准备什么 |
| --- | --- |
| 提取简历、生成材料、与助手对话 | 支持工具调用的 OpenAI 兼容模型，填写服务地址、模型名和密钥 |
| 搜索岗位 | 配置 Job Radar 本地快照目录或 OfferDao API Key。手动导入岗位无需配置数据源 |
| 读取招聘邮件 | 支持 IMAP 的邮箱及授权码 |
| 使用向量知识库和长期偏好记忆 | Embedding 服务地址、模型名和密钥 |
| 重启后继续跟踪投递和日程 | 按[数据库初始化说明](docs/DEVELOPMENT.md#3-mysql-初始化与升级)准备 MySQL 8.0+，切换存储后重启后端 |

> **准备长期使用前，先选好存储方式。** 默认 `memory` 模式下，投递、收藏和日程等记录会在后端退出时丢失。简历、助手会话、同步邮件和工作流检查点另存于本机 `.runtime/` 下的 SQLite 文件。

项目面向单人本机使用，没有多用户登录隔离，请只监听 `127.0.0.1`。接入外部模型后，授权处理的内容可能会发往你配置的服务。不要公开 `.env`、`.runtime/`、真实简历或邮件。

## 开发与测试

前端使用 Vue 3、TypeScript 和 Vite，后端使用 FastAPI。AI 助手通过 SSE 返回消息，模拟投递审批和日程规划使用 LangGraph 保存流程进度。

| 从哪里开始读 | 对应代码 |
| --- | --- |
| 网页与接口 | [Vue 页面](frontend/src/views) · [前端请求](frontend/src/services) · [FastAPI 路由](career/api/routers) |
| 简历与岗位 | [简历](career/resume) · [岗位](career/jobs) · [匹配](career/matching) |
| 材料与投递 | [材料](career/materials) · [投递](career/applications) · [工作流](career/workflows) |
| 邮件与日程 | [招聘邮件](career/mail) · [日程与课程表](career/schedule) · [复盘](career/review) |
| 助手与工具 | [助手会话](career/assistant) · [业务工具](career/agent_tools) · [向量检索](rag) |

```bash
# 在项目根目录运行后端离线测试
uv run python -m unittest discover -s tests -q

# 安装前端依赖后，检查类型并构建
cd frontend
npm run build
```

<details>
<summary>其他入口 · Streamlit 与命令行</summary>

在项目根目录按需选择一个入口运行：

```bash
uv run streamlit run app.py --server.address 127.0.0.1
uv run python main.py --session demo
uv run python -m career.mail --help
uv run python -m career.jobs.snapshot_schedule --status
```

Streamlit 的页面代码集中在 [career/pages](career/pages)，与 Web 后端复用业务服务。

</details>

[项目背景与上下文](docs/PROJECT_CONTEXT.md) · [架构说明](docs/ARCHITECTURE.md) · [开发与数据库配置](docs/DEVELOPMENT.md) · [验收记录](docs/ACCEPTANCE.md) · [Agent 学习路线](AGENT_LEARNING_ROADMAP.md) · [第三方依赖与数据来源](docs/THIRD_PARTY_NOTICES.md)

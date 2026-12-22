# P6-C5 投递管理浏览器验收截图

以下均为隔离运行的 OfferPilot 页面截图：真实模式使用独立 `_test` MySQL 库、临时简历/助手数据库与合成岗位/投递数据；Mock 模式使用独立 `.env.mock` 构建，不请求 `/api`。截图中的“合成”“（合成）”字样及 Mock 提示用于区分测试夹具与真实个人数据。

## 真实模式
- `01-real-list-1920x1080.png`、`02-real-list-1440x900.png`、`03-real-list-1280x720.png`、`04-real-list-mobile-390x844.png`：列表四档视口；精确名称匹配但未确认的招聘事件以“待核对候选（不计入行动）”显示。
- `05-real-journey-1440x900.png`、`06-real-journey-mobile-390x844.png`：SVG 求职进程曲线；笔试节点显示“— / 暂未独立统计”，不以 0 误报。`20-real-written-test-unavailable-1440x900.png` 为笔试节点点击后的说明。
- `07-real-journey-closed-1440x900.png`：已拒绝与已撤回的独立结束记录。
- `08-real-detail-1440x900.png`、`10-real-detail-materials-1440x900.png`、`11-real-detail-mobile-390x844.png`：详情抽屉、显式关联的下一步行动、待核对候选、材料版本快照与移动端布局。
- `09-real-detail-approval-receipt-1440x900.png`：审批已执行但普通界面不展露 UUID/`simulated` 等技术字段；“技术详情 / 审计信息”可展开。`21-real-detail-technical-expanded-1440x900.png` 为展开后的原始审计信息。
- `12-real-wizard-step2-1440x900.png`、`13-real-wizard-step3-1440x900.png`、`14-real-wizard-step2-mobile-390x844.png`：三步向导。
- `17-real-api-failure-1440x900.png`：真实接口失败时统计卡显示“—”、记录总数显示“暂不可用”并提供重试，不回退 Mock。
- `18-real-assistant-handoff-prefill-1440x900.png`：AI 助手入口复用精确可信岗位目标并预填意图，用户仍需主动发送。
- `19-real-snapshot-mismatch-1440x900.png`：历史投递快照与当前岗位快照不同时明确标示差异，禁止静默替换并停用 AI 交接。

## Mock 模式
- `15-mock-list-1440x900.png`：明确标注的合成演示数据；招聘候选与下一步行动分离。
- `16-mock-approval-1440x900.png`：合成场景中的详情审批演示（审批与回执仅用于 Mock 演示）；本轮 Mock 浏览器流程的网络记录中 `/api` 请求数为 0。

本轮还有脚本化检查覆盖：四档视口横向溢出均为 0、页面 native `<select>` 为 0、shadcn-vue Select 菜单背景为白色、C4 精确目标绑定与错误快照 409、招聘候选不进入行动、旧/失效审批不成为行动、真实读取失败统计为“—”并重试、Host Token 不进入构建产物。

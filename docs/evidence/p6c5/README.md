# P6-C5 投递管理浏览器验收截图

以下均为隔离运行的 OfferPilot 页面截图：真实模式使用独立 `_test` MySQL 库、临时简历/助手数据库与合成岗位/投递数据；Mock 模式使用独立 `.env.mock` 构建，不请求 `/api`。截图中的“合成”“（合成）”字样及 Mock 提示用于区分测试夹具与真实个人数据。

## 真实模式
- `01-real-list-1920x1080.png`、`02-real-list-1440x900.png`、`03-real-list-1280x720.png`、`04-real-list-mobile-390x844.png`：列表四档视口。
- `05-real-journey-1440x900.png`、`06-real-journey-mobile-390x844.png`：SVG 求职进程曲线；笔试节点明确显示 0（状态机未单列）。
- `07-real-journey-closed-1440x900.png`：已拒绝与已撤回的独立结束记录。
- `08-real-detail-1440x900.png`、`10-real-detail-materials-1440x900.png`、`11-real-detail-mobile-390x844.png`：详情抽屉、真实下一步行动、材料版本快照与移动端布局。
- `09-real-detail-approval-receipt-1440x900.png`：人工审批执行后展示 `channel=simulated` 的真实本地回执。
- `12-real-wizard-step2-1440x900.png`、`13-real-wizard-step3-1440x900.png`、`14-real-wizard-step2-mobile-390x844.png`：三步向导。
- `17-real-api-failure-1440x900.png`：真实接口失败时只显示错误与重试，不回退 Mock。
- `18-real-assistant-handoff-prefill-1440x900.png`：AI 助手入口只绑定可信上下文并预填意图，用户仍需主动发送。

## Mock 模式
- `15-mock-list-1440x900.png`：明确标注的合成演示数据。
- `16-mock-approval-1440x900.png`：合成场景中的详情审批演示（审批与回执仅用于 Mock 演示）；本轮 Mock 浏览器流程的网络记录中 `/api` 请求数为 0，三步向导也已用合成岗位走通。

本轮还有脚本化检查覆盖：四档视口横向溢出均为 0、页面 native `<select>` 为 0、shadcn-vue Select 菜单背景为白色、筛选/排序/详情/审批/向导取消返回与重复提示、手动导入确认、真实 MySQL 重启一致性与 Host Token 不进入构建产物。

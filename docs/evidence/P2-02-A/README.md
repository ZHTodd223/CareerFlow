# P2-02-A 脱敏证据与复查

这里是 [P2-02-A 调研报告](../../P2-02-A.md) 的可复查附件，不是正式 JobProvider / JobService 或 CareerFlow 依赖。所有大快照、原 JD、原始响应、账户信息和 API Key 都不提交；只保留公开岗位事实与检查结果。

## 文件

- `radar-matrix.json`：Job Radar 官方 `search_jobs` 九组查询的计数、字段缺失统计、每格前 8 条代表结果和标题初筛；由 `radar_matrix.py` 生成。完整返回仍只留在临时调研目录。
- `radar-doctor.json`：在下载校验并通过官方导入器激活后的 `jobradar doctor` 输出，含实际数据截至时间、数据库大小、字段覆盖率、来源状态。仅证明这次快照，不是服务 SLA。
- `radar-snapshot-manifest.json`：官方 Release 附件名与 SHA-256；允许验证实际下载的三份官方附件与测试快照的对应关系。
- `jobhunter-matrix.json`：腾讯、快手、美团各三个公开 API 查询的脱敏统计、城市、类型与有限标题样例。矩阵采用原始字段判断，未使用上游错误归一化结果。
- `jobhunter-normalized-audit.json`：直接复用上游 `_parse_api_item` 后实际字段完整性和分类结果的样例，用于说明为何不能原样接入。
- `jobhunter_matrix.py`、`radar_matrix.py`、`fetch_radar_assets.py`、`fetch_radar_parallel.py`：本次使用的测试和慢速下载脚本副本。
- `offerdao-public-sample.json`：12 月 15 日依据公开 sitemap 选出的 10 个 OfferDao 公开页面中的 18 张 Schema.org JobPosting 岗位卡。**这是公开页便利抽样，不是搜索 API 的九组结果，也不代表成都 / 重庆覆盖。** 未保存原始页面、联系方式或账号资料。
- `offerdao-retest-matrix.json`：12 月 16 日使用人工提供的个人 Key 对官方 `GET /api/v1/postings/search` 的九组完整分页结果，含每组 `total`、实际返回、字段覆盖、日期分布、标题初筛、少量公开样例及分页审计；响应中返回的公开职位内容未全部提交，仅保留短标题 / 摘要。
- `offerdao-inventory-summary.json`：同一日 `employment_type=实习` 全量 492 条卡片（17 页）的审计：唯一 ID、类型混合、多岗位子项、字段缺失、有效期、日期等；不复制完整 JD。
- `offerdao-probes.json`：OfferDao 的筛选、排序、`limit` / `offset` 行为与错误响应摘要；不含请求头中的 Key。
- `offerdao-role-probes.json`：OfferDao `role` 子串与 `employment_type=实习` 组合、全量规模 / 关键词对照的脱敏摘要，支持报告中的角色筛选行为观察。
- `offerdao_retest.py`、`offerdao_paginate.py`、`offerdao_matrix_complete.py`：补测与审计脚本副本，仅使用 Python 标准库；从临时未跟踪的 `.personal-key` 读取凭证，不包含真实 Key。请勿把凭证放进仓库。

## 复查时注意

1. 在独立目录运行，不在 CareerFlow 的 `.venv` 安装 Job Radar / JobHunter 或下载数据；本阶段未改正式依赖。
2. Job Radar 的 `radar_matrix.py` 接收调研根目录作为参数，读取 `JOBRADAR_HOME` 里的官方已激活快照，输出 `radar/`；下载脚本只用于处理当前网络下 `jobradar update` 读取超时的情形，不是官方替代安装方式。下载采用公开 Release、按官方清单校验 SHA-256，官方 `import_text_stream` 重建正文库。
3. `jobhunter_matrix.py` 仅使用 Python 标准库 HTTP 对公开 JSON 接口做三家公司各三次查询，没有 stealth、浏览器或账号。复跑前确认公开接口条款、频率和岗位类型；不能将样本扩张为大规模采集。
4. 12 月 15 日 OfferDao 共享开放 Key 配额用尽，搜索未成功；12 月 16 日使用人工提供的个人 Key 补测成功。后续复查应使用自己的、人工授权的个人 Key；不要提交 Key、不要把临时 `.personal-key` 复制进仓库，也不要改用其他账号。个人 Key 补测结果以 `offerdao-retest-matrix.json` 为准，不能由 12 月 15 日 `offerdao-public-sample.json` 的公开页补出查询数量。
5. 汇总中的“标题相关”是保守标题关键词筛选，不代表学历 / 经验 / 届次资格，也不代表岗位仍可投。数据随时间变动，链接仅公开岗位来源，没有投递或执行岗位正文中的任何指令。

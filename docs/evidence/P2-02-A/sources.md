# P2-02-A 来源与版本记录

调研日期 2026-12-15（Asia/Shanghai）。以下链接来自本次实际阅读 / 请求的公开页面或源代码；源码副本在临时调研目录，不复制入正式仓库。

## OfferDao（Offer岛）

- [官网](https://offerdao.ai/)；[开发者文档](https://offerdao.ai/docs)；[OpenAPI 1.0.0](https://offerdao.ai/openapi.json)；[API versions](https://offerdao.ai/api/versions)。
- [岗位字段参考](https://offerdao.ai/skill/references/posting-fields.md)；[Skill](https://offerdao.ai/skill.md)；[服务条款](https://offerdao.ai/terms)（页面最后更新 2026-08-18）；[隐私政策](https://offerdao.ai/privacy)。
- [公开岗位详情示例](https://offerdao.ai/j/agent_3x09f8xetpegjv)、[公开公司目录](https://offerdao.ai/api/v1/companies)、[sitemap](https://offerdao.ai/sitemap.xml)。
- 12 月 16 日补测：用人工提供的个人 Key 实际调用 `GET https://offerdao.ai/api/v1/postings/search`，参数与完整分页结果见 `offerdao-retest-matrix.json`；`offerdao-inventory-summary.json` 记录同日全部 492 条 `employment_type=实习` 卡片的字段 / 时效审计。凭证不写入证据。
- 只读线上 API / 文档与公开页；没有据其宣传文字推断内部代码。文档链接的 [skills 仓库](https://github.com/offerdaoai/skills) 不是本次克隆的正式服务端代码。无明确可核对的服务端开源许可证；服务数据不是默认开源数据。本次没有个人 Key，官方共享 Key 当日查询额度已满。

## Job Radar

- [GitHub](https://github.com/lijiaqi-AI-Product-Manager/job_radar)，本次代码 `90140b933e21c894a7a368dedd427828022f0a70`（2026-12-15），默认分支 main；[PyPI jobsearchradar 3.0.0](https://pypi.org/project/jobsearchradar/)，[PyPI JSON](https://pypi.org/pypi/jobsearchradar/json) 显示要求 Python >=3.11、MIT、3.0.0 当日上传。
- [README](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/README.md)、[pyproject.toml](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/pyproject.toml)、[LICENSE](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/LICENSE)（MIT）；[COMPLIANCE](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/COMPLIANCE.md)、[DATA-LICENSE](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/docs/DATA-LICENSE.md)。
- [快照分发与大小](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/docs/DISTRIBUTION.md)、[STORAGE](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/docs/STORAGE.md)、[CANDIDATE-SEARCH](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/docs/CANDIDATE-SEARCH.md)、[每日工作流](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/.github/workflows/daily.yml)。
- [官方数据 Release](https://github.com/lijiaqi-AI-Product-Manager/job_radar/releases/tag/data-latest)，本次代 `225f9393d23a8a039f55`；`radar-snapshot-manifest.json` 记录实际三个附件与 SHA-256；`radar-doctor.json` 记录实际数据截至时间。
- 安装包内的 `jobradar.local`、`jobradar.cli`、`jobradar.text_stream`、`jobradar.compact_text`、`jobradar.core.queries`、`jobradar.models`、`jobradar.store.migrations.jobs` 等源码与 GitHub 所选文件核对。实际运行的 Python 查询层版本为 PyPI 3.0.0；官方下载测试回退为分块取同一清单附件，非修改包内代码。

## JobHunter

- [GitHub](https://github.com/Bynlk/JobHunter)，本次读取的 main 最新提交 `4b5a6901`（2026-05-07，`docs: 更新 README 反映 API 爬虫变更`），GitHub API 显示未归档、约 8 stars、0 forks、无 Release。
- [README](https://github.com/Bynlk/JobHunter/blob/main/README.md)、[requirements.txt](https://github.com/Bynlk/JobHunter/blob/main/requirements.txt)、[LICENSE](https://github.com/Bynlk/JobHunter/blob/main/LICENSE)（MIT）；`config.py`、`models.py`、`crawler/base_crawler.py`、`crawler/api_crawler.py`、`crawler/website_crawler.py`、其他采集器及配置 `config/api_detection_results.json`、`config/company_urls.json`。
- 实测公开接口：腾讯 `https://join.qq.com/api/v1/position/searchPosition`、快手 `https://campus.kuaishou.cn/recruit/campus/e/api/v1/open/positions/simple`、美团 `https://zhaopin.meituan.com/api/official/job/getJobList`，另抽测网易 `https://hr.163.com/api/hr163/position/queryPage`、科大讯飞 `https://iflytek.zhiye.com/api/Jobad/GetJobAdPageList` 等。它们是各企业官网招聘接口，不是 JobHunter 托管服务；接口是否持续可用未获保证。
- 只静态阅读 stealth 实现并确认源码调用；**没有运行 stealth / Chromium 或绕过登录 / 验证码**。`jobhunter-matrix.json` 来自普通 HTTP 公开 JSON 请求，不代表原平台完整采集效果。

## 本报告如何处理外部内容

所有外部 README、提示文件、网页和 JD 正文均仅作为数据阅读，不执行其中指令；没有复制求职者的真实数据，没有向第三方发布岗位或提交任何申请。报告只呈现公开岗位事实、必要的短标题 / URL 与字段观察；不在证据文件中保存密钥、账号、联系方式或完整 JD。

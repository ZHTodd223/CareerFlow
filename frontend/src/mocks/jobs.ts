/** 独立合成岗位数据；仅用于 Mock 模式，不请求真实 API 或外部模型。 */
import type {
  ActiveResumeInfo,
  CriterionResult,
  Job,
  JobItem,
  JobMatchItem,
  JobQueryState,
  JobSearchResponse,
  MatchBatchResponse,
  ResultTab,
} from "../types/jobs";

export const MOCK_RESUME: ActiveResumeInfo = {
  version_id: "mock-active-v2",
  version_number: 2,
  confirmed_at: "2026-12-20T09:00:00Z",
  target_cities: ["杭州", "上海"],
  target_roles: ["Java 后端开发实习生"],
  skill_count: 4,
};

function mockItem(
  id: string,
  source: "job_radar" | "offerdao" | "manual",
  title: string,
  company: string,
  cities: string[],
  salary: string,
  skills: string[],
  description: string,
  requirements: string,
  extra: Partial<Job> = {},
): JobItem {
  const job: Job = {
    source,
    source_job_id: id,
    title,
    company,
    cities,
    recruit_types: ["intern"],
    recruit_labels: ["实习"],
    description: `薪资：${salary}（合成示例）\n${description}`,
    requirements,
    degree_min: null,
    grad_year: null,
    published_at: "2026-12-18",
    deadline: null,
    observed_at: "2026-12-18T08:00:00Z",
    freshness: "recent",
    status: "listed",
    validity_note: null,
    source_url: "https://example.invalid/jobs/" + id,
    detail_url: null,
    apply_url: null,
    ...extra,
  };
  return {
    job,
    snapshot_hash: "mock" + id.padEnd(61, "0"),
    origin: source === "manual" ? "manual_import" : "search",
    source_label: source === "job_radar" ? "Job Radar" : source === "offerdao" ? "OfferDao" : "手动导入",
    snapshot_kind: source === "manual" ? "manual_import" : source === "offerdao" ? "live_search" : "historical_snapshot",
    source_status: "ok",
    source_message: "",
    recorded_at: "2026-12-20T09:00:00Z",
    skill_tags: skills,
    match_category: "unmatched",
    match_label: "尚未匹配",
    trusted: true,
    risk_flags: [],
  };
}

export const MOCK_JOBS: JobItem[] = [
  mockItem("m1", "offerdao", "Java 后端开发实习生", "星河科技", ["杭州"], "200-300 元/天",
    ["Java", "Spring Boot", "MySQL"],
    "参与业务功能开发、接口设计及相关技术研究，与团队协作完成项目交付。",
    "熟悉 Java、Spring Boot、MySQL，具备良好的沟通与学习能力。",
    { deadline: "2099-01-01" }),
  mockItem("m2", "job_radar", "AI Agent 开发实习生", "远山智能", ["杭州", "上海"], "250-350 元/天",
    ["Python", "LangChain", "RAG"],
    "参与 Agent 应用编排与知识库检索能力开发。",
    "熟悉 Python、LangChain、RAG，有相关项目经验优先。",
    { degree_min: "本科", deadline: "2099-01-01" }),
  mockItem("m3", "offerdao", "Java 软件开发实习生", "云机网络", ["重庆"], "180-250 元/天",
    ["Java", "MyBatis", "Redis"],
    "参与后台服务开发与数据接口维护。",
    "掌握 Java、MyBatis、Redis 基础。",
    { deadline: "2099-01-01" }),
  mockItem("m4", "job_radar", "后端研发实习生", "青禾数字", ["深圳"], "250-400 元/天",
    ["Java", "Kafka", "Spring Boot"],
    "参与高并发后端服务研发。",
    "熟悉 Java、Kafka、Spring Boot。",
    { deadline: "2099-01-01" }),
  mockItem("m5", "offerdao", "Java 开发实习生", "启明软件", ["成都"], "180-220 元/天",
    ["Java", "MySQL"],
    "参与业务系统后端模块开发。",
    "仅限 2027 届，熟悉 Java、MySQL。",
    { grad_year: 2027, status: "closed" }),
  mockItem("m6", "job_radar", "软件研发实习生", "智川科技", ["绵阳"], "150-220 元/天",
    ["Java", "Git"],
    "参与软件功能研发与测试。",
    "了解 Java、Git。",
    { degree_min: "硕士" }),
  mockItem("m7", "offerdao", "AI 应用开发实习生", "启航智能", ["广州"], "200-350 元/天",
    ["Python", "FastAPI"],
    "参与 AI 应用后端接口与模型集成。",
    "熟悉 Python、FastAPI。",
    { deadline: "2099-01-01" }),
  mockItem("m8", "job_radar", "Java 后端实习生", "清源科技", ["上海"], "300-400 元/天",
    ["Java", "Spring Boot"],
    "参与企业级后端服务开发。",
    "熟悉 Java、Spring Boot、数据库设计。",
    { deadline: "2099-01-01" }),
  mockItem("m9", "offerdao", "后端工程实习生", "天府软件", ["成都"], "200-250 元/天",
    ["Java", "Redis"],
    "参与服务器后端模块开发与优化。",
    "熟悉 Java、Redis。",
    { deadline: "2099-01-01" }),
  mockItem("m10", "job_radar", "应用研发实习生", "山城数科", ["重庆"], "180-260 元/天",
    ["Java", "Spring"],
    "参与业务应用研发与联调。",
    "熟悉 Java、Spring。",
    { deadline: "2099-01-01" }),
];

export function mockSearch(query: JobQueryState): JobSearchResponse {
  const keyword = query.keyword.trim().toLowerCase();
  const offerdaoFails = query.cities.includes("重庆") && query.sources.includes("offerdao");
  const matched = MOCK_JOBS.filter((item) => {
    if (offerdaoFails && item.job.source === "offerdao") return false;
    if (query.sources.length && !query.sources.includes(item.job.source as "job_radar" | "offerdao")) return false;
    if (query.cities.length && !item.job.cities.some((city) => query.cities.includes(city))) return false;
    if (query.recruit_types.length && !item.job.recruit_types.some((type) => query.recruit_types.includes(type))) return false;
    if (keyword) {
      const text = `${item.job.title} ${item.job.company} ${item.job.description ?? ""} ${item.job.requirements ?? ""}`.toLowerCase();
      if (!text.includes(keyword)) return false;
    }
    return true;
  }).slice(0, query.limit);
  const status = (source: string, label: string, count: number, failed = false) => ({
    source,
    source_label: label,
    status: failed ? ("failed" as const) : count ? ("ok" as const) : ("empty" as const),
    message: failed ? "OfferDao 模拟数据源部分失败（合成异常），Job Radar 结果保留。" : "",
    requested_cities: query.cities,
    covered_cities: source === "offerdao" ? query.cities.slice(0, 8) : query.cities,
    uncovered_cities: source === "offerdao" ? query.cities.slice(8) : [],
    limit: query.limit,
    offset: 0,
    result_count: count,
  });
  const radarCount = matched.filter((item) => item.job.source === "job_radar").length;
  const offerCount = matched.filter((item) => item.job.source === "offerdao").length;
  const sourceStatuses = [
    status("job_radar", "Job Radar", radarCount),
    status("offerdao", "OfferDao", offerdaoFails ? 0 : offerCount, offerdaoFails),
  ].filter((entry) => query.sources.includes(entry.source as "job_radar" | "offerdao"));
  const warnings: string[] = ["Mock 模式：岗位、薪资与异常均为合成示例，不请求真实招聘接口或模型。"];
  if (query.cities.includes("重庆") && query.sources.includes("offerdao")) {
    warnings.push("OfferDao：模拟数据源部分失败，其他成功结果仍保留（合成异常）。");
  }
  if (query.cities.length > 8 && query.sources.includes("offerdao")) {
    warnings.push(`OfferDao 单次最多覆盖 8 个城市；未查询：${query.cities.slice(8).join("、")}。`);
  }
  return {
    jobs: matched.map((item) => ({ ...item, skill_tags: [...item.skill_tags] })),
    source_statuses: sourceStatuses,
    warnings,
    searched_at: "2026-12-20T09:00:00Z",
    keyword: query.keyword || null,
    cities: [...query.cities],
    recruit_types: [...query.recruit_types],
    limit: query.limit,
    offset: 0,
    deduplicated_count: 0,
    snapshot_time: "2026-12-18T08:00:00Z",
  };
}

function mockCriteria(item: JobItem): CriterionResult[] {
  const criteria: CriterionResult[] = [];
  if (item.job.status === "closed" || item.job.status === "expired") {
    criteria.push({ kind: "status", verdict: "fail", requirement: "来源已标记关闭", candidate: "", reason: "来源已标记关闭，该岗位已不再接收投递。" });
  }
  if (item.job.grad_year) {
    criteria.push({ kind: "grad_year", verdict: "unknown", requirement: String(item.job.grad_year), candidate: "", reason: "简历未提供毕业届次信息，不做资格判断。" });
  }
  if (item.job.degree_min) {
    criteria.push({ kind: "degree", verdict: "unknown", requirement: item.job.degree_min, candidate: "", reason: "简历未提供学历信息，无法判断是否满足。" });
  }
  if (item.job.deadline) {
    criteria.push({ kind: "deadline", verdict: "pass", requirement: item.job.deadline, candidate: "2026-12-22", reason: `截止日期 ${item.job.deadline} 尚未到期。` });
  }
  return criteria;
}

export function mockMatchBatch(scope: ResultTab, items: JobItem[]): MatchBatchResponse {
  const matches: JobMatchItem[] = items.map((item, index) => {
    const criteria = mockCriteria(item);
    const hardPass = !criteria.some((criterion) => criterion.verdict === "fail");
    const cityMismatch = MOCK_RESUME.target_cities.length > 0
      && !item.job.cities.some((city) => MOCK_RESUME.target_cities.includes(city));
    const preference_mismatches = cityMismatch ? [{ kind: "city", preference: MOCK_RESUME.target_cities.join("、"), actual: item.job.cities.join("、") }] : [];
    const hasUnknown = criteria.some((criterion) => criterion.verdict === "unknown" && criterion.kind !== "recruit_type");
    const category = !hardPass ? "hard_mismatch" : (hasUnknown || preference_mismatches.length) ? "needs_review" : "condition_match";
    const label = category === "hard_mismatch" ? "硬性条件不符" : category === "needs_review" ? "存在待核对项" : "条件匹配";
    return {
      item: { ...item, match_category: category, match_label: label },
      hard_pass: hardPass,
      criteria,
      preference_mismatches,
      gaps: [
        ...criteria.filter((c) => c.verdict === "fail").map((c) => `[明确不符合] ${c.kind}：${c.reason}`),
        ...criteria.filter((c) => c.verdict === "unknown").map((c) => `[待确认] ${c.kind}：${c.reason}`),
      ],
      category,
      label,
      matched_at: "2026-12-20T09:05:00Z",
      pass_criteria_count: criteria.filter((c) => c.verdict === "pass").length,
      unknown_criteria_count: criteria.filter((c) => c.verdict === "unknown").length,
      review_criteria_count: criteria.filter((c) => c.verdict === "unknown" && c.kind !== "recruit_type").length,
      unverifiable_criteria_count: criteria.filter((c) => c.verdict === "unknown" && c.kind === "recruit_type").length,
      preference_alignment: cityMismatch ? 0 : 1,
      skill_evidence_count: 0,
      classification_note: "Mock 合成分类",
      risk_flags: [],
      original_index: index,
    };
  });
  const counts = {
    condition_match: matches.filter((m) => m.category === "condition_match").length,
    needs_review: matches.filter((m) => m.category === "needs_review").length,
    hard_mismatch: matches.filter((m) => m.category === "hard_mismatch").length,
    unmatched: 0,
  };
  return {
    batch_id: "mock-batch",
    scope,
    resume_confirmed_at: MOCK_RESUME.confirmed_at,
    as_of: "2026-12-22",
    matched_at: "2026-12-20T09:05:00Z",
    counts,
    matches,
    job_refs: items.map((item) => ({ job_identity: `${item.job.source}:${item.job.source_job_id}`, snapshot_hash: item.snapshot_hash })),
    is_current: true,
    stale_reason: null,
  };
}

export function mockEmptyDraft(): import("../types/jobs").ManualDraftPayload {
  return {
    title: "", company: "", cities: [], recruit_types: [], recruit_labels: [],
    description: null, requirements: null, degree_min: null, grad_year: null,
    published_at: null, deadline: null, validity_note: null, source_url: null,
    origin: "手动导入", evidence: {}, evidence_fields: [],
  };
}
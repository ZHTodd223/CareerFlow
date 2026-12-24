/** 岗位探索 Mock 模式控制器：纯合成数据与本地规则，不请求真实 API 或模型。 */
import { reactive, ref } from "vue";
import { MOCK_JOBS, MOCK_RESUME, mockEmptyDraft, mockMatchBatch, mockSearch } from "../mocks/jobs";
import type {
  ActiveResumeInfo,
  JobExplorationController,
  JobItem,
  JobQueryState,
  JobSearchResponse,
  ManualDraftPayload,
  ManualImportRecord,
  MatchBatchResponse,
  ResultTab,
  TrustedJobHandoffResponse,
} from "../types/jobs";

export function useMockJobExploration(): JobExplorationController {
  const loading = ref(false);
  const matching = ref(false);
  const error = ref("");
  const notice = ref("");
  const activeResume = ref<ActiveResumeInfo | null>({ ...MOCK_RESUME });
  const searchResult = ref<JobSearchResponse | null>(null);
  const favorites = ref<Set<string>>(new Set());
  const imported = ref<JobItem[]>([]);
  let lastImport: ManualImportRecord | null = null;

  async function searchJobs(query: JobQueryState): Promise<JobSearchResponse | null> {
    loading.value = true;
    error.value = "";
    await Promise.resolve();
    const result = mockSearch(query);
    searchResult.value = result;
    loading.value = false;
    return result;
  }

  async function loadFavorites(): Promise<JobItem[]> {
    return [...imported.value, ...MOCK_JOBS].filter((item) => favorites.value.has(`${item.job.source}:${item.job.source_job_id}`));
  }

  async function toggleFavorite(item: JobItem): Promise<boolean> {
    const identity = `${item.job.source}:${item.job.source_job_id}`;
    const next = new Set(favorites.value);
    if (next.has(identity)) {
      next.delete(identity);
      favorites.value = next;
      return false;
    }
    next.add(identity);
    favorites.value = next;
    return true;
  }

  async function matchBatch(
    scope: ResultTab,
    items: JobItem[],
    confirmed: boolean,
  ): Promise<MatchBatchResponse | null> {
    matching.value = true;
    await Promise.resolve();
    if (!confirmed) {
      error.value = "请先确认使用当前已生效简历后再匹配。";
      matching.value = false;
      return null;
    }
    const batch = mockMatchBatch(scope, items);
    matching.value = false;
    return batch;
  }

  async function prepareImport(payload: {
    raw_text: string; title: string; company: string; origin: string; source_url: string;
  }): Promise<ManualImportRecord | null> {
    if (!payload.raw_text.trim()) {
      error.value = "请粘贴非空的 JD 文本；尚未调用模型。";
      return null;
    }
    lastImport = {
      record_id: "mock-record",
      cleaned_text: payload.raw_text.trim(),
      draft: mockEmptyDraft(),
      issues: [],
      extracted: false,
      confirmed_item: null,
      used_model: false,
      revision: 0,
    };
    return lastImport;
  }

  async function extractImport(
    _recordId: string,
    consented: boolean,
    expectedRevision: number,
  ): Promise<ManualImportRecord | null> {
    if (!lastImport || lastImport.revision !== expectedRevision) {
      error.value = "导入记录已被其他操作更新，请刷新后重试。";
      return null;
    }
    if (!consented) {
      error.value = "尚未同意把文本发送给模型，未调用模型。";
      return null;
    }
    if (!lastImport) return null;
    error.value = "Mock 模式不调用外部模型，请使用「人工填写草稿」完成导入。";
    return lastImport;
  }

  async function saveLocalDraft(
    _recordId: string,
    draft: ManualDraftPayload,
    expectedRevision: number,
  ): Promise<ManualImportRecord | null> {
    if (!lastImport) return null;
    if (lastImport.revision !== expectedRevision) {
      error.value = "导入记录已被其他操作更新，请刷新后重试。";
      return null;
    }
    lastImport = {
      ...lastImport, draft, extracted: true, issues: [], used_model: false,
      revision: lastImport.revision + 1,
    };
    return lastImport;
  }

  async function confirmImport(payload: {
    record_id: string;
    draft: ManualDraftPayload;
    title: string;
    company: string;
    origin: string;
    source_url: string | null;
    acknowledged: boolean;
    expected_revision: number;
  }): Promise<ManualImportRecord | null> {
    if (!payload.acknowledged || !lastImport) {
      error.value = "请勾选人工核验确认后再导入。";
      return null;
    }
    const title = payload.title.trim() || payload.draft.title;
    const company = payload.company.trim() || payload.draft.company;
    if (!title || !company) {
      error.value = "生成统一岗位前请补全岗位名称和公司。";
      return null;
    }
    const job: JobItem = {
      job: {
        source: "manual",
        source_job_id: "mock-import-" + Date.now(),
        title,
        company,
        cities: payload.draft.cities,
        recruit_types: payload.draft.recruit_types,
        recruit_labels: payload.draft.recruit_labels,
        description: payload.draft.description,
        requirements: payload.draft.requirements,
        degree_min: payload.draft.degree_min,
        grad_year: payload.draft.grad_year,
        published_at: payload.draft.published_at,
        deadline: payload.draft.deadline,
        observed_at: null,
        freshness: "unknown",
        status: "unknown",
        validity_note: payload.draft.validity_note,
        source_url: payload.source_url,
        detail_url: null,
        apply_url: null,
      },
      snapshot_hash: "mockimport" + String(Date.now()).padStart(55, "0"),
      origin: "manual_import",
      source_label: "手动导入",
      snapshot_kind: "manual_import",
      source_status: "saved",
      source_message: "用户人工核验并确认导入（Mock 合成）",
      recorded_at: new Date().toISOString(),
      skill_tags: [],
      match_category: "unmatched",
      match_label: "尚未匹配",
      trusted: true,
      risk_flags: ["Mock 合成手动岗位"],
    };
    imported.value = [job, ...imported.value];
    lastImport = {
      ...lastImport,
      confirmed_item: job,
      revision: lastImport.revision + 1,
    };
    return lastImport;
  }

  async function validateMatchBatch(batchId: string): Promise<MatchBatchResponse | null> {
    return batchId === "mock-batch" ? { ...mockMatchBatch("search", MOCK_JOBS), is_current: true } : null;
  }

  async function handoffToAssistant(sessionId: string, item: JobItem): Promise<TrustedJobHandoffResponse | null> {
    notice.value = `Mock 模式：已模拟绑定可信岗位 ${item.job.title}（不写真实助手上下文）。`;
    return {
      session_id: sessionId,
      job_identity: `${item.job.source}:${item.job.source_job_id}`,
      snapshot_hash: item.snapshot_hash,
      target_prompt_ref: `identity=${item.job.source}:${item.job.source_job_id}`,
      origin: "search",
      source_label: item.source_label,
      stored_count: 1,
      session_job_count: 1,
      is_current: true,
      message: "Mock 合成交接",
    };
  }

  return reactive({
    isMock: true,
    loading,
    matching,
    error,
    notice,
    activeResume,
    searchResult,
    searchJobs,
    loadFavorites,
    toggleFavorite,
    favoriteIdentities: () => new Set(favorites.value),
    matchBatch,
    validateMatchBatch,
    prepareImport,
    extractImport,
    saveLocalDraft,
    confirmImport,
    handoffToAssistant,
    clearFeedback: () => { error.value = ""; notice.value = ""; },
  }) as JobExplorationController;
}
/** 岗位探索真实模式控制器：失败只展示真实错误，不降级到 Mock。 */
import { reactive, ref } from "vue";
import { jobsApi, jobIdentity, JobsApiError } from "../services/jobsApi";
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

function messageOf(error: unknown): string {
  if (error instanceof JobsApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "请求失败，请检查后端服务状态。";
}

export function useRealJobExploration(): JobExplorationController {
  const loading = ref(false);
  const matching = ref(false);
  const error = ref("");
  const notice = ref("");
  const activeResume = ref<ActiveResumeInfo | null>(null);
  const searchResult = ref<JobSearchResponse | null>(null);
  const favorites = ref<Set<string>>(new Set());

  void jobsApi.getActiveResume().then((resume) => {
    activeResume.value = resume;
  }).catch((err: unknown) => {
    error.value = `读取当前生效简历失败：${messageOf(err)}`;
  });

  async function loadFavorites(): Promise<JobItem[]> {
    try {
      const items = await jobsApi.listFavorites();
      favorites.value = new Set(items.map(jobIdentity));
      return items;
    } catch (err: unknown) {
      error.value = `读取收藏失败：${messageOf(err)}`;
      return [];
    }
  }

  async function searchJobs(query: JobQueryState): Promise<JobSearchResponse | null> {
    loading.value = true;
    error.value = "";
    notice.value = "";
    try {
      const result = await jobsApi.search(query);
      searchResult.value = result;
      return result;
    } catch (err: unknown) {
      error.value = `岗位搜索失败：${messageOf(err)}`;
      return null;
    } finally {
      loading.value = false;
    }
  }

  async function toggleFavorite(item: JobItem): Promise<boolean> {
    error.value = "";
    notice.value = "";
    const identity = jobIdentity(item);
    try {
      if (favorites.value.has(identity)) {
        await jobsApi.removeFavorite(identity);
        const next = new Set(favorites.value);
        next.delete(identity);
        favorites.value = next;
        return false;
      }
      const saved = await jobsApi.addFavorite(item);
      const next = new Set(favorites.value);
      next.add(identity);
      favorites.value = next;
      notice.value = saved.source_message || "";
      return true;
    } catch (err: unknown) {
      error.value = `更新收藏失败：${messageOf(err)}`;
      return favorites.value.has(identity);
    }
  }

  async function matchBatch(
    scope: ResultTab,
    items: JobItem[],
    confirmed: boolean,
  ): Promise<MatchBatchResponse | null> {
    matching.value = true;
    error.value = "";
    try {
      return await jobsApi.matchBatch(scope, items, confirmed);
    } catch (err: unknown) {
      error.value = `批量匹配失败：${messageOf(err)}`;
      return null;
    } finally {
      matching.value = false;
    }
  }

  async function prepareImport(payload: {
    raw_text: string; title: string; company: string; origin: string; source_url: string;
  }): Promise<ManualImportRecord | null> {
    try {
      return await jobsApi.prepareImport(payload);
    } catch (err: unknown) {
      error.value = messageOf(err);
      return null;
    }
  }

  async function extractImport(
    recordId: string,
    consented: boolean,
    expectedRevision: number,
  ): Promise<ManualImportRecord | null> {
    try {
      return await jobsApi.extractImport(recordId, consented, expectedRevision);
    } catch (err: unknown) {
      error.value = messageOf(err);
      return null;
    }
  }

  async function saveLocalDraft(
    recordId: string,
    draft: ManualDraftPayload,
    expectedRevision: number,
  ): Promise<ManualImportRecord | null> {
    try {
      return await jobsApi.saveLocalDraft(recordId, draft, expectedRevision);
    } catch (err: unknown) {
      error.value = messageOf(err);
      return null;
    }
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
    try {
      return await jobsApi.confirmImport(payload);
    } catch (err: unknown) {
      error.value = messageOf(err);
      return null;
    }
  }

  async function validateMatchBatch(batchId: string): Promise<MatchBatchResponse | null> {
    try {
      return await jobsApi.getMatchBatch(batchId);
    } catch (err: unknown) {
      error.value = `匹配结果有效性校验失败：${messageOf(err)}`;
      return null;
    }
  }

  async function handoffToAssistant(sessionId: string, item: JobItem): Promise<TrustedJobHandoffResponse | null> {
    try {
      return await jobsApi.trustedHandoff({
        session_id: sessionId,
        job_identity: jobIdentity(item),
        snapshot_hash: item.snapshot_hash,
      });
    } catch (err: unknown) {
      error.value = `建立可信岗位上下文失败：${messageOf(err)}`;
      return null;
    }
  }

  return reactive({
    isMock: false,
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
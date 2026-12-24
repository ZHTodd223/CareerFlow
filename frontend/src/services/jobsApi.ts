/** 岗位探索真实 REST 客户端；请求体只含筛选条件、引用键与严格布尔授权。 */
import type {
  ActiveResumeInfo,
  JobItem,
  JobQueryState,
  JobSearchResponse,
  ManualDraftPayload,
  ManualImportRecord,
  MatchBatchResponse,
  ResultTab,
  TrustedJobHandoffResponse,
} from "../types/jobs";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

export class JobsApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "JobsApiError";
    this.status = status;
    this.code = code;
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}

async function errorFromResponse(response: Response): Promise<JobsApiError> {
  let code = "request_failed";
  let message = `请求失败（HTTP ${response.status}）`;
  try {
    const body = (await response.json()) as { detail?: { code?: string; message?: string } };
    if (body.detail) {
      code = body.detail.code ?? code;
      message = body.detail.message ?? message;
    }
  } catch {
    // 非 JSON 响应保留 HTTP 状态码。
  }
  return new JobsApiError(response.status, code, message);
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  headers.set("Accept", "application/json");
  const response = await fetch(apiUrl(path), { ...init, headers, cache: "no-store" });
  if (!response.ok) {
    throw await errorFromResponse(response);
  }
  return (await response.json()) as T;
}

export const jobsApi = {
  async search(query: JobQueryState): Promise<JobSearchResponse> {
    return requestJson<JobSearchResponse>("/api/jobs/search", {
      method: "POST",
      body: JSON.stringify({
        keyword: query.keyword || null,
        cities: query.cities,
        recruit_types: query.recruit_types,
        sources: query.sources,
        limit: query.limit,
        offset: 0,
      }),
    });
  },
  async getActiveResume(): Promise<ActiveResumeInfo | null> {
    const raw = await requestJson<(Record<string, unknown> & { snapshot?: Record<string, any> }) | null>(
      "/api/resumes/active",
    );
    if (!raw) return null;
    const preferences = (raw.snapshot?.preferences ?? {}) as {
      target_cities?: string[];
      target_roles?: string[];
    };
    return {
      version_id: String(raw.version_id ?? ""),
      version_number: Number(raw.version_number ?? 0),
      confirmed_at: String(raw.confirmed_at ?? ""),
      target_cities: preferences.target_cities ?? [],
      target_roles: preferences.target_roles ?? [],
      skill_count: Number(raw.skill_count ?? 0),
    };
  },
  async listFavorites(): Promise<JobItem[]> {
    return requestJson<JobItem[]>("/api/jobs/favorites?limit=100");
  },
  async listTrustedJobs(): Promise<JobItem[]> {
    return requestJson<JobItem[]>("/api/jobs/trusted?limit=100");
  },
  async addFavorite(item: JobItem): Promise<JobItem> {
    if (!item.trusted || !item.snapshot_hash) {
      throw new JobsApiError(409, "job_trust_required", "历史收藏缺少可信来源记录，请重新搜索或人工核验导入后再收藏/匹配。");
    }
    return requestJson<JobItem>("/api/jobs/favorites", {
      method: "POST",
      body: JSON.stringify({ job_identity: jobIdentity(item), snapshot_hash: item.snapshot_hash }),
    });
  },
  async removeFavorite(identity: string): Promise<void> {
    await requestJson(`/api/favorites/${encodeURIComponent(identity)}`, { method: "DELETE" });
  },
  async matchBatch(scope: ResultTab, items: JobItem[], confirmed: boolean): Promise<MatchBatchResponse> {
    return requestJson<MatchBatchResponse>("/api/jobs/match/batch", {
      method: "POST",
      body: JSON.stringify({
        scope,
        job_refs: items.map((item) => ({
          job_identity: item.job.source + ":" + item.job.source_job_id,
          snapshot_hash: item.snapshot_hash,
        })),
        confirmed,
      }),
    });
  },
  async getMatchBatch(batchId: string): Promise<MatchBatchResponse> {
    return requestJson<MatchBatchResponse>(`/api/jobs/match/${encodeURIComponent(batchId)}`);
  },
  async prepareImport(payload: {
    raw_text: string;
    title: string;
    company: string;
    origin: string;
    source_url: string;
  }): Promise<ManualImportRecord> {
    return requestJson<ManualImportRecord>("/api/jobs/import/draft", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  async extractImport(recordId: string, consented: boolean, expectedRevision: number): Promise<ManualImportRecord> {
    return requestJson<ManualImportRecord>("/api/jobs/import/extract", {
      method: "POST",
      body: JSON.stringify({ record_id: recordId, consented, expected_revision: expectedRevision }),
    });
  },
  async saveLocalDraft(recordId: string, draft: ManualDraftPayload, expectedRevision: number): Promise<ManualImportRecord> {
    return requestJson<ManualImportRecord>("/api/jobs/import/local-draft", {
      method: "POST",
      body: JSON.stringify({ record_id: recordId, draft, expected_revision: expectedRevision }),
    });
  },
  async confirmImport(payload: {
    record_id: string;
    draft: ManualDraftPayload;
    title: string;
    company: string;
    origin: string;
    source_url: string | null;
    acknowledged: boolean;
    expected_revision: number;
  }): Promise<ManualImportRecord> {
    return requestJson<ManualImportRecord>("/api/jobs/import/confirm", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  async trustedHandoff(payload: {
    session_id: string;
    job_identity: string;
    snapshot_hash: string;
  }): Promise<TrustedJobHandoffResponse> {
    return requestJson<TrustedJobHandoffResponse>("/api/jobs/trusted-handoff", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  async getHandoffTarget(sessionId: string): Promise<{ job_identity: string; snapshot_hash: string; is_current: boolean; message: string }> {
    return requestJson(`/api/jobs/trusted-handoff/${encodeURIComponent(sessionId)}`);
  },
};

export const jobIdentity = (item: JobItem): string => `${item.job.source}:${item.job.source_job_id}`;

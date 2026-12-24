/** 投递管理真实 REST 客户端：只提交可信引用、显式用户动作与布尔确认。 */
import type {
  ApplicationAssistantPurpose,
  ApplicationDetail,
  ApplicationHandoffResult,
  ApplicationMaterial,
  ApplicationRecord,
  ApplicationStatus,
  ApplicationWorkspace,
  ApplicationWorkspaceQuery,
  CreateApplicationPayload,
  MaterialConfirmPayload,
  MaterialDraftUpdatePayload,
  MaterialType,
} from "@/types/applications";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

export class ApplicationsApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApplicationsApiError";
    this.status = status;
    this.code = code;
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}

async function errorFromResponse(response: Response): Promise<ApplicationsApiError> {
  let code = `http_${response.status}`;
  let message = `请求失败（HTTP ${response.status}）`;
  try {
    const text = await response.text();
    if (text) {
      const payload = JSON.parse(text) as { detail?: unknown };
      const detail = payload.detail;
      if (detail && typeof detail === "object" && !Array.isArray(detail)) {
        const record = detail as { code?: unknown; message?: unknown };
        if (typeof record.code === "string" && record.code) code = record.code;
        if (typeof record.message === "string" && record.message) message = record.message;
      } else if (Array.isArray(detail)) {
        const messages = detail
          .map((item) =>
            item && typeof item === "object" ? String((item as { msg?: unknown }).msg ?? "") : "",
          )
          .filter(Boolean);
        if (messages.length) message = messages.join("；");
        code = "validation_error";
      }
    }
  } catch {
    // 只展示受控的业务错误文本，不把响应内容当 HTML。
  }
  return new ApplicationsApiError(response.status, code, message);
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(apiUrl(path), {
      cache: "no-store",
      ...init,
      headers: {
        Accept: "application/json",
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        ...(init.headers ?? {}),
      },
    });
  } catch {
    throw new ApplicationsApiError(0, "network_error", "无法连接本地后端服务，请确认 FastAPI 已启动。");
  }
  if (!response.ok) throw await errorFromResponse(response);
  return (await response.json()) as T;
}

export const applicationsApi = {
  async getWorkspace(query: ApplicationWorkspaceQuery): Promise<ApplicationWorkspace> {
    const params = new URLSearchParams();
    if (query.keyword.trim()) params.set("keyword", query.keyword.trim());
    if (query.status !== "all") params.set("status", query.status);
    params.set("sort", query.sort);
    return requestJson<ApplicationWorkspace>(`/api/applications/workspace?${params.toString()}`);
  },

  async createFromTrustedJob(payload: CreateApplicationPayload): Promise<ApplicationRecord> {
    return requestJson<ApplicationRecord>("/api/applications/from-trusted-job", {
      method: "POST",
      body: JSON.stringify({
        job_identity: payload.job_identity,
        snapshot_hash: payload.snapshot_hash,
        note: payload.note,
      }),
    });
  },

  async getDetail(applicationId: string): Promise<ApplicationDetail> {
    return requestJson<ApplicationDetail>(
      `/api/applications/${encodeURIComponent(applicationId)}/detail`,
    );
  },

  async transitionStatus(
    applicationId: string,
    status: ApplicationStatus,
    reason: string,
  ): Promise<ApplicationRecord> {
    return requestJson<ApplicationRecord>(
      `/api/applications/${encodeURIComponent(applicationId)}/status`,
      { method: "PATCH", body: JSON.stringify({ status, reason }) },
    );
  },

  async handoffToAssistant(
    applicationId: string,
    payload: { purpose?: ApplicationAssistantPurpose; session_id?: string } = {},
  ): Promise<ApplicationHandoffResult> {
    return requestJson<ApplicationHandoffResult>(
      `/api/applications/${encodeURIComponent(applicationId)}/assistant-handoff`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  async generateMaterial(payload: {
    session_id: string;
    application_id: string;
    material_type: MaterialType;
    consented: boolean;
    expected_resume_confirmed_at: string;
    expected_job_snapshot_hash: string;
  }): Promise<ApplicationMaterial> {
    return requestJson<ApplicationMaterial>("/api/materials/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async updateMaterialDraft(
    materialId: string,
    payload: MaterialDraftUpdatePayload,
  ): Promise<ApplicationMaterial> {
    return requestJson<ApplicationMaterial>(
      `/api/materials/${encodeURIComponent(materialId)}/draft`,
      { method: "PATCH", body: JSON.stringify(payload) },
    );
  },

  async confirmMaterial(
    materialId: string,
    payload: MaterialConfirmPayload,
  ): Promise<ApplicationMaterial> {
    return requestJson<ApplicationMaterial>(
      `/api/materials/${encodeURIComponent(materialId)}/confirm`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },
}

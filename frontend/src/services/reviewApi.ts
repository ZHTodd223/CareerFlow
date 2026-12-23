/** P6-C7 求职复盘真实 REST 客户端：只提交选择、严格授权、摘要与反馈文本。 */
import type { ApplicationFeedback } from '@/types/applications'
import type {
  FeedbackCreatePayload,
  ReviewOverview,
  ReviewPreparation,
  ReviewRange,
  ReviewRunResponse,
} from '@/types/review'

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

export class ReviewApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ReviewApiError'
    this.status = status
    this.code = code
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`
}

async function errorFromResponse(response: Response): Promise<ReviewApiError> {
  let code = `http_${response.status}`
  let message = `请求失败（HTTP ${response.status}）`
  try {
    const text = await response.text()
    if (text) {
      const payload = JSON.parse(text) as { detail?: unknown }
      const detail = payload.detail
      if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
        const record = detail as { code?: unknown; message?: unknown }
        if (typeof record.code === 'string' && record.code) code = record.code
        if (typeof record.message === 'string' && record.message) message = record.message
      } else if (Array.isArray(detail)) {
        const messages = detail
          .map((item) =>
            item && typeof item === 'object' ? String((item as { msg?: unknown }).msg ?? '') : '',
          )
          .filter(Boolean)
        if (messages.length) message = messages.join('；')
        code = 'validation_error'
      }
    }
  } catch {
    // 只展示受控业务错误文本。
  }
  return new ReviewApiError(response.status, code, message)
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiUrl(path), {
      cache: 'no-store',
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init.headers ?? {}),
      },
    })
  } catch {
    throw new ReviewApiError(0, 'network_error', '无法连接本地后端服务，请确认 FastAPI 已启动。')
  }
  if (!response.ok) throw await errorFromResponse(response)
  return (await response.json()) as T
}

export const reviewApi = {
  async getOverview(range: ReviewRange): Promise<ReviewOverview> {
    const params = new URLSearchParams({ range })
    return requestJson<ReviewOverview>(`/api/review/overview?${params.toString()}`)
  },

  async prepare(applicationIds: string[]): Promise<ReviewPreparation> {
    return requestJson<ReviewPreparation>('/api/review/prepare', {
      method: 'POST',
      body: JSON.stringify({ application_ids: applicationIds }),
    })
  },

  async run(payload: {
    application_ids: string[]
    consented: boolean
    consent_digest: string
  }): Promise<ReviewRunResponse> {
    return requestJson<ReviewRunResponse>('/api/review/run', {
      method: 'POST',
      body: JSON.stringify({
        application_ids: payload.application_ids,
        consented: payload.consented,
        consent_digest: payload.consent_digest,
      }),
    })
  },

  async createFeedback(
    applicationId: string,
    payload: FeedbackCreatePayload,
  ): Promise<ApplicationFeedback> {
    const body: Record<string, unknown> = {
      content: payload.content,
      source: payload.source,
      related_status: payload.related_status,
    }
    if (payload.occurred_at) body.occurred_at = payload.occurred_at
    return requestJson<ApplicationFeedback>(
      `/api/applications/${encodeURIComponent(applicationId)}/feedback`,
      { method: 'POST', body: JSON.stringify(body) },
    )
  },
}

/** P6-C9 系统设置真实 REST 客户端：所有请求带本地设置头，不记录密钥。 */
import type {
  SettingsGroup,
  SettingsModelsResult,
  SettingsOverview,
  SettingsSaveResponse,
  SettingsTestGroup,
  SettingsTestResult,
  SettingsTransport,
} from '@/types/settings'

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')
const SETTINGS_HEADER = 'X-CareerFlow-Settings'

export class SettingsApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'SettingsApiError'
    this.status = status
    this.code = code
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`
}

async function errorFromResponse(response: Response): Promise<SettingsApiError> {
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
        if (messages.length) {
          message = messages.join('；')
          code = 'validation_error'
        }
      }
    }
  } catch {
    // 只显示受控错误文本，不把响应正文注入页面。
  }
  return new SettingsApiError(response.status, code, message)
}

export function settingsErrorMessage(error: unknown): string {
  if (error instanceof SettingsApiError) return error.message
  if (error instanceof Error && error.name === 'SettingsApiError') return error.message
  return '操作失败，请稍后重试。'
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiUrl(path), {
      cache: 'no-store',
      ...init,
      headers: {
        Accept: 'application/json',
        [SETTINGS_HEADER]: '1',
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init.headers ?? {}),
      },
    })
  } catch {
    throw new SettingsApiError(0, 'network_error', '无法连接本地后端服务，请确认 FastAPI 已启动。')
  }
  if (!response.ok) throw await errorFromResponse(response)
  return (await response.json()) as T
}

export const settingsApi: SettingsTransport = {
  indexKnowledge(revision) {
    return requestJson('/api/settings/knowledge/index', {
      method: 'POST',
      body: JSON.stringify({ expected_revision: revision, consented: true }),
    })
  },
  updateRadar(revision) {
    return requestJson('/api/settings/jobradar/update', {
      method: 'POST',
      body: JSON.stringify({ expected_revision: revision }),
    })
  },
  async getOverview(): Promise<SettingsOverview> {
    return requestJson<SettingsOverview>('/api/settings')
  },
  async save(group: SettingsGroup, payload: Record<string, unknown>): Promise<SettingsSaveResponse> {
    return requestJson<SettingsSaveResponse>(`/api/settings/${group}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    })
  },
  async test(group: SettingsTestGroup, payload: Record<string, unknown>): Promise<SettingsTestResult> {
    return requestJson<SettingsTestResult>(`/api/settings/${group}/test`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  async listModels(payload: Record<string, unknown>): Promise<SettingsModelsResult> {
    return requestJson<SettingsModelsResult>('/api/settings/ai/models', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  async checkDatabaseSchema(payload: Record<string, unknown>): Promise<SettingsTestResult> {
    return requestJson<SettingsTestResult>('/api/settings/database/schema', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
}
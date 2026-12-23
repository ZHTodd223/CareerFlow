import type { DashboardOverview } from '@/types/dashboard'

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

export class DashboardApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'DashboardApiError'
    this.status = status
    this.code = code
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`
}

async function errorFromResponse(response: Response): Promise<DashboardApiError> {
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
    // 只显示受控业务错误，不把响应正文作为 HTML 注入。
  }
  return new DashboardApiError(response.status, code, message)
}

export const dashboardApi = {
  async getOverview(month: string, timezone: string): Promise<DashboardOverview> {
    const query = new URLSearchParams({ month, tz: timezone })
    let response: Response
    try {
      response = await fetch(apiUrl(`/api/dashboard/overview?${query.toString()}`), {
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      })
    } catch {
      throw new DashboardApiError(0, 'network_error', '无法连接本地后端服务，请确认 FastAPI 已启动。')
    }
    if (!response.ok) throw await errorFromResponse(response)
    return (await response.json()) as DashboardOverview
  },
}

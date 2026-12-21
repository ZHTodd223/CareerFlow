import type { AssistantConversation, AuthorizationState, PendingAuthorization } from '@/types/assistant'

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

export class AssistantApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'AssistantApiError'
    this.status = status
    this.code = code
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`
}

async function errorFromResponse(response: Response): Promise<AssistantApiError> {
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
          .map((item) => (item && typeof item === 'object' ? String((item as { msg?: unknown }).msg ?? '') : ''))
          .filter(Boolean)
        if (messages.length) message = messages.join('；')
        code = 'validation_error'
      }
    }
  } catch {
    // 保留 HTTP 状态对应的受控错误，不把响应正文当 HTML 注入。
  }
  return new AssistantApiError(response.status, code, message)
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiUrl(path), {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init?.headers ?? {}),
      },
    })
  } catch (error) {
    if ((error as { name?: string } | null)?.name === 'AbortError') throw error
    throw new AssistantApiError(0, 'network_error', '无法连接本地后端服务，请确认 FastAPI 已启动。')
  }
  if (!response.ok) throw await errorFromResponse(response)
  return (await response.json()) as T
}

export interface AssistantEvent {
  type: string
  seq: number
  createdAt: string
  session_id: string
  request_id: string
  message_id: string
  [key: string]: unknown
}

function parseSseFrame(frame: string, onEvent: (event: AssistantEvent) => void): void {
  let eventName = 'message'
  const dataLines: string[] = []
  for (const line of frame.split('\n')) {
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) eventName = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
  }
  if (!dataLines.length) return
  const raw = dataLines.join('\n')
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    throw new AssistantApiError(502, 'invalid_stream_event', '后端返回了无法解析的流事件。')
  }
  if (!data || typeof data !== 'object') {
    throw new AssistantApiError(502, 'invalid_stream_event', '后端返回的流事件格式不正确。')
  }
  const record = data as Record<string, unknown>
  onEvent({
    ...record,
    type: typeof record.type === 'string' ? record.type : eventName,
    seq: typeof record.seq === 'number' ? record.seq : 0,
    createdAt: typeof record.createdAt === 'string' ? record.createdAt : new Date().toISOString(),
    session_id: String(record.session_id ?? ''),
    request_id: String(record.request_id ?? ''),
    message_id: String(record.message_id ?? ''),
  })
}

async function streamAssistantEvents(
  path: string,
  body: Record<string, unknown>,
  signal: AbortSignal,
  onEvent: (event: AssistantEvent) => void,
): Promise<void> {
  let response: Response
  try {
    response = await fetch(apiUrl(path), {
      method: 'POST',
      headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    })
  } catch (error) {
    if ((error as { name?: string } | null)?.name === 'AbortError') throw error
    throw new AssistantApiError(0, 'network_error', '无法连接本地后端服务，或流式连接已断开。')
  }
  if (!response.ok) throw await errorFromResponse(response)
  if (!response.body) {
    throw new AssistantApiError(500, 'stream_unavailable', '当前浏览器不支持读取流式响应。')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      buffer = buffer.replace(/\r\n/g, '\n')
      let boundary = buffer.indexOf('\n\n')
      while (boundary >= 0) {
        const frame = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        if (frame.trim()) parseSseFrame(frame, onEvent)
        boundary = buffer.indexOf('\n\n')
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) parseSseFrame(buffer.replace(/\r\n/g, '\n'), onEvent)
  } finally {
    reader.releaseLock()
  }
}

export function createAssistantRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `req-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export const assistantApi = {
  listSessions: () => requestJson<AssistantConversation[]>('/api/assistant/sessions'),
  createSession: (title = '新对话') =>
    requestJson<AssistantConversation>('/api/assistant/sessions', {
      method: 'POST',
      body: JSON.stringify({ title }),
    }),
  getSession: (sessionId: string) =>
    requestJson<AssistantConversation>(`/api/assistant/sessions/${encodeURIComponent(sessionId)}`),
  renameSession: (sessionId: string, title: string) =>
    requestJson<AssistantConversation>(`/api/assistant/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    }),
  deleteSession: (sessionId: string) =>
    requestJson<{ deleted: boolean }>(`/api/assistant/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    }),
  updateAuthorization: (
    sessionId: string,
    scope: string,
    decision: 'allowed' | 'denied' | 'revoked',
  ) =>
    requestJson<{
      sessionId: string
      authorization: AuthorizationState
      continuationAvailable: boolean
      pendingTurn: PendingAuthorization | null
    }>(`/api/assistant/sessions/${encodeURIComponent(sessionId)}/authorizations/${encodeURIComponent(scope)}`, {
      method: 'PUT',
      body: JSON.stringify({ decision }),
    }),
  cancelRequest: (sessionId: string, requestId: string) =>
    requestJson<{ cancelRequested: boolean; status: string }>(
      `/api/assistant/sessions/${encodeURIComponent(sessionId)}/requests/${encodeURIComponent(requestId)}/cancel`,
      { method: 'POST' },
    ),
  sendMessageStream: (
    sessionId: string,
    prompt: string,
    requestId: string,
    signal: AbortSignal,
    onEvent: (event: AssistantEvent) => void,
  ) =>
    streamAssistantEvents(
      `/api/assistant/sessions/${encodeURIComponent(sessionId)}/messages`,
      { prompt, request_id: requestId },
      signal,
      onEvent,
    ),
  retryMessageStream: (
    sessionId: string,
    messageId: string,
    prompt: string,
    requestId: string,
    signal: AbortSignal,
    onEvent: (event: AssistantEvent) => void,
  ) =>
    streamAssistantEvents(
      `/api/assistant/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/retry`,
      { prompt, request_id: requestId },
      signal,
      onEvent,
    ),
  continueAfterAuthorization: (
    sessionId: string,
    scope: string,
    requestId: string,
    signal: AbortSignal,
    onEvent: (event: AssistantEvent) => void,
  ) =>
    streamAssistantEvents(
      `/api/assistant/sessions/${encodeURIComponent(sessionId)}/authorizations/${encodeURIComponent(scope)}/continue`,
      { request_id: requestId },
      signal,
      onEvent,
    ),
  approvalCandidates: () => requestJson<ApprovalCandidate[]>('/api/approvals/candidates'),
  createApproval: (sessionId: string, applicationId: string, materialId: string) =>
    requestJson<{ created: boolean; session: AssistantConversation; approval: Record<string, unknown> }>(
      `/api/assistant/sessions/${encodeURIComponent(sessionId)}/approvals`,
      { method: 'POST', body: JSON.stringify({ application_id: applicationId, material_id: materialId }) },
    ),
  decideApproval: (taskId: string, decision: 'approved' | 'rejected') =>
    requestJson<Record<string, unknown>>(`/api/approvals/${encodeURIComponent(taskId)}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),
  resumeApproval: (taskId: string) =>
    requestJson<Record<string, unknown>>(`/api/approvals/${encodeURIComponent(taskId)}/resume`, {
      method: 'POST',
    }),
}

export interface ApprovalCandidateMaterial {
  materialId: string
  materialType: string
  materialTypeLabel: string
  version: number
  confirmedAt: string
}

export interface ApprovalCandidate {
  applicationId: string
  jobTitle: string
  company: string
  location: string
  materials: ApprovalCandidateMaterial[]
}
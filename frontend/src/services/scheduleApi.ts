import type {
  AssistantHandoffRequest,
  AssistantHandoffView,
  CourseConfirmResponse,
  CourseDraft,
  CourseDraftUpdateRequest,
  CourseManualDraftRequest,
  FreeSlotResponse,
  FreeSlotsRequest,
  JobMailEvent,
  MailMessageView,
  MailSyncResult,
  PlanningChooseRequest,
  PlanningCreateRequest,
  PlanningDecisionRequest,
  PlanningReplyRequest,
  PlanningTaskView,
  PreparationPlanRequest,
  PreparationPlanView,
  ScheduleCreateRequest,
  ScheduleMutationView,
  ScheduleRemovedResponse,
  ScheduleUpdateRequest,
  ScheduleWorkspaceView,
  WorkspaceRangeRequest,
} from '@/types/schedule'

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

export class ScheduleApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ScheduleApiError'
    this.status = status
    this.code = code
  }
}

function apiUrl(path: string): string {
  return `${API_BASE}${path}`
}

async function errorFromResponse(response: Response): Promise<ScheduleApiError> {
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
    // 只展示受控的业务错误文本，不把响应正文当 HTML 注入。
  }
  return new ScheduleApiError(response.status, code, message)
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  const isForm = typeof FormData !== 'undefined' && init.body instanceof FormData
  try {
    response = await fetch(apiUrl(path), {
      cache: 'no-store',
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init.body && !isForm ? { 'Content-Type': 'application/json' } : {}),
        ...(init.headers ?? {}),
      },
    })
  } catch {
    throw new ScheduleApiError(0, 'network_error', '无法连接本地后端服务，请确认 FastAPI 已启动。')
  }
  if (!response.ok) throw await errorFromResponse(response)
  return (await response.json()) as T
}

function encodeId(value: string): string {
  return encodeURIComponent(value)
}

export const scheduleApi = {
  getWorkspace(range: WorkspaceRangeRequest | null | undefined, tz: string): Promise<ScheduleWorkspaceView> {
    const query = new URLSearchParams({ tz })
    if (range) {
      query.set('start', range.start)
      query.set('end', range.end)
    }
    return requestJson<ScheduleWorkspaceView>(`/api/schedule/workspace?${query.toString()}`)
  },
  createItem(payload: ScheduleCreateRequest) {
    return requestJson<ScheduleMutationView>('/api/schedule/items', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  updateItem(itemId: string, payload: ScheduleUpdateRequest) {
    return requestJson<ScheduleMutationView>(`/api/schedule/items/${encodeId(itemId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    })
  },
  deleteItem(itemId: string, expectedUpdatedAt: string) {
    const query = new URLSearchParams({ expected_updated_at: expectedUpdatedAt })
    return requestJson<ScheduleRemovedResponse>(`/api/schedule/items/${encodeId(itemId)}?${query.toString()}`, {
      method: 'DELETE',
    })
  },
  findFreeSlots(payload: FreeSlotsRequest) {
    return requestJson<FreeSlotResponse>('/api/schedule/free-slots', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  generatePreparationPlan(payload: PreparationPlanRequest) {
    return requestJson<PreparationPlanView>('/api/schedule/preparation-plan', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  courseTemplateUrl(format: 'xlsx' | 'csv'): string {
    return apiUrl(`/api/schedule/course-template?format=${format}`)
  },
  importCourseFile(file: File) {
    const form = new FormData()
    form.append('file', file, file.name)
    return requestJson<CourseDraft>('/api/schedule/course-import/files', { method: 'POST', body: form })
  },
  importCourseScreenshot(file: File, consented: boolean) {
    const form = new FormData()
    form.append('file', file, file.name)
    if (consented === true) form.append('consented', 'true')
    return requestJson<CourseDraft>('/api/schedule/course-import/screenshot', { method: 'POST', body: form })
  },
  createManualDraft(payload: CourseManualDraftRequest) {
    return requestJson<CourseDraft>('/api/schedule/course-import/manual', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  getCourseDraft(draftId: string) {
    return requestJson<CourseDraft>(`/api/schedule/course-import/${encodeId(draftId)}`)
  },
  updateCourseDraft(draftId: string, payload: CourseDraftUpdateRequest) {
    return requestJson<CourseDraft>(`/api/schedule/course-import/${encodeId(draftId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    })
  },
  confirmCourseDraft(draftId: string, expectedRevision: number, acknowledged: boolean) {
    return requestJson<CourseConfirmResponse>(`/api/schedule/course-import/${encodeId(draftId)}/confirm`, {
      method: 'POST',
      body: JSON.stringify({ expected_revision: expectedRevision, acknowledged }),
    })
  },
  cancelCourseDraft(draftId: string, expectedRevision: number) {
    return requestJson<CourseDraft>(`/api/schedule/course-import/${encodeId(draftId)}/cancel`, {
      method: 'POST',
      body: JSON.stringify({ expected_revision: expectedRevision }),
    })
  },
  removeCourseTable(tableId: string, expectedRevision: number, acknowledged: boolean) {
    return requestJson<ScheduleRemovedResponse>(`/api/schedule/course-tables/${encodeId(tableId)}`, {
      method: 'DELETE',
      body: JSON.stringify({ expected_revision: expectedRevision, acknowledged }),
    })
  },
  syncMail() {
    return requestJson<MailSyncResult>('/api/schedule/mail/sync', { method: 'POST' })
  },
  extractMail(message: MailMessageView, consented: boolean) {
    return requestJson<JobMailEvent[]>('/api/schedule/mail/extract', {
      method: 'POST',
      body: JSON.stringify({
        message_id: message.message_id,
        consented,
        account_id: message.account_id,
        mailbox: message.mailbox,
        source_version: message.source_version,
      }),
    })
  },
  listPlanningTasks() {
    return requestJson<PlanningTaskView[]>('/api/schedule/planning/tasks')
  },
  getPlanningTask(taskId: string) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}`)
  },
  createPlanningTask(payload: PlanningCreateRequest) {
    return requestJson<PlanningTaskView>('/api/schedule/planning/tasks/from-event', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  startPlanningTask(taskId: string, confirmed: boolean) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}/start`, {
      method: 'POST',
      body: JSON.stringify({ confirmed }),
    })
  },
  chooseCandidate(taskId: string, payload: PlanningChooseRequest) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}/choose-candidate`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  decideCommunication(taskId: string, payload: PlanningDecisionRequest) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}/communication`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  decideRegistration(taskId: string, payload: PlanningDecisionRequest) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}/registration`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  submitReply(taskId: string, payload: PlanningReplyRequest) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}/reply`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  resumePlanningTask(taskId: string, confirmed: boolean) {
    return requestJson<PlanningTaskView>(`/api/schedule/planning/tasks/${encodeId(taskId)}/resume`, {
      method: 'POST',
      body: JSON.stringify({ confirmed }),
    })
  },
  assistantHandoff(payload: AssistantHandoffRequest) {
    return requestJson<AssistantHandoffView>('/api/schedule/assistant-handoff', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
}

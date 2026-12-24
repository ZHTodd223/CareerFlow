import { ref } from 'vue'
import { scheduleApi, ScheduleApiError } from '@/services/scheduleApi'
import type {
  AssistantHandoffRequest,
  AssistantHandoffView,
  ConfirmationDecision,
  CourseConfirmResponse,
  CourseDraft,
  CourseDraftUpdateRequest,
  CourseManualDraftRequest,
  FreeSlotResponse,
  FreeSlotsRequest,
  MailMessageView,
  MailSyncResult,
  PlanningCreateRequest,
  PlanningTaskView,
  PreparationPlanRequest,
  PreparationPlanView,
  RecruiterReplyType,
  ScheduleCreateRequest,
  ScheduleUpdateRequest,
  ScheduleWorkspaceController,
  ScheduleWorkspaceView,
  TimeRange,
  WorkspaceRangeRequest,
} from '@/types/schedule'

function messageOf(error: unknown): string {
  if (error instanceof ScheduleApiError) return error.message
  if (error instanceof Error && error.message) return error.message
  return '智能日程请求失败，请稍后重试。'
}

function downloadLink(url: string): void {
  if (typeof document === 'undefined') return
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.rel = 'noopener'
  anchor.style.display = 'none'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
}

/** 真实模式：只调用 /api/schedule/*，任何失败只展示真实错误，绝不回退 Mock。 */
export function useRealScheduleWorkspace(timeZone: string): ScheduleWorkspaceController {
  const workspace = ref<ScheduleWorkspaceView | null>(null)
  const loading = ref(false)
  const busyAction = ref<string | null>(null)
  const error = ref('')
  const notice = ref('')
  let loadToken = 0
  let lastRange: WorkspaceRangeRequest | null = null

  async function loadWorkspace(range?: WorkspaceRangeRequest | null): Promise<boolean> {
    const requested = range === undefined ? lastRange : range
    lastRange = requested ?? null
    const token = ++loadToken
    loading.value = true
    error.value = ''
    try {
      const data = await scheduleApi.getWorkspace(requested, timeZone)
      if (token !== loadToken) return false
      workspace.value = data
      return true
    } catch (caught) {
      if (token !== loadToken) return false
      workspace.value = null
      error.value = messageOf(caught)
      return false
    } finally {
      if (token === loadToken) loading.value = false
    }
  }

  async function refreshWorkspace(): Promise<boolean> {
    return loadWorkspace(lastRange)
  }

  async function runAction<T>(name: string, action: () => Promise<T>): Promise<T | null> {
    busyAction.value = name
    error.value = ''
    notice.value = ''
    try {
      return await action()
    } catch (caught) {
      error.value = messageOf(caught)
      return null
    } finally {
      busyAction.value = null
    }
  }

  async function refreshQuietly(): Promise<boolean> {
    const loaded = await loadWorkspace(lastRange)
    return loaded
  }

  async function createItem(payload: ScheduleCreateRequest): Promise<boolean> {
    const result = await runAction('item-create', async () => {
      const saved = await scheduleApi.createItem(payload)
      notice.value =
        saved.conflicts.length > 0
          ? `已新建日程《${saved.item.title}》；后端检测到 ${saved.conflicts.length} 处相关冲突，请查看冲突卡片。`
          : `已新建日程《${saved.item.title}》，后端未检测到冲突。`
      await refreshQuietly()
      return saved
    })
    return Boolean(result)
  }

  async function updateItem(itemId: string, payload: ScheduleUpdateRequest): Promise<boolean> {
    const result = await runAction('item-update', async () => {
      const saved = await scheduleApi.updateItem(itemId, payload)
      notice.value =
        saved.conflicts.length > 0
          ? `日程已更新；后端检测到 ${saved.conflicts.length} 处相关冲突。`
          : '日程已更新，后端未检测到冲突。'
      await refreshQuietly()
      return saved
    })
    return Boolean(result)
  }

  async function deleteItem(itemId: string, expectedUpdatedAt: string): Promise<boolean> {
    const result = await runAction('item-delete', async () => {
      try {
        const removed = await scheduleApi.deleteItem(itemId, expectedUpdatedAt)
        if (!removed.removed) {
          await refreshQuietly()
          throw new Error('日程不存在或已被删除，已刷新工作区。')
        }
        notice.value = '日程已删除，后端已重新计算冲突。'
        await refreshQuietly()
        return true
      } catch (caught) {
        if (caught instanceof ScheduleApiError && caught.status === 409 && caught.code === 'schedule_concurrency_conflict') {
          await refreshQuietly()
          throw new Error('数据已变化：该日程已被其他页面或操作更新，已重新加载工作区，请核对后再决定是否删除。')
        }
        throw caught
      }
    })
    return Boolean(result)
  }

  async function syncMail(): Promise<MailSyncResult | null> {
    busyAction.value = 'mail-sync'
    error.value = ''
    notice.value = ''
    try {
      const result = await scheduleApi.syncMail()
      const loaded = await refreshQuietly()
      if (!loaded) return result
      if (result.status === 'failed' || result.status === 'unavailable') {
        error.value = `邮件同步失败：${result.message || '邮箱服务当前不可用。'}`
      } else if (result.status === 'partial') {
        error.value = `邮件同步部分成功（解析失败/待重试 ${result.parse_failed} 封）：${result.message || '请稍后重试失败邮件。'}`
      } else {
        notice.value = result.message || `只读同步完成：新增 ${result.new_messages} 封邮件。`
      }
      return result
    } catch (caught) {
      error.value = messageOf(caught)
      return null
    } finally {
      busyAction.value = null
    }
  }

  async function extractMail(message: MailMessageView, consented: boolean): Promise<boolean> {
    const result = await runAction('mail-extract', async () => {
      const events = await scheduleApi.extractMail(message, consented)
      notice.value =
        events.length > 0
          ? `已识别 ${events.length} 个招聘事件，请逐项核对原文证据；系统不会自动接受、改期或发送邮件。`
          : '未在该邮件中识别到招聘事件。'
      await refreshQuietly()
      return true
    })
    return Boolean(result)
  }

  async function importCourseFile(file: File): Promise<CourseDraft | null> {
    return runAction('course-import', async () => {
      const draft = await scheduleApi.importCourseFile(file)
      notice.value = `已生成课程导入草稿（${draft.entries.length} 行），尚未写入正式日程；请核对后确认。`
      return draft
    })
  }

  async function importCourseScreenshot(file: File, consented: boolean): Promise<CourseDraft | null> {
    return runAction('course-screenshot', async () => {
      const draft = await scheduleApi.importCourseScreenshot(file, consented)
      notice.value = '已生成截图识别草稿，尚未写入正式日程；请核对识别结果后确认。'
      return draft
    })
  }

  async function createManualDraft(payload: CourseManualDraftRequest): Promise<CourseDraft | null> {
    return runAction('course-manual', async () => {
      const draft = await scheduleApi.createManualDraft(payload)
      notice.value = '已创建手动录入草稿，尚未写入正式日程；请核对后确认。'
      return draft
    })
  }

  async function reloadCourseDraft(draftId: string): Promise<CourseDraft | null> {
    return runAction('course-reload', () => scheduleApi.getCourseDraft(draftId))
  }

  async function saveCourseDraft(draftId: string, payload: CourseDraftUpdateRequest): Promise<CourseDraft | null> {
    return runAction('course-save', async () => {
      const draft = await scheduleApi.updateCourseDraft(draftId, payload)
      notice.value =
        draft.validation_errors.length > 0
          ? `草稿已保存（修订 ${draft.revision}），仍有 ${draft.validation_errors.length} 项校验问题需要修正。`
          : `草稿已保存（修订 ${draft.revision}），可以继续确认。`
      return draft
    })
  }

  async function confirmCourseDraft(draftId: string, expectedRevision: number, acknowledged: boolean): Promise<CourseConfirmResponse | null> {
    const result = await runAction('course-confirm', async () => {
      const response = await scheduleApi.confirmCourseDraft(draftId, expectedRevision, acknowledged)
      notice.value = response.created
        ? `课程表已确认，生成/更新了 ${response.table.schedule_item_count} 个课程日程。`
        : `该草稿此前已确认（修订 ${response.table.revision}），未重复生成课程日程。`
      await refreshQuietly()
      return response
    })
    return result
  }

  async function cancelCourseDraft(draftId: string, expectedRevision: number): Promise<CourseDraft | null> {
    const result = await runAction('course-cancel', async () => {
      const draft = await scheduleApi.cancelCourseDraft(draftId, expectedRevision)
      notice.value = '已取消本次导入草稿，当前生效课程表未改变。'
      await refreshQuietly()
      return draft
    })
    return result
  }

  async function removeCourseTable(tableId: string, expectedRevision: number, acknowledged: boolean): Promise<boolean> {
    const result = await runAction('course-remove', async () => {
      const removed = await scheduleApi.removeCourseTable(tableId, expectedRevision, acknowledged)
      if (!removed.removed) throw new Error('课程表不存在或已被移除，已刷新工作区。')
      notice.value = '已移除课程表及其生成的课程日程。'
      await refreshQuietly()
      return true
    })
    return Boolean(result)
  }

  async function findFreeSlots(payload: FreeSlotsRequest): Promise<FreeSlotResponse | null> {
    return runAction('free-slots', () => scheduleApi.findFreeSlots(payload))
  }

  async function generatePreparationPlan(payload: PreparationPlanRequest): Promise<PreparationPlanView | null> {
    return runAction('preparation-plan', () => scheduleApi.generatePreparationPlan(payload))
  }

  async function createPlanningTask(payload: PlanningCreateRequest): Promise<PlanningTaskView | null> {
    return runAction('planning-create', async () => {
      const task = await scheduleApi.createPlanningTask(payload)
      notice.value = '已创建规划任务，请按当前等待步骤处理。'
      await refreshQuietly()
      return task
    })
  }

  async function getPlanningTask(taskId: string): Promise<PlanningTaskView | null> {
    return runAction('planning-refresh', () => scheduleApi.getPlanningTask(taskId))
  }

  async function runPlanningAction(name: string, action: () => Promise<PlanningTaskView>, message: string): Promise<PlanningTaskView | null> {
    return runAction(name, async () => {
      const task = await action()
      notice.value = message
      await refreshQuietly()
      return task
    })
  }

  async function startPlanningTask(taskId: string, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runPlanningAction('planning-start', () => scheduleApi.startPlanningTask(taskId, confirmed), '已启动规划任务。')
  }

  async function chooseCandidate(taskId: string, planVersion: number, candidateId: string, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runPlanningAction(
      'planning-choose',
      () => scheduleApi.chooseCandidate(taskId, { plan_version: planVersion, candidate_id: candidateId, confirmed }),
      '已提交候选时段选择，请查看工作流下一步。',
    )
  }

  async function decideCommunication(taskId: string, planVersion: number, decision: ConfirmationDecision, acknowledged: boolean): Promise<PlanningTaskView | null> {
    return runPlanningAction(
      'planning-communication',
      () => scheduleApi.decideCommunication(taskId, { plan_version: planVersion, decision, acknowledged }),
      decision === 'approved' ? '已确认模拟改期沟通（不会发送真实邮件）。' : '已拒绝本次模拟改期沟通。',
    )
  }

  async function decideRegistration(taskId: string, planVersion: number, decision: ConfirmationDecision, acknowledged: boolean): Promise<PlanningTaskView | null> {
    return runPlanningAction(
      'planning-registration',
      () => scheduleApi.decideRegistration(taskId, { plan_version: planVersion, decision, acknowledged }),
      decision === 'approved' ? '已提交登记确认，请查看工作流结果。' : '已拒绝登记该时段。',
    )
  }

  async function submitReply(taskId: string, planVersion: number, communicationId: string, replyType: RecruiterReplyType, proposedTime: TimeRange | null, confirmed: boolean): Promise<PlanningTaskView | null> {
    const proposed = replyType === 'propose_new_time' ? proposedTime : null
    return runPlanningAction(
      'planning-reply',
      () => scheduleApi.submitReply(taskId, { plan_version: planVersion, communication_id: communicationId, reply_type: replyType, confirmed, ...(proposed ? { proposed_time: proposed } : {}) }),
      '已记录模拟招聘方回复（仅用于推演，不会接收或发送真实邮件）。',
    )
  }

  async function resumePlanningTask(taskId: string, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runPlanningAction('planning-resume', () => scheduleApi.resumePlanningTask(taskId, confirmed), '已恢复执行中断的规划任务。')
  }

  async function assistantHandoff(payload: AssistantHandoffRequest): Promise<AssistantHandoffView | null> {
    return runAction('assistant-handoff', () => scheduleApi.assistantHandoff(payload))
  }

  function courseTemplateUrl(format: 'xlsx' | 'csv'): string {
    return scheduleApi.courseTemplateUrl(format)
  }

  function downloadCourseTemplate(format: 'xlsx' | 'csv'): void {
    downloadLink(scheduleApi.courseTemplateUrl(format))
  }

  function clearFeedback(): void {
    error.value = ''
    notice.value = ''
  }

  return {
    workspace,
    loading,
    busyAction,
    error,
    notice,
    isMock: false,
    loadWorkspace,
    refreshWorkspace,
    clearFeedback,
    createItem,
    updateItem,
    deleteItem,
    syncMail,
    extractMail,
    importCourseFile,
    importCourseScreenshot,
    createManualDraft,
    reloadCourseDraft,
    saveCourseDraft,
    confirmCourseDraft,
    cancelCourseDraft,
    removeCourseTable,
    findFreeSlots,
    generatePreparationPlan,
    createPlanningTask,
    getPlanningTask,
    startPlanningTask,
    chooseCandidate,
    decideCommunication,
    decideRegistration,
    submitReply,
    resumePlanningTask,
    assistantHandoff,
    courseTemplateUrl,
    downloadCourseTemplate,
  }
}

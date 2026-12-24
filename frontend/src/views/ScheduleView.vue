<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Briefcase,
  CalendarDays,
  CheckCircle2,
  CircleAlert,
  ClipboardList,
  LoaderCircle,
  Plus,
  RefreshCw,
  TriangleAlert,
  Upload,
  X,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import ScheduleCalendar from '@/components/schedule/ScheduleCalendar.vue'
import TransactionCenter from '@/components/schedule/TransactionCenter.vue'
import ScheduleItemFormDialog from '@/components/schedule/ScheduleItemFormDialog.vue'
import ScheduleItemDetailDialog from '@/components/schedule/ScheduleItemDetailDialog.vue'
import CourseImportDialog from '@/components/schedule/CourseImportDialog.vue'
import CourseDraftReview from '@/components/schedule/CourseDraftReview.vue'
import RemoveCourseTableDialog from '@/components/schedule/RemoveCourseTableDialog.vue'
import MailExtractConsentDialog from '@/components/schedule/MailExtractConsentDialog.vue'
import MailEventEvidenceDialog from '@/components/schedule/MailEventEvidenceDialog.vue'
import PlanningCreateDialog from '@/components/schedule/PlanningCreateDialog.vue'
import PlanningTaskDialog from '@/components/schedule/PlanningTaskDialog.vue'
import FreeSlotsDialog from '@/components/schedule/FreeSlotsDialog.vue'
import PreparationPlanDialog from '@/components/schedule/PreparationPlanDialog.vue'
import { useScheduleWorkspace } from '@/composables/useScheduleWorkspace'
import { setPendingAssistantPrompt } from '@/composables/useAssistantHandoff'
import { SCHEDULE_MODE_LABEL } from '@/config/scheduleMode'
import {
  addDaysToKey,
  buildZonedInstant,
  conflictKindLabel,
  conflictsForItem,
  describeConflictDetail,
  formatDateKeyLabel,
  formatMonthLabel,
  formatWeekRangeLabel,
  getBrowserTimeZone,
  instantToZonedInput,
  isoWithOffset,
  monthGridDays,
  pad2,
  shiftMonthFocusKey,
  startOfWeekKey,
  toDateKeyInZone,
  weekDayKeys,
  zonedParts,
} from '@/lib/schedule'
import type {
  AssistantHandoffRequest,
  CourseDraft,
  CourseDraftUpdateRequest,
  CourseManualDraftRequest,
  FreeSlot,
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
  PreparationSuggestion,
  ScheduleItem,
  ScheduleItemFormPayload,
  ScheduleKind,
  ScheduleViewMode,
  WorkspaceRangeRequest,
} from '@/types/schedule'

const router = useRouter()
const route = useRoute()
const timezone = getBrowserTimeZone()
const controller = useScheduleWorkspace()
const {
  workspace,
  loading,
  busyAction,
  error,
  notice,
  isMock,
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
  downloadCourseTemplate,
} = controller

const busy = computed(() => Boolean(busyAction.value))
const activeTimezone = computed(() => workspace.value?.timezone ?? timezone)
const localTodayKey = toDateKeyInZone(new Date().toISOString(), timezone)
const initialDeepLinkDate =
  typeof route.query.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.date)
    ? route.query.date
    : null
const focusKey = ref(initialDeepLinkDate ?? localTodayKey)
const viewMode = ref<ScheduleViewMode>('week')
const calendarRef = ref<InstanceType<typeof ScheduleCalendar> | null>(null)

const todayKey = computed(() => {
  return workspace.value ? toDateKeyInZone(workspace.value.server_time, workspace.value.timezone) : localTodayKey
})
const weekStartKey = computed(() => startOfWeekKey(focusKey.value))
const monthKey = computed(() => focusKey.value.slice(0, 7))
const displayDays = computed(() => {
  return viewMode.value === 'week' ? weekDayKeys(weekStartKey.value) : monthGridDays(focusKey.value)
})
const displayStartIso = computed(() => {
  return isoWithOffset(buildZonedInstant(displayDays.value[0], '00:00', timezone), timezone)
})
const displayEndIso = computed(() => {
  const lastDay = displayDays.value[displayDays.value.length - 1]
  return isoWithOffset(buildZonedInstant(addDaysToKey(lastDay, 1), '00:00', timezone), timezone)
})
const rangeLabel = computed(() => {
  return viewMode.value === 'week' ? formatWeekRangeLabel(weekStartKey.value) : formatMonthLabel(focusKey.value)
})

const rangeReady = computed(() => {
  const current = workspace.value
  if (!current) return false
  return (
    Math.abs(new Date(current.range.start).getTime() - new Date(displayStartIso.value).getTime()) < 1000 &&
    Math.abs(new Date(current.range.end).getTime() - new Date(displayEndIso.value).getTime()) < 1000
  )
})

watch(
  () => [displayStartIso.value, displayEndIso.value] as const,
  ([start, end]) => {
    const request: WorkspaceRangeRequest = { start, end }
    void loadWorkspace(request)
  },
  { immediate: true },
)

function retryLoad(): void {
  void loadWorkspace({ start: displayStartIso.value, end: displayEndIso.value })
}

function goPrev(): void {
  focusKey.value = viewMode.value === 'week' ? addDaysToKey(weekStartKey.value, -7) : shiftMonthFocusKey(focusKey.value, -1)
}

function goNext(): void {
  focusKey.value = viewMode.value === 'week' ? addDaysToKey(weekStartKey.value, 7) : shiftMonthFocusKey(focusKey.value, 1)
}

function goToday(): void {
  focusKey.value = todayKey.value
  void nextTick(() => calendarRef.value?.scrollToMorning())
}

function handleDaySelect(dayKey: string): void {
  focusKey.value = dayKey
  viewMode.value = 'week'
}

/* ------------------------------ 日程表单与详情 ------------------------------ */

interface ItemFormState {
  mode: 'create' | 'edit'
  item: ScheduleItem | null
  kind: ScheduleKind
  startInput: string
  endInput: string
}

const itemForm = ref<ItemFormState | null>(null)
const detailItemId = ref<string | null>(null)

const allKnownItems = computed<ScheduleItem[]>(() => {
  const current = workspace.value
  if (!current) return []
  const seen = new Set<string>()
  const result: ScheduleItem[] = []
  for (const item of [...current.items, ...current.upcoming]) {
    if (seen.has(item.item_id)) continue
    seen.add(item.item_id)
    result.push(item)
  }
  return result
})
const detailItem = computed<ScheduleItem | null>(() => {
  if (!detailItemId.value) return null
  return allKnownItems.value.find((item) => item.item_id === detailItemId.value) ?? null
})
const detailConflicts = computed(() => {
  if (!detailItem.value || !workspace.value) return []
  return conflictsForItem(workspace.value.conflicts, detailItem.value.item_id)
})

function openCreateAt(dayKey: string, startTime: string, kind: ScheduleKind = 'other'): void {
  clearFeedback()
  const start = buildZonedInstant(dayKey, startTime, timezone)
  const nextDayStart = buildZonedInstant(addDaysToKey(dayKey, 1), '00:00', timezone)
  const endMs = Math.min(start.getTime() + 60 * 60000, nextDayStart.getTime())
  itemForm.value = {
    mode: 'create',
    item: null,
    kind,
    startInput: instantToZonedInput(start, timezone),
    endInput: instantToZonedInput(new Date(endMs), timezone),
  }
}

function openCreateAtDefault(): void {
  if (busy.value) return
  const current = workspace.value
  const dayKey = current && !displayDays.value.includes(todayKey.value) ? displayDays.value[0] : todayKey.value
  if (viewMode.value === 'month') {
    openCreateAt(dayKey, '09:00')
    return
  }
  const nowIso = current?.server_time ?? new Date().toISOString()
  const parts = zonedParts(nowIso, timezone)
  if (parts.hour >= 22) {
    openCreateAt(addDaysToKey(dayKey, 1), '09:00')
    return
  }
  const startHour = Math.min(22, Math.max(9, parts.hour + 1))
  openCreateAt(dayKey, `${pad2(startHour)}:00`)
}

function handleSlotClick(payload: { dayKey: string; startTime: string }): void {
  if (busy.value) return
  openCreateAt(payload.dayKey, payload.startTime)
}

function openCreateFromSlot(slot: FreeSlot): void {
  const startMs = new Date(slot.start).getTime()
  const endMs = Math.min(new Date(slot.end).getTime(), startMs + 60 * 60000)
  clearFeedback()
  itemForm.value = {
    mode: 'create',
    item: null,
    kind: 'interview',
    startInput: instantToZonedInput(slot.start, timezone),
    endInput: instantToZonedInput(new Date(endMs), timezone),
  }
}

function closeItemForm(): void {
  if (busy.value) return
  itemForm.value = null
}

async function handleItemSubmit(payload: ScheduleItemFormPayload): Promise<void> {
  const current = itemForm.value
  if (!current || busy.value) return
  if (current.mode === 'create') {
    const ok = await createItem({
      title: payload.title,
      kind: payload.kind,
      flexibility: payload.flexibility,
      start: payload.start,
      end: payload.end,
      location: payload.location,
      note: payload.note,
    })
    if (ok) itemForm.value = null
  } else if (current.item) {
    const ok = await updateItem(current.item.item_id, {
      title: payload.title,
      kind: payload.kind,
      flexibility: payload.flexibility,
      start: payload.start,
      end: payload.end,
      location: payload.location,
      note: payload.note,
      expected_updated_at: current.item.updated_at,
    })
    if (ok) itemForm.value = null
  }
}

function openDetail(item: ScheduleItem): void {
  clearFeedback()
  detailItemId.value = item.item_id
}

function openItemById(itemId: string): void {
  const found = allKnownItems.value.find((item) => item.item_id === itemId)
  if (!found) return
  openDetail(found)
}

function closeDetail(): void {
  if (busy.value) return
  detailItemId.value = null
}

function handleEditFromDetail(item: ScheduleItem): void {
  detailItemId.value = null
  clearFeedback()
  itemForm.value = {
    mode: 'edit',
    item,
    kind: item.kind,
    startInput: instantToZonedInput(item.time_range.start, timezone),
    endInput: instantToZonedInput(item.time_range.end, timezone),
  }
}

async function handleDeleteItem(itemId: string): Promise<void> {
  const target = detailItem.value
  if (!target || target.item_id !== itemId) {
    detailItemId.value = null
    await refreshWorkspace()
    error.value = '日程详情已失效，已重新加载工作区，请重新打开后再操作。'
    return
  }
  const ok = await deleteItem(itemId, target.updated_at)
  if (ok) detailItemId.value = null
}

/* ------------------------------ 课程导入 ------------------------------ */

const courseDialogOpen = ref(false)
const courseDraft = ref<CourseDraft | null>(null)
const courseReviewOpen = ref(false)
const removeTableOpen = ref(false)

function openCourseDialog(): void {
  if (busy.value || !workspace.value) return
  clearFeedback()
  courseDialogOpen.value = true
}

function closeCourseDialog(): void {
  if (busy.value) return
  courseDialogOpen.value = false
}

function openDraftReview(draft: CourseDraft): void {
  courseDraft.value = draft
  courseReviewOpen.value = true
}

async function handleImportFile(file: File): Promise<void> {
  const draft = await importCourseFile(file)
  if (draft) {
    courseDialogOpen.value = false
    openDraftReview(draft)
  }
}

async function handleImportScreenshot(file: File, consented: boolean): Promise<void> {
  if (consented !== true) return
  const draft = await importCourseScreenshot(file, true)
  if (draft) {
    courseDialogOpen.value = false
    openDraftReview(draft)
  }
}

async function handleManualCreate(payload: CourseManualDraftRequest): Promise<void> {
  const draft = await createManualDraft(payload)
  if (draft) {
    courseDialogOpen.value = false
    openDraftReview(draft)
  }
}

function handleDownloadTemplate(format: 'xlsx' | 'csv'): void {
  downloadCourseTemplate(format)
}

function handleRequestRemoveTable(): void {
  if (busy.value || !workspace.value?.course_table) return
  clearFeedback()
  removeTableOpen.value = true
}

function closeRemoveTable(): void {
  if (busy.value) return
  removeTableOpen.value = false
}

async function handleRemoveTable(): Promise<void> {
  const table = workspace.value?.course_table
  if (!table || busy.value) return
  const ok = await removeCourseTable(table.table_id, table.revision, true)
  if (ok) {
    removeTableOpen.value = false
    courseDialogOpen.value = false
  }
}

async function handleSaveDraft(payload: CourseDraftUpdateRequest): Promise<void> {
  const current = courseDraft.value
  if (!current || busy.value) return
  const updated = await saveCourseDraft(current.draft_id, payload)
  if (updated) courseDraft.value = updated
}

async function handleConfirmDraft(): Promise<void> {
  const current = courseDraft.value
  if (!current || busy.value) return
  const result = await confirmCourseDraft(current.draft_id, current.revision, true)
  if (result) {
    courseReviewOpen.value = false
    courseDraft.value = null
  }
}

async function handleCancelDraft(): Promise<void> {
  const current = courseDraft.value
  if (!current || busy.value) return
  const result = await cancelCourseDraft(current.draft_id, current.revision)
  if (result) {
    courseReviewOpen.value = false
    courseDraft.value = null
  }
}

function closeDraftReview(): void {
  if (busy.value) return
  courseReviewOpen.value = false
  courseDraft.value = null
}

/* ------------------------------ 招聘邮件 ------------------------------ */

const lastSyncResult = ref<MailSyncResult | null>(null)
const extractTarget = ref<MailMessageView | null>(null)
const evidenceEventId = ref<string | null>(null)

async function handleSyncMail(): Promise<void> {
  if (busy.value) return
  clearFeedback()
  lastSyncResult.value = await syncMail()
}

function requestExtract(message: MailMessageView): void {
  if (busy.value) return
  clearFeedback()
  extractTarget.value = message
}

function closeExtract(): void {
  if (busy.value) return
  extractTarget.value = null
}

async function handleExtractConfirm(): Promise<void> {
  const target = extractTarget.value
  if (!target || busy.value) return
  const ok = await extractMail(target, true)
  if (ok) extractTarget.value = null
}

function openEvidence(event: JobMailEvent): void {
  clearFeedback()
  evidenceEventId.value = event.event_id
}

const evidenceEvent = computed<JobMailEvent | null>(() => {
  if (!evidenceEventId.value) return null
  return workspace.value?.mail.events.find((event) => event.event_id === evidenceEventId.value) ?? null
})
const evidenceEventState = computed(() => {
  if (!evidenceEvent.value) return null
  return workspace.value?.event_states.find((state) => state.event_id === evidenceEvent.value?.event_id) ?? null
})
const evidenceLinkedTask = computed<PlanningTaskView | null>(() => {
  if (!evidenceEventState.value?.task_id || !workspace.value) return null
  return workspace.value.planning.find((task) => task.task_id === evidenceEventState.value?.task_id) ?? null
})

function closeEvidence(): void {
  evidenceEventId.value = null
}

function handleOpenTaskFromEvidence(task: PlanningTaskView): void {
  evidenceEventId.value = null
  openPlanningTask(task)
}

/* ------------------------------ 规划工作流 ------------------------------ */

const planningEvent = ref<JobMailEvent | null>(null)
const planningTask = ref<PlanningTaskView | null>(null)

function openPlanningCreate(event: JobMailEvent): void {
  if (busy.value) return
  clearFeedback()
  evidenceEventId.value = null
  planningEvent.value = event
}

function closePlanningCreate(): void {
  if (busy.value) return
  planningEvent.value = null
}

async function handlePlanningCreateSubmit(payload: PlanningCreateRequest): Promise<void> {
  if (busy.value) return
  const task = await createPlanningTask(payload)
  if (task) {
    planningEvent.value = null
    planningTask.value = task
  }
}

async function openPlanningTask(task: PlanningTaskView): Promise<void> {
  clearFeedback()
  planningTask.value = task
  const fresh = await getPlanningTask(task.task_id)
  if (fresh && planningTask.value?.task_id === task.task_id) planningTask.value = fresh
}

function closePlanningTask(): void {
  if (busy.value) return
  planningTask.value = null
}

/* ------------------------------ 首页可信 ID 定位 ------------------------------ */

let handledItemDeepLink = ''
let handledPlanningDeepLink = ''
let handledMailDeepLink = ''

function applyDeepLink() {
  const itemId = route.query.item_id
  if (typeof itemId !== 'string' || !itemId) {
    handledItemDeepLink = ''
  } else if (workspace.value && handledItemDeepLink !== itemId) {
    const found = allKnownItems.value.find((item) => item.item_id === itemId)
    if (found) {
      handledItemDeepLink = itemId
      openDetail(found)
    }
  }

  const planningId = route.query.planning_task_id
  if (typeof planningId !== 'string' || !planningId) {
    handledPlanningDeepLink = ''
  } else if (handledPlanningDeepLink !== planningId) {
    handledPlanningDeepLink = planningId
    void getPlanningTask(planningId).then((fresh) => {
      if (fresh && planningTask.value?.task_id !== fresh.task_id) planningTask.value = fresh
    })
  }

  const mailEventId = route.query.mail_event_id
  if (typeof mailEventId !== 'string' || !mailEventId) {
    handledMailDeepLink = ''
  } else if (workspace.value && handledMailDeepLink !== mailEventId) {
    const event = workspace.value.mail.events.find((entry) => entry.event_id === mailEventId)
    if (event) {
      handledMailDeepLink = mailEventId
      openEvidence(event)
    }
  }
}

watch(
  [
    () => route.query.item_id,
    () => route.query.planning_task_id,
    () => route.query.mail_event_id,
    () => workspace.value,
  ],
  applyDeepLink,
  { immediate: true },
)

watch(
  [() => route.query.item_id, () => route.query.date],
  ([itemId, date]) => {
    if (
      typeof itemId === 'string' &&
      itemId &&
      typeof date === 'string' &&
      /^\d{4}-\d{2}-\d{2}$/.test(date) &&
      focusKey.value !== date
    ) {
      focusKey.value = date
    }
  },
)

async function handlePlanningRefresh(): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const fresh = await getPlanningTask(task.task_id)
  if (fresh) planningTask.value = fresh
}

async function handlePlanningChoose(payload: PlanningChooseRequest): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const updated = await chooseCandidate(task.task_id, payload.plan_version, payload.candidate_id, payload.confirmed)
  if (updated) planningTask.value = updated
}

async function handlePlanningCommunication(payload: PlanningDecisionRequest): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const updated = await decideCommunication(task.task_id, payload.plan_version, payload.decision, payload.acknowledged)
  if (updated) planningTask.value = updated
}

async function handlePlanningRegistration(payload: PlanningDecisionRequest): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const updated = await decideRegistration(task.task_id, payload.plan_version, payload.decision, payload.acknowledged)
  if (updated) planningTask.value = updated
}

async function handlePlanningReply(payload: PlanningReplyRequest): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const updated = await submitReply(
    task.task_id,
    payload.plan_version,
    payload.communication_id,
    payload.reply_type,
    payload.proposed_time ?? null,
    payload.confirmed,
  )
  if (updated) planningTask.value = updated
}

async function handlePlanningResume(): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const updated = await resumePlanningTask(task.task_id, true)
  if (updated) planningTask.value = updated
}

async function handlePlanningStart(): Promise<void> {
  const task = planningTask.value
  if (!task || busy.value) return
  const updated = await startPlanningTask(task.task_id, true)
  if (updated) planningTask.value = updated
}

async function handlePlanningHandoff(): Promise<void> {
  const task = planningTask.value
  if (!task) return
  await handoff({ task_id: task.task_id })
}

function handlePlanningOpenItem(itemId: string): void {
  planningTask.value = null
  openItemById(itemId)
}

const registeredItemForPlanning = computed<ScheduleItem | null>(() => {
  const itemId = planningTask.value?.run?.registered_item_id
  if (!itemId) return null
  return allKnownItems.value.find((item) => item.item_id === itemId) ?? null
})

/* ------------------------------ 空闲时间与 AI 交接 ------------------------------ */

const freeSlotsOpen = ref(false)
const freeSlotsResult = ref<FreeSlotResponse | null>(null)

function openFreeSlots(): void {
  if (busy.value) return
  clearFeedback()
  freeSlotsResult.value = null
  freeSlotsOpen.value = true
}

function closeFreeSlots(): void {
  if (busy.value) return
  freeSlotsOpen.value = false
  freeSlotsResult.value = null
}

async function handleFreeSlotSearch(payload: FreeSlotsRequest): Promise<void> {
  if (busy.value) return
  const result = await findFreeSlots(payload)
  if (result) freeSlotsResult.value = result
}

function handleCreateInterviewFromSlot(slot: FreeSlot): void {
  if (busy.value) return
  freeSlotsOpen.value = false
  freeSlotsResult.value = null
  openCreateFromSlot(slot)
}

async function handoff(payload: AssistantHandoffRequest): Promise<void> {
  if (busy.value) return
  clearFeedback()
  const result = await assistantHandoff(payload)
  if (!result) return
  if (result.auto_sent) {
    // 服务端当前始终 auto_sent=false；即使未来变化也绝不自动发送，仅填入输入框。
  }
  setPendingAssistantPrompt(result.prompt)
  await router.push('/assistant')
}

async function handleHandoffItem(itemId: string): Promise<void> {
  await handoff({ item_id: itemId })
}

const prepPlanOpen = ref(false)
const prepPlanTargetId = ref<string | null>(null)
const prepPlanResult = ref<PreparationPlanView | null>(null)

const prepPlanTargets = computed<ScheduleItem[]>(() => {
  const now = Date.now()
  return (workspace.value?.upcoming ?? []).filter(
    (item) => (item.kind === 'interview' || item.kind === 'exam') && new Date(item.time_range.start).getTime() > now,
  )
})

function openPreparationPlan(itemId?: string): void {
  if (busy.value) return
  const target = itemId
    ? prepPlanTargets.value.find((item) => item.item_id === itemId)
    : prepPlanTargets.value[0]
  if (!target) {
    void handoff({
      request: '请根据我的真实日程和即将到来的面试、笔试，生成一份可执行的准备计划，并优先利用真实空闲时间。',
    })
    return
  }
  clearFeedback()
  prepPlanTargetId.value = target.item_id
  prepPlanResult.value = null
  prepPlanOpen.value = true
}

function closePreparationPlan(): void {
  if (busy.value) return
  prepPlanOpen.value = false
  prepPlanTargetId.value = null
  prepPlanResult.value = null
}

async function handlePreparationPlanGenerate(payload: PreparationPlanRequest): Promise<void> {
  if (busy.value) return
  const result = await generatePreparationPlan(payload)
  if (result) prepPlanResult.value = result
}

async function handleCreatePreparationTask(suggestion: PreparationSuggestion): Promise<void> {
  if (busy.value) return
  const target = prepPlanResult.value?.item
  const ok = await createItem({
    title: suggestion.title,
    kind: 'other',
    flexibility: 'fixed',
    start: suggestion.start,
    end: suggestion.end,
    location: '',
    note: '用户确认的准备任务建议' + (target ? '；关联：' + target.title : ''),
  })
  if (ok) {
    prepPlanOpen.value = false
    prepPlanTargetId.value = null
    prepPlanResult.value = null
  }
}

async function handleGeneratePrepPlan(): Promise<void> {
  openPreparationPlan()
}

async function handlePreparationPlanHandoff(itemId: string): Promise<void> {
  prepPlanOpen.value = false
  await handleHandoffItem(itemId)
}

void conflictKindLabel
void describeConflictDetail
</script>

<template>
  <main class="schedule-page" data-testid="schedule-page">
    <div v-if="isMock" class="mock-mode-banner" role="status" data-testid="schedule-mock-banner">
      <span class="mock-pill">{{ SCHEDULE_MODE_LABEL }}</span>
      <span>当前使用合成日程、课程表与邮件数据，所有操作仅保存在本页面内存；不访问真实邮箱或模型，也不会发送任何邮件。</span>
    </div>

    <div class="page-top">
      <div class="page-top-copy">
        <p class="page-top-sub">统一管理课程、面试、笔试与准备任务。</p>
        <p class="page-top-meta">
          <span class="meta-pill">时区 {{ activeTimezone }}</span>
          <span class="meta-pill">按实际分钟排布 · 24 小时时间轴</span>
        </p>
      </div>
      <div class="page-actions" role="group" aria-label="智能日程操作">
        <Button
          variant="outline"
          size="sm"
          class="!h-9 !text-[11.5px]"
          data-testid="schedule-action-import-course"
          :disabled="busy || !workspace || loading"
          @click="openCourseDialog"
        >
          <Upload :size="14" /> 导入课程表
        </Button>
        <Button
          variant="outline"
          size="sm"
          class="!h-9 !text-[11.5px]"
          data-testid="schedule-action-sync-mail"
          :disabled="busy || !workspace || loading"
          @click="handleSyncMail"
        >
          <RefreshCw :size="14" :class="{ 'sched-spin': busyAction === 'mail-sync' }" /> 同步邮件
        </Button>
        <Button
          size="sm"
          class="!h-9 !text-[11.5px]"
          data-testid="schedule-action-create"
          :disabled="busy || !workspace || loading"
          @click="openCreateAtDefault"
        >
          <Plus :size="14" /> 新建日程
        </Button>
      </div>
    </div>

    <div v-if="loading && !workspace" class="surface-card page-state" role="status" data-testid="schedule-loading">
      <LoaderCircle :size="20" class="sched-spin" />
      <span>正在读取智能日程工作区…</span>
    </div>

    <div v-else-if="error && !workspace" class="surface-card page-state is-error" role="alert" data-testid="schedule-load-error">
      <CircleAlert :size="22" />
      <strong>无法读取智能日程工作区</strong>
      <p>{{ error }}</p>
      <Button variant="outline" size="sm" :disabled="loading" @click="retryLoad">
        <RefreshCw :size="13" /> 重试
      </Button>
    </div>

    <template v-else-if="workspace">
      <div v-if="error || notice" class="feedback-stack">
        <div v-if="error" class="feedback-banner is-error" role="alert" data-testid="schedule-error-banner">
          <CircleAlert :size="15" /><span>{{ error }}</span>
          <button type="button" aria-label="关闭错误提示" @click="error = ''"><X :size="13" /></button>
        </div>
        <div v-if="notice" class="feedback-banner is-success" role="status" data-testid="schedule-notice-banner">
          <CheckCircle2 :size="15" /><span>{{ notice }}</span>
          <button type="button" aria-label="关闭成功提示" @click="notice = ''"><X :size="13" /></button>
        </div>
      </div>
      <div v-if="workspace.notices.length" class="feedback-banner is-warning" role="status" data-testid="schedule-truncation-notices">
        <TriangleAlert :size="15" />
        <span>{{ workspace.notices.join('；') }}</span>
      </div>

      <section class="stat-grid" aria-label="日程概览">
        <article class="stat-card surface-card" data-testid="stat-today">
          <span class="stat-icon is-brand"><CalendarDays :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">今日安排</span>
            <strong class="stat-value" data-testid="stat-today-value">{{ workspace.summary.today_count }}</strong>
            <span class="stat-sub">{{ formatDateKeyLabel(todayKey, true) }} · 含课程与个人日程</span>
          </div>
        </article>
        <article class="stat-card surface-card" data-testid="stat-week-interviews">
          <span class="stat-icon is-indigo"><Briefcase :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">本周面试</span>
            <strong class="stat-value" data-testid="stat-week-interviews-value">{{ workspace.summary.week_interview_count }}</strong>
            <span class="stat-sub">当前自然周</span>
          </div>
        </article>
        <article class="stat-card surface-card" data-testid="stat-pending">
          <span class="stat-icon is-amber"><ClipboardList :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">待确认事项</span>
            <strong class="stat-value" data-testid="stat-pending-value">{{ workspace.summary.pending_count }}</strong>
            <span class="stat-sub" data-testid="stat-pending-detail">
              {{ workspace.summary.pending_mail_count }} 条邮件 · {{ workspace.summary.pending_planning_count }} 条规划
              <template v-if="workspace.summary.planning_status_error_count > 0"> · 状态异常 {{ workspace.summary.planning_status_error_count }} 项</template>
            </span>
          </div>
        </article>
        <article class="stat-card surface-card" data-testid="stat-conflicts">
          <span class="stat-icon is-rose"><TriangleAlert :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">时间冲突</span>
            <strong class="stat-value" data-testid="stat-conflicts-value">{{ workspace.summary.conflict_count }}</strong>
            <span class="stat-sub">当前显示范围</span>
          </div>
        </article>
      </section>

      <div class="schedule-grid">
        <ScheduleCalendar
          v-if="rangeReady"
          ref="calendarRef"
          :view-mode="viewMode"
          :days="displayDays"
          :month-key="monthKey"
          :range-label="rangeLabel"
          :today-key="todayKey"
          :timezone="activeTimezone"
          :now-iso="workspace.server_time"
          :items="workspace.items"
          :conflicts="workspace.conflicts"
          @prev="goPrev"
          @next="goNext"
          @today="goToday"
          @update:view-mode="(mode) => (viewMode = mode)"
          @slot-click="handleSlotClick"
          @item-click="openDetail"
          @day-select="handleDaySelect"
        />
        <div v-else class="surface-card calendar-loading" role="status" data-testid="schedule-range-loading">
          <LoaderCircle :size="18" class="sched-spin" />
          <span>正在加载当前范围的日程…</span>
        </div>

        <TransactionCenter
          :workspace="workspace"
          :is-mock="isMock"
          :timezone="activeTimezone"
          :busy-action="busyAction"
          :last-sync-result="lastSyncResult"
          @manage-course="openCourseDialog"
          @sync-mail="handleSyncMail"
          @request-extract="requestExtract"
          @event-click="openEvidence"
          @planning-create="openPlanningCreate"
          @conflict-click="openItemById"
          @planning-click="openPlanningTask"
          @item-click="openDetail"
          @open-free-slots="openFreeSlots"
          @generate-prep-plan="handleGeneratePrepPlan"
        />
      </div>
    </template>

    <ScheduleItemFormDialog
      v-if="itemForm"
      :open="true"
      :mode="itemForm.mode"
      :item="itemForm.item"
      :initial-kind="itemForm.kind"
      :initial-start-input="itemForm.startInput"
      :initial-end-input="itemForm.endInput"
      :timezone="timezone"
      :busy="busy"
      :error="error"
      @close="closeItemForm"
      @submit="handleItemSubmit"
    />

    <ScheduleItemDetailDialog
      v-if="detailItem"
      :key="detailItem.item_id"
      :open="true"
      :item="detailItem"
      :items="allKnownItems"
      :conflicts="detailConflicts"
      :timezone="timezone"
      :busy="busy"
      :error="error"
      @close="closeDetail"
      @edit="handleEditFromDetail"
      @delete="handleDeleteItem"
      @handoff="handleHandoffItem"
      @open-item="openItemById"
    />

    <CourseImportDialog
      v-if="courseDialogOpen && workspace"
      :open="true"
      :busy="busy"
      :error="error"
      :vision="workspace.vision"
      :table="workspace.course_table"
      :timezone="timezone"
      @close="closeCourseDialog"
      @import-file="handleImportFile"
      @import-screenshot="handleImportScreenshot"
      @create-manual="handleManualCreate"
      @download-template="handleDownloadTemplate"
      @request-remove-table="handleRequestRemoveTable"
    />

    <CourseDraftReview
      v-if="courseReviewOpen && courseDraft"
      :open="true"
      :draft="courseDraft"
      :busy="busy"
      :error="error"
      :notice="notice"
      @close="closeDraftReview"
      @save="handleSaveDraft"
      @confirm="handleConfirmDraft"
      @cancel="handleCancelDraft"
    />

    <RemoveCourseTableDialog
      v-if="removeTableOpen && workspace?.course_table"
      :open="true"
      :table="workspace.course_table"
      :busy="busy"
      :error="error"
      @close="closeRemoveTable"
      @confirm="handleRemoveTable"
    />

    <MailExtractConsentDialog
      v-if="extractTarget"
      :open="true"
      :message="extractTarget"
      :timezone="activeTimezone"
      :busy="busy"
      :error="error"
      @close="closeExtract"
      @confirm="handleExtractConfirm"
    />

    <MailEventEvidenceDialog
      v-if="evidenceEvent"
      :open="true"
      :event="evidenceEvent"
      :event-state="evidenceEventState"
      :linked-task="evidenceLinkedTask"
      :timezone="activeTimezone"
      :busy="busy"
      :error="error"
      @close="closeEvidence"
      @create-planning="openPlanningCreate"
      @open-task="handleOpenTaskFromEvidence"
    />

    <PlanningCreateDialog
      v-if="planningEvent"
      :open="true"
      :event="planningEvent"
      :timezone="activeTimezone"
      :busy="busy"
      :error="error"
      @close="closePlanningCreate"
      @submit="handlePlanningCreateSubmit"
    />

    <PlanningTaskDialog
      v-if="planningTask"
      :open="true"
      :task="planningTask"
      :timezone="activeTimezone"
      :busy="busy"
      :error="error"
      :registered-item="registeredItemForPlanning"
      @close="closePlanningTask"
      @refresh="handlePlanningRefresh"
      @start="handlePlanningStart"
      @choose="handlePlanningChoose"
      @communication="handlePlanningCommunication"
      @registration="handlePlanningRegistration"
      @reply="handlePlanningReply"
      @resume="handlePlanningResume"
      @handoff="handlePlanningHandoff"
      @open-item="handlePlanningOpenItem"
    />

    <FreeSlotsDialog
      v-if="freeSlotsOpen"
      :open="true"
      :busy="busy"
      :error="error"
      :timezone="timezone"
      :result="freeSlotsResult"
      @close="closeFreeSlots"
      @search="handleFreeSlotSearch"
      @create-interview="handleCreateInterviewFromSlot"
    />

    <PreparationPlanDialog
      v-if="prepPlanOpen"
      :open="true"
      :targets="prepPlanTargets"
      :initial-target-id="prepPlanTargetId"
      :busy="busy"
      :error="error"
      :timezone="timezone"
      :result="prepPlanResult"
      @close="closePreparationPlan"
      @generate="handlePreparationPlanGenerate"
      @create-task="handleCreatePreparationTask"
      @handoff-ai="handlePreparationPlanHandoff"
    />
  </main>
</template>

<style scoped>
.schedule-page {
  display: grid;
  width: 100%;
  max-width: 1500px;
  margin: 0 auto;
  align-content: start;
  gap: 12px;
  padding: 16px 26px 40px;
}
.mock-mode-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 11px;
  border: 1px solid #d9d1fb;
  border-radius: 10px;
  background: #f5f2ff;
  color: #61578e;
  font-size: 11px;
  line-height: 1.65;
}
.mock-pill {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 999px;
  background: #6366f1;
  color: #ffffff;
  font-size: 9.5px;
  font-weight: 600;
}
.page-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.page-top-copy { min-width: 240px; flex: 1 1 380px; }
.page-top-sub { margin: 0; color: #5e627c; font-size: 12px; line-height: 1.65; }
.page-top-meta { display: flex; flex-wrap: wrap; gap: 5px; margin: 5px 0 0; }
.meta-pill { padding: 1px 7px; border-radius: 999px; background: #eef0f7; color: #6f748e; font-size: 9.5px; line-height: 1.7; }
.page-actions { display: flex; flex: 0 0 auto; flex-wrap: wrap; align-items: center; gap: 7px; }
.page-actions :deep(button) { padding-left: 12px; padding-right: 12px; }

.page-state {
  display: flex;
  min-height: 190px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 9px;
  padding: 24px;
  color: #73778e;
  font-size: 12px;
  text-align: center;
}
.page-state.is-error { color: #a14a4a; }
.page-state p { margin: 0; max-width: 540px; line-height: 1.7; }
.page-state .page-state-hint { color: #8a8ea4; font-size: 10.5px; }
.feedback-stack { display: grid; gap: 7px; }
.feedback-banner {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 11px;
  border: 1px solid #e7e9f2;
  border-radius: 9px;
  font-size: 11.5px;
  line-height: 1.65;
}
.feedback-banner span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.feedback-banner button {
  display: inline-flex;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: inherit;
  opacity: 0.7;
}
.feedback-banner button:hover { background: rgba(0, 0, 0, 0.05); opacity: 1; }
.feedback-banner.is-error { border-color: #f0cdcb; background: #fff5f4; color: #a74646; }
.feedback-banner.is-success { border-color: #cae8d8; background: #f1fbf5; color: #22784d; }
.feedback-banner.is-warning { border-color: #f0d6a8; background: #fff8ec; color: #8a5a15; }

.stat-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.stat-card { display: flex; align-items: center; gap: 10px; min-width: 0; padding: 11px 13px; }
.stat-icon { display: flex; width: 36px; height: 36px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 10px; }
.stat-icon.is-brand { background: #eef0ff; color: #6366f1; }
.stat-icon.is-indigo { background: #e9eaff; color: #5558d6; }
.stat-icon.is-amber { background: #fff2df; color: #b47720; }
.stat-icon.is-rose { background: #fff0ef; color: #b45353; }
.stat-copy { display: grid; min-width: 0; gap: 1px; }
.stat-label { color: #73778e; font-size: 10.5px; line-height: 1.45; }
.stat-value { color: #242438; font-size: 22px; font-weight: 600; line-height: 1.2; letter-spacing: -0.02em; }
.stat-sub { overflow: hidden; color: #8a8ea4; font-size: 9.5px; line-height: 1.5; text-overflow: ellipsis; white-space: nowrap; }

.schedule-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(270px, 25%, 360px);
  align-items: start;
  gap: 12px;
}
.schedule-grid > * { min-width: 0; }
.calendar-loading {
  display: flex;
  min-height: 360px;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: #7e8299;
  font-size: 12px;
}

@media (max-width: 1179px) {
  .schedule-page { padding: 14px 22px 32px; }
}

@media (max-width: 1024px) {
  .schedule-grid { grid-template-columns: minmax(0, 1fr); }
}

@media (max-width: 820px) {
  .stat-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 639px) {
  .schedule-page { padding: 12px 12px 28px; gap: 10px; }
  .page-top { align-items: flex-start; }
  .page-actions { width: 100%; }
  .page-actions :deep(button) { flex: 1 1 auto; min-width: 0; padding-left: 8px; padding-right: 8px; font-size: 11px !important; }
  .stat-grid { gap: 8px; }
  .stat-card { align-items: flex-start; padding: 9px 10px; gap: 7px; }
  .stat-icon { width: 30px; height: 30px; border-radius: 8px; }
  .stat-value { font-size: 19px; }
  .stat-sub { white-space: normal; overflow-wrap: anywhere; }
}
</style>

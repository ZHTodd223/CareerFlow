import { ref } from 'vue'
import {
  addDaysToKey,
  buildZonedInstant,
  formatInstantDate,
  formatInstantTime,
  isoWithOffset,
  isValidTimeZone,
  startOfWeekKey,
  toDateKeyInZone,
  weekdayOfKey,
} from '@/lib/schedule'
import {
  buildMockTemplateBlob,
  buildMockWorkspace,
  createEmptyMockRun,
  createMockScheduleState,
  generateMockCourseItems,
  mockFreeSlots,
  parseMockCourseCsv,
  resolveMockPeriodTimes,
  validWeeksForEntry,
  type MockScheduleState,
} from '@/mocks/schedule'
import type {
  AssistantHandoffRequest,
  AssistantHandoffView,
  CandidateOption,
  ConfirmationDecision,
  CourseConfirmResponse,
  CourseDraft,
  CourseDraftUpdateRequest,
  CourseEntryDraft,
  CourseManualDraftRequest,
  CourseTable,
  FreeSlotResponse,
  FreeSlotsRequest,
  JobMailEvent,
  MailMessageView,
  MailSyncResult,
  PeriodTime,
  PlanningCreateRequest,
  PlanningTaskView,
  PreparationPlanRequest,
  PreparationPlanView,
  RecruiterReplyType,
  ScheduleCreateRequest,
  ScheduleItem,
  ScheduleUpdateRequest,
  ScheduleWorkspaceController,
  ScheduleWorkspaceView,
  TimeRange,
  WorkspaceRangeRequest,
} from '@/types/schedule'

const MAX_COURSE_FILE_BYTES = 5 * 1024 * 1024
const MAX_SCREENSHOT_BYTES = 10 * 1024 * 1024

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function clockText(value: string): string {
  const match = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec((value || '').trim())
  if (!match) return ''
  return `${String(Number(match[1])).padStart(2, '0')}:${match[2]}`
}

function isoOf(dateKey: string, hm: string, timezone: string): string {
  return isoWithOffset(buildZonedInstant(dateKey, hm, timezone), timezone)
}

/** 演示模式：合成状态仅保存在本页面内存，不调用任何真实后端、模型或邮箱。 */
export function useMockScheduleWorkspace(timeZone: string): ScheduleWorkspaceController {
  let state: MockScheduleState = createMockScheduleState(timeZone)
  const workspace = ref<ScheduleWorkspaceView | null>(null)
  const loading = ref(false)
  const busyAction = ref<string | null>(null)
  const error = ref('')
  const notice = ref('')
  let loadToken = 0
  let lastRange: WorkspaceRangeRequest | null = null

  function touchItem(item: ScheduleItem): void {
    item.updated_at = new Date().toISOString()
  }

  function rebuild(range: WorkspaceRangeRequest | null): void {
    workspace.value = buildMockWorkspace(state, range, new Date())
  }

  async function loadWorkspace(range?: WorkspaceRangeRequest | null): Promise<boolean> {
    const requested = range === undefined ? lastRange : range
    lastRange = requested ?? null
    const token = ++loadToken
    loading.value = true
    error.value = ''
    try {
      rebuild(requested)
      return token === loadToken
    } catch (caught) {
      if (token === loadToken) {
        workspace.value = null
        error.value = caught instanceof Error ? caught.message : '演示工作区加载失败。'
      }
      return false
    } finally {
      if (token === loadToken) loading.value = false
    }
  }

  async function refreshWorkspace(): Promise<boolean> {
    return loadWorkspace(lastRange)
  }

  async function runAction<T>(name: string, action: () => Promise<T> | T): Promise<T | null> {
    busyAction.value = name
    error.value = ''
    notice.value = ''
    try {
      return await action()
    } catch (caught) {
      error.value = caught instanceof Error ? caught.message : '演示操作失败，请重试。'
      return null
    } finally {
      busyAction.value = null
    }
  }

  async function createItem(payload: ScheduleCreateRequest): Promise<boolean> {
    const result = await runAction('item-create', async () => {
      if (!payload.title.trim()) throw new Error('请填写日程标题。')
      if (payload.kind === 'course') throw new Error('课程日程请通过课程表导入或手动录入确认后生成。')
      if (new Date(payload.end).getTime() <= new Date(payload.start).getTime()) throw new Error('结束时间必须晚于开始时间。')
      const nowIso = new Date().toISOString()
      const item: ScheduleItem = {
        item_id: `mock-item-${++state.sequence}`,
        title: payload.title.trim(),
        kind: payload.kind,
        flexibility: payload.flexibility,
        time_range: { start: payload.start, end: payload.end },
        location: payload.location,
        note: payload.note,
        linked_application_id: null,
        created_at: nowIso,
        updated_at: nowIso,
      }
      state.items.push(item)
      notice.value = `演示模式：已新建日程《${item.title}》，冲突由合成数据重新计算。`
      rebuild(lastRange)
      return true
    })
    return Boolean(result)
  }

  async function updateItem(itemId: string, payload: ScheduleUpdateRequest): Promise<boolean> {
    const result = await runAction('item-update', async () => {
      const item = state.items.find((candidate) => candidate.item_id === itemId)
      if (!item) throw new Error('日程不存在或已被删除。')
      if (item.kind === 'course') throw new Error('该日程由课程表生成，请通过课程表管理入口修改。')
      if (payload.title !== undefined) item.title = payload.title.trim()
      if (payload.kind !== undefined) {
        if (payload.kind === 'course') throw new Error('不能把普通日程直接改成课程。')
        item.kind = payload.kind
      }
      if (payload.flexibility !== undefined) item.flexibility = payload.flexibility
      if (payload.start !== undefined) item.time_range.start = payload.start
      if (payload.end !== undefined) item.time_range.end = payload.end
      if (payload.location !== undefined) item.location = payload.location
      if (payload.note !== undefined) item.note = payload.note
      if (new Date(item.time_range.end).getTime() <= new Date(item.time_range.start).getTime()) {
        throw new Error('结束时间必须晚于开始时间。')
      }
      touchItem(item)
      notice.value = '演示模式：日程已更新，冲突由合成数据重新计算。'
      rebuild(lastRange)
      return true
    })
    return Boolean(result)
  }

  async function deleteItem(itemId: string, expectedUpdatedAt: string): Promise<boolean> {
    const result = await runAction('item-delete', async () => {
      const index = state.items.findIndex((candidate) => candidate.item_id === itemId)
      if (index === -1) throw new Error('日程不存在或已被删除。')
      if (state.items[index].kind === 'course' || state.courseItemIds.has(itemId)) {
        throw new Error('课程日程由课程表维护，请移除或替换课程表。')
      }
      if (state.items[index].updated_at !== expectedUpdatedAt) {
        rebuild(lastRange)
        throw new Error('数据已变化：该日程已被更新，已重新加载，请核对后再决定是否删除。')
      }
      state.items.splice(index, 1)
      notice.value = '演示模式：日程已删除。'
      rebuild(lastRange)
      return true
    })
    return Boolean(result)
  }

  async function syncMail(): Promise<MailSyncResult | null> {
    busyAction.value = 'mail-sync'
    error.value = ''
    notice.value = ''
    try {
      const now = new Date()
      state.mail.status.last_sync_at = now.toISOString()
      state.mail.status.message_count = state.mail.messages.length
      state.mail.status.status = 'ok'
      state.mail.status.message = '演示模式：只读同步完成（合成数据，未连接真实邮箱）。'
      rebuild(lastRange)
      notice.value = state.mail.status.message
      return {
        status: 'ok',
        mailbox: { account_id: 'mock-account', mailbox: 'INBOX' },
        uid_validity: 1,
        fetched: 0,
        new_messages: 0,
        duplicates: state.mail.messages.length,
        parse_failed: 0,
        cursor_advanced_to: state.mail.messages.length,
        cursor_blocked_by_uid: null,
        rescan_triggered: false,
        message: state.mail.status.message,
      }
    } finally {
      busyAction.value = null
    }
  }

  async function extractMail(target: MailMessageView, consented: boolean): Promise<boolean> {
    const result = await runAction('mail-extract', async () => {
      if (consented !== true) throw new Error('请先明确勾选同意，才会将邮件交给模型识别。')
      if (
        target.account_id !== state.mail.status.account_id ||
        target.mailbox !== state.mail.status.mailbox ||
        target.source_version !== state.mail.status.source_version
      ) {
        throw new Error('当前邮箱账户、文件夹或配置来源已变化，旧请求已失效；请刷新邮件列表后重新选择并授权。')
      }
      const message = state.mail.messages.find((item) => item.message_id === target.message_id)
      if (!message) throw new Error('未找到已同步的邮件，请先同步邮箱。')
      if (message.event_count > 0) {
        notice.value = `该邮件已有 ${message.event_count} 个事件，无需重复识别。`
        return true
      }
      const todayKey = toDateKeyInZone(new Date(), state.timezone)
      const dateKey = addDaysToKey(todayKey, 4)
      const startIso = isoOf(dateKey, '15:00', state.timezone)
      const endIso = isoOf(dateKey, '16:00', state.timezone)
      const event: JobMailEvent = {
        event_id: `mock-event-extracted-${++state.sequence}`,
        mailbox: { account_id: 'mock-account', mailbox: 'INBOX' },
        source_message_id: target.message_id,
        event_index: 0,
        event_type: 'interview',
        status: 'needs_review',
        company: '网易',
        position: '客户端开发工程师（实习）',
        event_time: startIso,
        location: '线上视频面试',
        deadline: null,
        evidence: {
          company: '网易招聘团队',
          position: '客户端开发工程师（实习）',
          event_time: '面试暂定本周五 15:00，具体安排请等待后续通知',
        },
        warnings: ['演示模式：该事件为合成识别结果；邮件未明确时区，请人工核对。', `预约时长按 60 分钟暂存（${formatInstantTime(endIso, state.timezone)} 结束）。`],
        extracted_at: new Date().toISOString(),
      }
      state.mail.events.push(event)
      message.event_count = 1
      notice.value = '演示模式：已用合成事件模拟授权识别，请核对原文证据。'
      rebuild(lastRange)
      return true
    })
    return Boolean(result)
  }

  /* ------------------------------ 课程草稿 ------------------------------ */

  function validateMockDraft(draft: CourseDraft): string[] {
    const errors: string[] = []
    if (!draft.term_name.trim()) errors.push('请填写学期名称。')
    if (!draft.first_week_start) errors.push('请填写第一教学周起始日期。')
    else if (weekdayOfKey(draft.first_week_start) !== 1) errors.push('第一教学周起始日期必须为周一。')
    if (!isValidTimeZone(draft.timezone)) errors.push('时区无效，请使用如 Asia/Shanghai 的时区名称。')
    if (!draft.entries.length) errors.push('课程表至少需要一门课程。')
    const periodMap = new Map<number, { start: string; end: string }>()
    draft.period_times.forEach((item, index) => {
      const start = clockText(item.start_time)
      const end = clockText(item.end_time)
      if (!start || !end) {
        errors.push(`节次时间第 ${index + 1} 项：开始和结束时间都必须为 HH:MM。`)
        return
      }
      if (start >= end) {
        errors.push(`节次时间第 ${index + 1} 项：结束时间必须晚于开始时间。`)
        return
      }
      if (periodMap.has(item.period)) {
        errors.push(`节次时间第 ${index + 1} 项：第 ${item.period} 节重复配置。`)
        return
      }
      periodMap.set(item.period, { start, end })
    })
    draft.entries.forEach((entry, index) => {
      const prefix = `第 ${index + 1} 行`
      const push = (message: string) => errors.push(`${prefix}：${message}`)
      if (!entry.course_name.trim()) push('请填写课程名称。')
      if (entry.weekday === null || entry.weekday < 1 || entry.weekday > 7) push('星期必须是周一至周日之一。')
      const explicitStart = entry.start_time.trim()
      const explicitEnd = entry.end_time.trim()
      let start: string | null = null
      let end: string | null = null
      if (explicitStart || explicitEnd) {
        start = clockText(explicitStart) || null
        end = clockText(explicitEnd) || null
        if (!start || !end) push('上课开始和结束时间必须为 HH:MM。')
      } else if (entry.start_period !== null || entry.end_period !== null) {
        if (entry.start_period === null || entry.end_period === null) {
          push('节次必须同时填写开始节次和结束节次。')
        } else {
          const first = periodMap.get(entry.start_period)
          const last = periodMap.get(entry.end_period)
          if (!first || !last) push('所选节次尚未配置实际时间。')
          else if (entry.start_period > entry.end_period) push('结束节次不能早于开始节次。')
          else {
            start = first.start
            end = last.end
          }
        }
      } else {
        push('请填写上课起止时间，或配置并填写起止节次。')
      }
      if (start && end && start >= end) push('结束时间必须晚于开始时间。')
      const startWeek = entry.start_week
      const endWeek = entry.end_week
      if (startWeek === null || endWeek === null) push('请填写起止教学周。')
      else if (startWeek < 1 || endWeek < 1) push('教学周必须大于等于 1。')
      else if (startWeek > 60 || endWeek > 60) push('教学周不能超过 60。')
      else if (startWeek > endWeek) push('起始周不能晚于结束周。')
      const pattern = entry.week_pattern ?? 'all'
      if (pattern === 'specific' && entry.specific_weeks.length === 0) {
        push('指定周次时必须填写至少一个周次。')
      } else if (
        startWeek !== null &&
        endWeek !== null &&
        startWeek >= 1 &&
        endWeek >= startWeek &&
        endWeek <= 60 &&
        validWeeksForEntry(entry).length === 0
      ) {
        push('所选单双周或指定周次没有实际上课周，请调整周次。')
      }
    })
    return errors
  }

  function storeDraft(base: CourseDraft): CourseDraft {
    base.validation_errors = validateMockDraft(base)
    state.drafts.set(base.draft_id, base)
    return clone(base)
  }

  function createDraftFromParts(parts: {
    source: CourseDraft['source']
    file_name: string
    term_name: string
    first_week_start: string | null
    timezone: string
    period_times: PeriodTime[]
    entries: CourseEntryDraft[]
    parse_messages: string[]
  }): CourseDraft {
    const now = new Date()
    const nowIso = now.toISOString()
    return storeDraft({
      draft_id: `mock-draft-${++state.sequence}`,
      revision: 0,
      status: 'active',
      source: parts.source,
      file_name: parts.file_name,
      term_name: parts.term_name,
      first_week_start: parts.first_week_start,
      timezone: parts.timezone || state.timezone,
      period_times: clone(parts.period_times),
      entries: clone(parts.entries),
      parse_messages: [...parts.parse_messages],
      replace_table_id: state.courseTable?.table_id ?? null,
      base_table_revision: state.courseTable?.revision ?? null,
      confirmed_table_id: null,
      confirmed_table_revision: null,
      created_at: nowIso,
      updated_at: nowIso,
      expires_at: new Date(now.getTime() + 24 * 3600000).toISOString(),
      validation_errors: [],
    })
  }

  function mockSyntheticPeriods(): PeriodTime[] {
    return [
      { period: 1, start_time: '08:00', end_time: '08:45' },
      { period: 2, start_time: '08:55', end_time: '09:40' },
      { period: 3, start_time: '10:00', end_time: '10:45' },
      { period: 4, start_time: '10:55', end_time: '11:40' },
      { period: 5, start_time: '14:00', end_time: '14:45' },
      { period: 6, start_time: '14:55', end_time: '15:40' },
    ]
  }

  function mockSyntheticEntries(prefix: string): CourseEntryDraft[] {
    return [
      {
        entry_id: `${prefix}-1`,
        course_name: '操作系统原理',
        weekday: 2,
        start_time: '08:00',
        end_time: '09:40',
        start_period: null,
        end_period: null,
        location: '主楼 B201',
        start_week: 1,
        end_week: 16,
        week_pattern: 'all',
        specific_weeks: [],
      },
      {
        entry_id: `${prefix}-2`,
        course_name: '概率论与数理统计',
        weekday: 4,
        start_time: '10:00',
        end_time: '11:40',
        start_period: null,
        end_period: null,
        location: '阶梯教室 203',
        start_week: 1,
        end_week: 16,
        week_pattern: 'even',
        specific_weeks: [],
      },
    ]
  }

  async function importCourseFile(file: File): Promise<CourseDraft | null> {
    return runAction('course-import', async () => {
      const lower = file.name.toLowerCase()
      if (!lower.endsWith('.xlsx') && !lower.endsWith('.csv')) {
        throw new Error('仅支持 .xlsx 或 .csv 课程表文件。')
      }
      if (file.size <= 0) throw new Error('文件为空，请重新选择。')
      if (file.size > MAX_COURSE_FILE_BYTES) throw new Error('课程表文件不能超过 5 MB，请精简后导入。')
      const todayKey = toDateKeyInZone(new Date(), state.timezone)
      const termStart = addDaysToKey(startOfWeekKey(todayKey), -7)
      let draft: CourseDraft
      if (lower.endsWith('.csv')) {
        const parsed = parseMockCourseCsv(await file.text(), state.timezone)
        if (!parsed.entries.length) {
          throw new Error(parsed.messages[parsed.messages.length - 1] || '无法从 CSV 中读取课程行。')
        }
        draft = createDraftFromParts({
          source: 'csv',
          file_name: file.name,
          term_name: parsed.term_name,
          first_week_start: parsed.first_week_start,
          timezone: parsed.timezone,
          period_times: parsed.period_times,
          entries: parsed.entries,
          parse_messages: parsed.messages,
        })
      } else {
        draft = createDraftFromParts({
          source: 'xlsx',
          file_name: file.name,
          term_name: '2026 秋季学期（演示 Excel）',
          first_week_start: termStart,
          timezone: 'Asia/Shanghai',
          period_times: mockSyntheticPeriods(),
          entries: mockSyntheticEntries(`mock-xlsx-entry-${state.sequence}`),
          parse_messages: ['演示模式：使用合成课程数据模拟解析 Excel 文件，未读取文件内容。'],
        })
      }
      notice.value = `演示模式：已为《${file.name}》生成课程草稿（${draft.entries.length} 行），尚未写入正式日程。`
      return draft
    })
  }

  async function importCourseScreenshot(file: File, consented: boolean): Promise<CourseDraft | null> {
    return runAction('course-screenshot', async () => {
      const lower = file.name.toLowerCase()
      const mimeOk = ['image/png', 'image/jpeg', 'image/webp'].includes(file.type)
      const extensionOk = ['.png', '.jpg', '.jpeg', '.webp'].some((ext) => lower.endsWith(ext))
      if (!mimeOk && !extensionOk) throw new Error('仅支持 PNG、JPEG 或 WebP 截图。')
      if (file.size <= 0) throw new Error('截图文件为空，请重新上传。')
      if (file.size > MAX_SCREENSHOT_BYTES) throw new Error('截图超过 10 MB 上限，请压缩后重试。')
      if (consented !== true) throw new Error('未获得明确授权，未将课程表截图发送给模型。')
      const todayKey = toDateKeyInZone(new Date(), state.timezone)
      const draft = createDraftFromParts({
        source: 'screenshot',
        file_name: file.name,
        term_name: '2026 秋季学期（演示截图）',
        first_week_start: addDaysToKey(startOfWeekKey(todayKey), -7),
        timezone: 'Asia/Shanghai',
        period_times: mockSyntheticPeriods(),
        entries: mockSyntheticEntries(`mock-shot-entry-${state.sequence}`),
        parse_messages: ['演示模式：使用合成数据模拟截图识别，未调用视觉模型、未发送图片。'],
      })
      notice.value = '演示模式：截图识别草稿已生成，请核对后确认。'
      return draft
    })
  }

  async function createManualDraft(payload: CourseManualDraftRequest): Promise<CourseDraft | null> {
    return runAction('course-manual', async () => {
      const draft = createDraftFromParts({
        source: 'manual',
        file_name: '',
        term_name: payload.term_name,
        first_week_start: payload.first_week_start,
        timezone: payload.timezone,
        period_times: payload.period_times,
        entries: payload.entries,
        parse_messages: ['演示模式：手动录入草稿，尚未写入正式日程。'],
      })
      notice.value = '演示模式：已创建手动录入草稿，请核对后确认。'
      return draft
    })
  }

  async function reloadCourseDraft(draftId: string): Promise<CourseDraft | null> {
    return runAction('course-reload', () => {
      const draft = state.drafts.get(draftId)
      if (!draft) throw new Error('课程导入草稿不存在。')
      draft.validation_errors = validateMockDraft(draft)
      state.drafts.set(draftId, draft)
      return clone(draft)
    })
  }

  async function saveCourseDraft(draftId: string, payload: CourseDraftUpdateRequest): Promise<CourseDraft | null> {
    return runAction('course-save', async () => {
      const draft = state.drafts.get(draftId)
      if (!draft) throw new Error('课程导入草稿不存在。')
      if (draft.status !== 'active') throw new Error('当前草稿状态不可修改，请重新开始导入。')
      if (draft.revision !== payload.expected_revision) throw new Error('草稿已被更新，请刷新后重新核验。')
      draft.term_name = payload.term_name ?? draft.term_name
      draft.first_week_start = payload.first_week_start !== undefined ? payload.first_week_start : draft.first_week_start
      draft.timezone = payload.timezone ?? draft.timezone
      if (payload.period_times !== undefined) draft.period_times = clone(payload.period_times)
      if (payload.entries !== undefined) draft.entries = clone(payload.entries)
      draft.revision += 1
      draft.updated_at = new Date().toISOString()
      draft.validation_errors = validateMockDraft(draft)
      state.drafts.set(draftId, draft)
      notice.value =
        draft.validation_errors.length > 0
          ? `演示草稿已保存（修订 ${draft.revision}），仍有 ${draft.validation_errors.length} 项校验问题。`
          : `演示草稿已保存（修订 ${draft.revision}），可以继续确认。`
      return clone(draft)
    })
  }

  async function confirmCourseDraft(draftId: string, expectedRevision: number, acknowledged: boolean): Promise<CourseConfirmResponse | null> {
    return runAction('course-confirm', async () => {
      if (acknowledged !== true) throw new Error('必须由用户明确确认课程表后才会写入正式日程。')
      const draft = state.drafts.get(draftId)
      if (!draft) throw new Error('课程导入草稿不存在。')
      if (draft.status === 'confirmed') {
        if (draft.revision !== expectedRevision) throw new Error('草稿已确认，确认版本不一致，请刷新后重试。')
        if (!state.courseTable || draft.confirmed_table_id !== state.courseTable.table_id) {
          throw new Error('已确认的课程表已被移除，不能重复恢复。')
        }
        if (draft.confirmed_table_revision !== state.courseTable.revision) {
          throw new Error('该草稿确认的课程表版本已被后续替换，不能重复确认新版本；请刷新查看当前课程表。')
        }
        return { table: clone(state.courseTable), created: false }
      }
      if (draft.status === 'cancelled') throw new Error('已取消的导入不能确认，请重新开始导入。')
      if (draft.revision !== expectedRevision) throw new Error('草稿已被更新，请刷新后重新核验。')
      const errors = validateMockDraft(draft)
      draft.validation_errors = errors
      if (errors.length) throw new Error(`课程表仍有待修正的内容（${errors.slice(0, 3).join('；')}），未写入正式日程。`)
      const firstWeekStart = draft.first_week_start!
      const normalizedEntries: CourseEntryDraft[] = []
      for (const entry of draft.entries) {
        const clocks = resolveMockPeriodTimes(entry, draft.period_times)
        if (!clocks) throw new Error('课程表存在无法解析的上课时间，未写入正式日程。')
        normalizedEntries.push({
          ...clone(entry),
          start_time: clocks.start,
          end_time: clocks.end,
          start_period: null,
          end_period: null,
        })
      }
      const now = new Date()
      const nowIso = now.toISOString()
      const newCourseItems = generateMockCourseItems(normalizedEntries, firstWeekStart, draft.period_times, draft.timezone, nowIso)
      const existing = state.courseTable
      const table: CourseTable = {
        table_id: existing?.table_id ?? `mock-course-table-${++state.sequence}`,
        revision: (existing?.revision ?? 0) + 1,
        term_name: draft.term_name.trim(),
        first_week_start: firstWeekStart,
        timezone: draft.timezone,
        period_times: clone(draft.period_times),
        entries: clone(normalizedEntries),
        schedule_item_count: newCourseItems.length,
        created_at: existing?.created_at ?? nowIso,
        updated_at: nowIso,
      }
      state.items = [...state.items.filter((item) => item.kind !== 'course'), ...newCourseItems]
      state.courseItemIds = new Set(newCourseItems.map((item) => item.item_id))
      state.courseTable = table
      draft.status = 'confirmed'
      draft.confirmed_table_id = table.table_id
      draft.confirmed_table_revision = table.revision
      state.drafts.set(draftId, draft)
      notice.value = `演示模式：课程表已确认，生成了 ${table.schedule_item_count} 个课程日程。`
      rebuild(lastRange)
      return { table: clone(table), created: true }
    })
  }

  async function cancelCourseDraft(draftId: string, expectedRevision: number): Promise<CourseDraft | null> {
    return runAction('course-cancel', async () => {
      const draft = state.drafts.get(draftId)
      if (!draft) throw new Error('课程导入草稿不存在。')
      if (draft.revision !== expectedRevision) throw new Error('草稿已被更新，请刷新后重试。')
      if (draft.status === 'confirmed') throw new Error('已确认的课程表草稿不能取消。')
      draft.status = 'cancelled'
      draft.revision += 1
      draft.updated_at = new Date().toISOString()
      state.drafts.set(draftId, draft)
      notice.value = '演示模式：已取消导入草稿，当前生效课程表未改变。'
      rebuild(lastRange)
      return clone(draft)
    })
  }

  async function removeCourseTable(tableId: string, expectedRevision: number, acknowledged: boolean): Promise<boolean> {
    const result = await runAction('course-remove', async () => {
      if (acknowledged !== true) throw new Error('必须由用户明确确认后才会移除课程表。')
      if (!state.courseTable || state.courseTable.table_id !== tableId) throw new Error('课程表不存在或已被移除。')
      if (state.courseTable.revision !== expectedRevision) throw new Error('课程表已被更新，请刷新后重新确认移除。')
      state.items = state.items.filter((item) => !state.courseItemIds.has(item.item_id))
      state.courseItemIds.clear()
      state.courseTable = null
      notice.value = '演示模式：已移除课程表及其生成的课程日程。'
      rebuild(lastRange)
      return true
    })
    return Boolean(result)
  }

  async function findFreeSlots(payload: FreeSlotsRequest): Promise<FreeSlotResponse | null> {
    return runAction('free-slots', () => {
      if (new Date(payload.end).getTime() <= new Date(payload.start).getTime()) {
        throw new Error('查找窗口的结束时间必须晚于开始时间。')
      }
      return mockFreeSlots(state, payload.start, payload.end, payload.min_minutes, payload.buffer_minutes)
    })
  }
  async function generatePreparationPlan(payload: PreparationPlanRequest): Promise<PreparationPlanView | null> {
    return runAction('preparation-plan', () => {
      const target = state.items.find((item) => item.item_id === payload.item_id)
      if (!target) throw new Error('日程不存在或已被删除。')
      if (target.kind !== 'interview' && target.kind !== 'exam') {
        throw new Error('准备计划仅适用于面试或笔试日程。')
      }
      const startMs = new Date(payload.start).getTime()
      const endMs = new Date(payload.end).getTime()
      if (endMs <= startMs) throw new Error('准备时段结束时间必须晚于开始时间。')
      if (endMs > new Date(target.time_range.start).getTime()) {
        throw new Error('准备时段必须在面试或笔试开始之前结束。')
      }
      if (payload.session_minutes < 15 || payload.session_minutes > 240) {
        throw new Error('单次准备时长必须在 15–240 分钟之间。')
      }
      if (payload.max_sessions < 1 || payload.max_sessions > 6) {
        throw new Error('建议数量必须在 1–6 次之间。')
      }
      const slots = mockFreeSlots(
        state,
        payload.start,
        payload.end,
        payload.session_minutes,
        payload.buffer_minutes,
      ).slots.slice(0, payload.max_sessions)
      const suggestions = slots.map((slot) => {
        const suggestionEnd = new Date(new Date(slot.start).getTime() + payload.session_minutes * 60000)
        return {
          title: ('准备：' + target.title).slice(0, 200),
          kind: 'other' as const,
          start: slot.start,
          end: isoWithOffset(suggestionEnd, state.timezone),
          duration_minutes: payload.session_minutes,
          reason: '演示模式：该时段在合成日程中连续空闲 ' + Math.floor(slot.duration_seconds / 60) + ' 分钟。',
        }
      })
      return {
        item: clone(target),
        window: { start: payload.start, end: payload.end },
        suggestions,
        message: suggestions.length
          ? '根据合成日程生成了 ' + suggestions.length + ' 条准备建议；确认后才会写入。'
          : '所选时段没有足够长的连续空闲时间，请调整条件。',
      }
    })
  }

  /* ------------------------------ 规划工作流（合成状态机） ------------------------------ */

  function findTask(taskId: string): PlanningTaskView | undefined {
    return state.planning.find((task) => task.task_id === taskId)
  }

  function candidateOptions(task: PlanningTaskView, durationMinutes: number, excludeStart = ''): CandidateOption[] {
    const candidates: CandidateOption[] = []
    let rank = 1
    for (const window of task.candidate_windows) {
      const windowStart = new Date(window.start).getTime()
      const windowEnd = new Date(window.end).getTime()
      const durationMs = durationMinutes * 60000
      if (windowEnd - windowStart < durationMs) continue
      const start = windowStart + (candidates.length === 0 ? 0 : Math.min(durationMs, Math.max(0, windowEnd - windowStart - durationMs)))
      if (excludeStart && new Date(start).toISOString() === excludeStart) continue
      const end = start + durationMs
      const busy = state.items.some((item) => new Date(item.time_range.start).getTime() < end && new Date(item.time_range.end).getTime() > start)
      if (busy) continue
      candidates.push({
        candidate_id: `mock-cand-${task.task_id}-${rank}`,
        rank,
        start: isoWithOffset(new Date(start), state.timezone),
        end: isoWithOffset(new Date(end), state.timezone),
        duration_minutes: durationMinutes,
      })
      rank += 1
      if (candidates.length >= 3) break
    }
    return candidates
  }

  function analyzeMockTask(task: PlanningTaskView): void {
    const run = task.run!
    const target = run.target ?? task.target
    run.target = target
    const durationMinutes = Math.max(1, Math.round((new Date(target.time_range.end).getTime() - new Date(target.time_range.start).getTime()) / 60000))
    const targetStart = new Date(target.time_range.start).getTime()
    const targetEnd = new Date(target.time_range.end).getTime()
    const conflicts = state.items.filter((item) => new Date(item.time_range.start).getTime() < targetEnd && new Date(item.time_range.end).getTime() > targetStart)
    if (conflicts.length === 0) {
      run.stage = 'awaiting_input'
      run.decision_outcome = 'no_conflict'
      run.waiting_type = 'registration_confirmation'
      run.registration_slot = { start: target.time_range.start, end: target.time_range.end, duration_minutes: durationMinutes }
      run.registration_source = 'no_conflict'
      run.request = {
        kind: 'registration_confirmation',
        task_id: task.task_id,
        plan_version: run.plan_version,
        title: target.title,
        schedule_kind: target.kind,
        start: target.time_range.start,
        end: target.time_range.end,
        duration_minutes: durationMinutes,
        source: 'no_conflict',
        message: '目标时间可用。确认后将登记为真实日程（演示模式）。',
      }
      run.manual_reasons = []
      return
    }
    const detail = `目标时间与《${conflicts[0].title}》冲突，需要从候选时段中选择。`
    run.conflict_details = [detail]
    const candidates = candidateOptions(task, durationMinutes)
    if (candidates.length === 0) {
      run.stage = 'finished'
      run.decision_outcome = 'manual_required'
      run.waiting_type = null
      run.outcome = 'manual_review'
      run.manual_reasons = ['在候选窗口内没有满足约束的空闲时间，需要人工核对。']
      run.request = null
      return
    }
    run.stage = 'awaiting_input'
    run.decision_outcome = 'candidates_found'
    run.waiting_type = 'candidate_selection'
    run.candidates = candidates
    run.request = {
      kind: 'candidate_selection',
      task_id: task.task_id,
      plan_version: run.plan_version,
      candidates,
      conflict_details: run.conflict_details,
      message: '原定时间存在冲突，请选择一个候选时段。',
    }
  }

  async function createPlanningTask(payload: PlanningCreateRequest): Promise<PlanningTaskView | null> {
    return runAction('planning-create', async () => {
      if (payload.confirmed !== true) throw new Error('必须先由用户核对邮件证据与时间后，才能创建规划任务。')
      const event = state.mail.events.find((item) => item.event_id === payload.event_id)
      if (!event) throw new Error('指定的招聘事件不存在，请重新同步邮件。')
      if (event.event_type !== 'interview' && event.event_type !== 'written_test') {
        throw new Error('只有面试邀请或笔试通知可以进入日程规划。')
      }
      const existing = state.planning.find((task) => task.link?.event_id === payload.event_id)
      if (existing) {
        notice.value = '该招聘事件已有规划任务，已返回现有任务。'
        return clone(existing)
      }
      if (!payload.candidate_windows.length) throw new Error('请至少提供一个候选时间窗口。')
      const taskId = `mock-planning-${event.event_id}`
      const kind = event.event_type === 'interview' ? 'interview' : 'exam'
      const run = createEmptyMockRun(taskId)
      run.plan_version = 1
      const task: PlanningTaskView = {
        task_id: taskId,
        target: { title: payload.title.trim(), kind, time_range: { start: payload.start, end: payload.end } },
        candidate_windows: clone(payload.candidate_windows),
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        link: {
          account_id: event.mailbox.account_id,
          mailbox: event.mailbox.mailbox,
          event_id: event.event_id,
          source_message_id: event.source_message_id,
          event_index: event.event_index,
          event_type: event.event_type,
        },
        run,
        error: '',
      }
      run.target = clone(task.target)
      analyzeMockTask(task)
      state.planning.unshift(task)
      notice.value = '演示模式：已创建合成规划任务，请按当前等待步骤处理。'
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function getPlanningTask(taskId: string): Promise<PlanningTaskView | null> {
    return runAction('planning-refresh', () => {
      const task = findTask(taskId)
      if (!task) throw new Error('规划任务不存在。')
      return clone(task)
    })
  }

  async function startPlanningTask(taskId: string, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runAction('planning-start', () => {
      if (confirmed !== true) throw new Error('必须由用户明确启动规划任务。')
      const task = findTask(taskId)
      if (!task) throw new Error('规划任务不存在。')
      if (!task.run) task.run = createEmptyMockRun(taskId)
      task.run.plan_version = Math.max(1, task.run.plan_version)
      task.run.target = clone(task.target)
      analyzeMockTask(task)
      task.updated_at = new Date().toISOString()
      notice.value = '演示模式：已启动合成规划任务。'
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function chooseCandidate(taskId: string, planVersion: number, candidateId: string, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runAction('planning-choose', () => {
      if (confirmed !== true) throw new Error('必须由用户明确选择候选时段。')
      const task = findTask(taskId)
      if (!task || !task.run) throw new Error('规划任务不存在。')
      const run = task.run
      if (run.waiting_type !== 'candidate_selection' || run.stage !== 'awaiting_input') throw new Error('当前任务不在等待候选选择，不能选择候选时段。')
      if (run.plan_version !== planVersion) throw new Error('方案版本已变化，请刷新任务后再选择。')
      const chosen = run.candidates.find((candidate) => candidate.candidate_id === candidateId)
      if (!chosen) throw new Error('候选时段不属于当前方案版本。')
      run.selected_candidate_id = candidateId
      run.waiting_type = 'communication_confirmation'
      run.request = {
        kind: 'communication_confirmation',
        task_id: task.task_id,
        plan_version: run.plan_version,
        title: task.target.title,
        candidate: clone(chosen),
        simulated: true,
        channel: 'simulated',
        message: '已选择候选时段。此步骤仅记录模拟改期沟通，绝不会发送真实邮件。',
      }
      task.updated_at = new Date().toISOString()
      notice.value = '演示模式：已选择候选时段，请确认模拟改期沟通。'
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function decideCommunication(taskId: string, planVersion: number, decision: ConfirmationDecision, acknowledged: boolean): Promise<PlanningTaskView | null> {
    return runAction('planning-communication', () => {
      if (acknowledged !== true) throw new Error('必须由用户明确确认是否记录模拟沟通。')
      const task = findTask(taskId)
      if (!task || !task.run) throw new Error('规划任务不存在。')
      const run = task.run
      if (run.waiting_type !== 'communication_confirmation' || run.stage !== 'awaiting_input') throw new Error('当前任务不在等待沟通确认。')
      if (run.plan_version !== planVersion) throw new Error('方案版本已变化，请刷新任务后再决定。')
      const request = run.request
      const candidate = request && (request.kind === 'communication_confirmation' || request.kind === 'recruiter_reply') ? request.candidate : null
      if (!candidate) throw new Error('当前方案缺少候选时段，无法记录模拟沟通。')
      if (decision === 'approved') {
        const communicationId = `mock-comm-${task.task_id}-${run.plan_version}`
        run.simulated_communication = {
          communication_id: communicationId,
          task_id: task.task_id,
          plan_version: run.plan_version,
          title: task.target.title,
          candidate: clone(candidate),
          simulated: true,
          channel: 'simulated',
          real_email_sent: false,
          content: `模拟改期沟通（演示模式）：建议将《${task.target.title}》调整至 ${formatInstantDate(candidate.start, state.timezone)} ${formatInstantTime(candidate.start, state.timezone)}。此记录不会发送给任何人。`,
          recorded_at: new Date().toISOString(),
        }
        run.waiting_type = 'recruiter_reply'
        run.request = {
          kind: 'recruiter_reply',
          task_id: task.task_id,
          plan_version: run.plan_version,
          communication_id: communicationId,
          candidate: clone(candidate),
          simulated: true,
          message: '已记录模拟改期沟通。请在下方填写招聘方的模拟回复（不会读取或发送真实邮件）。',
        }
        notice.value = '演示模式：已记录模拟改期沟通（不会发送真实邮件）。'
      } else {
        run.waiting_type = 'candidate_selection'
        run.request = {
          kind: 'candidate_selection',
          task_id: task.task_id,
          plan_version: run.plan_version,
          candidates: clone(run.candidates),
          conflict_details: [...run.conflict_details],
          message: '已拒绝本次模拟改期沟通，请重新选择候选时段。',
        }
        notice.value = '演示模式：已拒绝本次模拟改期沟通。'
      }
      task.updated_at = new Date().toISOString()
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function decideRegistration(taskId: string, planVersion: number, decision: ConfirmationDecision, acknowledged: boolean): Promise<PlanningTaskView | null> {
    return runAction('planning-registration', () => {
      if (acknowledged !== true) throw new Error('必须由用户明确确认后才会登记日程。')
      const task = findTask(taskId)
      if (!task || !task.run) throw new Error('规划任务不存在。')
      const run = task.run
      if (run.waiting_type !== 'registration_confirmation' || run.stage !== 'awaiting_input') throw new Error('当前任务不在等待登记确认。')
      if (run.plan_version !== planVersion) throw new Error('方案版本已变化，请刷新任务后再决定。')
      const slot = run.registration_slot ?? { start: task.target.time_range.start, end: task.target.time_range.end, duration_minutes: 60 }
      if (decision === 'approved') {
        const nowIso = new Date().toISOString()
        const item: ScheduleItem = {
          item_id: `mock-item-plan-${++state.sequence}`,
          title: task.target.title,
          kind: task.target.kind === 'exam' ? 'exam' : 'interview',
          flexibility: 'negotiable',
          time_range: { start: slot.start, end: slot.end },
          location: '',
          note: '演示模式：由规划任务登记生成。',
          linked_application_id: null,
          created_at: nowIso,
          updated_at: nowIso,
        }
        state.items.push(item)
        run.outcome = 'registered'
        run.registered_item_id = item.item_id
        run.registered_at = nowIso
        run.schedule_written = true
        run.registration_recorded = true
        notice.value = '演示模式：已登记为真实日程（合成数据）。'
      } else {
        run.outcome = 'rejected'
        notice.value = '演示模式：已拒绝该登记时段。'
      }
      run.stage = 'finished'
      run.waiting_type = null
      run.request = null
      task.updated_at = new Date().toISOString()
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function submitReply(taskId: string, planVersion: number, communicationId: string, replyType: RecruiterReplyType, proposedTime: TimeRange | null, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runAction('planning-reply', () => {
      if (confirmed !== true) throw new Error('必须由用户明确记录模拟回复；系统不会发送邮件。')
      const task = findTask(taskId)
      if (!task || !task.run) throw new Error('规划任务不存在。')
      const run = task.run
      if (run.waiting_type !== 'recruiter_reply' || run.stage !== 'awaiting_input') {
        throw new Error('当前任务已不在等待招聘方回复，方案版本或沟通记录已变化；请刷新后重新核对。')
      }
      if (run.plan_version !== planVersion || run.simulated_communication?.communication_id !== communicationId) {
        throw new Error('提交的方案版本或模拟沟通记录已过期，不能绑定到当前回复；请刷新后重新核对。')
      }
      const candidate = run.simulated_communication?.candidate
      if (!candidate) throw new Error('当前任务缺少已确认的模拟沟通记录。')
      if (replyType === 'accept') {
        const slot = { start: candidate.start, end: candidate.end, duration_minutes: candidate.duration_minutes }
        run.recruiter_accepted_slot = clone(slot)
        run.registration_slot = clone(slot)
        run.registration_source = 'recruiter_accepted'
        run.waiting_type = 'registration_confirmation'
        run.request = {
          kind: 'registration_confirmation',
          task_id: task.task_id,
          plan_version: run.plan_version,
          title: task.target.title,
          schedule_kind: task.target.kind,
          start: slot.start,
          end: slot.end,
          duration_minutes: slot.duration_minutes,
          source: 'recruiter_accepted',
          message: '招聘方（模拟）已接受该时段，请确认是否登记为真实日程。',
        }
        notice.value = '演示模式：已记录招聘方（模拟）接受该时段。'
      } else {
        run.plan_version += 1
        run.replan_count += 1
        if (replyType === 'propose_new_time') {
          if (!proposedTime) throw new Error('提出新时段时必须填写 proposed_time。')
          run.target = { ...task.target, time_range: clone(proposedTime) }
        }
        run.candidates = []
        analyzeMockTask(task)
        notice.value = '演示模式：已记录模拟回复并重新分析候选时间。'
      }
      task.updated_at = new Date().toISOString()
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function resumePlanningTask(taskId: string, confirmed: boolean): Promise<PlanningTaskView | null> {
    return runAction('planning-resume', () => {
      if (confirmed !== true) throw new Error('必须由用户明确恢复执行中断的工作流。')
      const task = findTask(taskId)
      if (!task || !task.run) throw new Error('规划任务不存在。')
      const run = task.run
      if (run.stage === 'interrupted') {
        run.stage = run.waiting_type ? 'awaiting_input' : 'finished'
        task.error = ''
      }
      notice.value = '演示模式：已恢复执行中断的规划任务。'
      task.updated_at = new Date().toISOString()
      rebuild(lastRange)
      return clone(task)
    })
  }

  async function assistantHandoff(payload: AssistantHandoffRequest): Promise<AssistantHandoffView | null> {
    return runAction('assistant-handoff', () => {
      if (payload.item_id && payload.task_id) throw new Error('请选择一个日程或一条规划任务进行交接。')
      let prompt = ''
      if (payload.item_id) {
        const item = state.items.find((candidate) => candidate.item_id === payload.item_id)
        if (!item) throw new Error('日程不存在或已被删除。')
        const dateLabel = `${Number(item.time_range.start.slice(5, 7))}月${Number(item.time_range.start.slice(8, 10))}日 ${formatInstantTime(item.time_range.start, state.timezone)}`
        prompt = `请查看服务端智能日程中《${item.title}》（${dateLabel}）的冲突与可用时间，必要时先向我申请日程授权，再给出准备建议。不要自动修改日程。`
      } else if (payload.task_id) {
        const task = findTask(payload.task_id)
        if (!task) throw new Error('规划任务不存在。')
        prompt = `请查看服务端智能日程的规划任务《${task.target.title}》，基于真实空闲时间给出准备建议；需要时先向我申请日程授权。不要自动修改日程或发送消息。`
      } else {
        const text = (payload.request ?? '').trim()
        if (!text) throw new Error('请填写规划需求或选择一条日程。')
        prompt = `请基于服务端智能日程，帮我完成以下规划需求：${text} 需要时先向我申请日程授权；不要自动修改日程或发送消息。`
      }
      return { prompt: prompt.slice(0, 300), requires_schedule_authorization: true, auto_sent: false }
    })
  }

  function courseTemplateUrl(_format: 'xlsx' | 'csv'): string {
    return ''
  }

  function downloadCourseTemplate(format: 'xlsx' | 'csv'): void {
    if (typeof document === 'undefined') return
    const blob = buildMockTemplateBlob(format)
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `careerflow-course-template.mock.${format}`
    anchor.rel = 'noopener'
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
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
    isMock: true,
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

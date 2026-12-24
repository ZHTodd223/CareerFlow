/** 智能日程页的纯函数工具：时区换算、周/月网格、重叠列排布与中文展示。 */
import type {
  ConflictResult,
  CourseDraft,
  CourseDraftForm,
  CourseEntryDraft,
  CourseEntryForm,
  CoursePeriodForm,
  PeriodTime,
  PlanningOutcome,
  PlanningStage,
  ScheduleFlexibility,
  ScheduleItem,
  ScheduleKind,
  WaitingType,
  WeekPattern,
} from '@/types/schedule'

export const HOUR_HEIGHT = 54
export const DAY_MINUTES = 24 * 60
export const WEEKDAY_SHORT = ['一', '二', '三', '四', '五', '六', '日']

export const SCHEDULE_KIND_ORDER: ScheduleKind[] = ['course', 'interview', 'exam', 'other', 'personal']

export interface ScheduleKindMeta {
  label: string
  bg: string
  border: string
  accent: string
  text: string
  body: string
}

/** 五类日程颜色：课程浅蓝、面试浅靛蓝、笔试浅橙、准备任务浅绿、个人日程浅灰。 */
export const SCHEDULE_KIND_META: Record<ScheduleKind, ScheduleKindMeta> = {
  course: {
    label: '课程',
    bg: '#EAF4FE',
    border: '#B9D9F6',
    accent: '#3B82C4',
    text: '#1F5E92',
    body: '#F5FAFF',
  },
  interview: {
    label: '面试',
    bg: '#EEF0FF',
    border: '#C5CAF7',
    accent: '#6366F1',
    text: '#454BB5',
    body: '#F6F7FF',
  },
  exam: {
    label: '笔试',
    bg: '#FFF1DF',
    border: '#F3D2A6',
    accent: '#D68A2E',
    text: '#8F5714',
    body: '#FFF9F0',
  },
  other: {
    label: '准备任务',
    bg: '#E8F8EE',
    border: '#B7E2C5',
    accent: '#3E9D68',
    text: '#226F47',
    body: '#F3FCF6',
  },
  personal: {
    label: '个人日程',
    bg: '#F1F2F7',
    border: '#D6D9E5',
    accent: '#7C8299',
    text: '#565C72',
    body: '#FAFAFC',
  },
}

export const FLEXIBILITY_LABELS: Record<ScheduleFlexibility, string> = {
  fixed: '固定',
  negotiable: '可协商',
  preferred: '优先',
}

export const CREATABLE_KINDS: ScheduleKind[] = ['interview', 'exam', 'other', 'personal']

export const WEEK_PATTERN_LABELS: Record<WeekPattern, string> = {
  all: '每周',
  odd: '单周',
  even: '双周',
  specific: '指定周次',
}

export const COURSE_SOURCE_LABELS: Record<string, string> = {
  csv: 'CSV 文件',
  xlsx: 'Excel 文件',
  screenshot: '截图识别',
  manual: '手动录入',
}

export const COURSE_STATUS_LABELS: Record<string, string> = {
  active: '待核验',
  confirmed: '已确认',
  cancelled: '已取消',
}

export const MAIL_EVENT_LABELS: Record<string, string> = {
  interview: '面试邀请',
  written_test: '笔试通知',
  deadline: '截止提醒',
  reschedule: '改期通知',
  cancellation: '取消通知',
  unknown: '未识别类型',
}

export const MAIL_EVENT_STATUS_LABELS: Record<string, string> = {
  extracted: '已识别',
  needs_review: '需人工确认',
  linked: '已关联',
}

export const MAIL_STATUS_LABELS: Record<string, string> = {
  unconfigured: '未配置邮箱',
  ready: '已配置 · 可同步',
  ok: '同步完成',
  partial: '同步部分成功',
  failed: '同步失败',
}

export const MAIL_FETCH_STATUS_LABELS: Record<string, string> = {
  ok: '同步成功',
  empty: '同步成功（无新邮件）',
  partial: '部分成功（有邮件失败）',
  failed: '同步失败',
  unavailable: '邮箱不可用',
}

export const WAITING_TYPE_LABELS: Record<WaitingType, string> = {
  candidate_selection: '待选择候选时段',
  communication_confirmation: '待确认模拟改期沟通',
  recruiter_reply: '等待招聘方模拟回复',
  registration_confirmation: '待确认登记日程',
}

export const PLANNING_STAGE_LABELS: Record<PlanningStage, string> = {
  not_started: '尚未开始',
  awaiting_input: '等待你的决定',
  interrupted: '执行中断',
  finished: '已结束',
}

export const PLANNING_OUTCOME_LABELS: Record<PlanningOutcome, string> = {
  registered: '已登记日程',
  manual_review: '需人工核对',
  rejected: '已拒绝',
  invalid: '方案无效',
}

export const REPLY_TYPE_LABELS: Record<string, string> = {
  accept: '接受候选时段',
  reject: '拒绝候选时段',
  propose_new_time: '提出新时段',
}

export const EVIDENCE_FIELD_LABELS: Record<string, string> = {
  company: '公司',
  position: '岗位',
  event_time: '活动时间',
  location: '地点',
  deadline: '截止时间',
  event_type: '事件类型',
}

/* ------------------------------ 基础工具 ------------------------------ */

export function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

export function newLocalId(prefix = 'local'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID()}`
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function isValidTimeZone(timeZone: string): boolean {
  if (!timeZone) return false
  try {
    new Intl.DateTimeFormat('en-US', { timeZone })
    return true
  } catch {
    return false
  }
}

export function getBrowserTimeZone(): string {
  try {
    const value = Intl.DateTimeFormat().resolvedOptions().timeZone
    if (value && isValidTimeZone(value)) return value
  } catch {
    // fall through
  }
  return 'Asia/Shanghai'
}

export interface ZonedParts {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  second: number
}

const formatterCache = new Map<string, Intl.DateTimeFormat>()

function zoneFormatter(timeZone: string): Intl.DateTimeFormat {
  const cached = formatterCache.get(timeZone)
  if (cached) return cached
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
    numberingSystem: 'latn',
  })
  formatterCache.set(timeZone, formatter)
  return formatter
}

export function zonedParts(instant: string | Date, timeZone: string): ZonedParts {
  const date = typeof instant === 'string' ? new Date(instant) : instant
  const values: Record<string, number> = {}
  for (const part of zoneFormatter(timeZone).formatToParts(date)) {
    if (part.type !== 'literal') values[part.type] = Number(part.value)
  }
  return {
    year: values.year ?? 0,
    month: values.month ?? 1,
    day: values.day ?? 1,
    hour: values.hour ?? 0,
    minute: values.minute ?? 0,
    second: values.second ?? 0,
  }
}

function timeZoneOffsetMinutes(instant: Date, timeZone: string): number {
  const parts = zonedParts(instant, timeZone)
  const asUTC = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second)
  return Math.round((asUTC - Math.floor(instant.getTime() / 1000) * 1000) / 60000)
}

/** 把 YYYY-MM-DD 与 HH:MM 解释为指定时区的墙钟时间，返回真实 UTC 时刻。 */
export function buildZonedInstant(dateKey: string, timeHM: string, timeZone: string): Date {
  const [year, month, day] = dateKey.split('-').map(Number)
  const [hour, minute] = timeHM.split(':').map(Number)
  const guessUTC = Date.UTC(year, month - 1, day, hour || 0, minute || 0, 0)
  let offset = timeZoneOffsetMinutes(new Date(guessUTC), timeZone)
  let timestamp = guessUTC - offset * 60000
  const refined = timeZoneOffsetMinutes(new Date(timestamp), timeZone)
  if (refined !== offset) {
    offset = refined
    timestamp = guessUTC - offset * 60000
  }
  return new Date(timestamp)
}

/** 输出带时区偏移的 ISO 8601 字符串（如 2026-12-22T09:00:00+08:00）。 */
export function isoWithOffset(date: Date, timeZone: string): string {
  const offset = timeZoneOffsetMinutes(date, timeZone)
  const shifted = new Date(date.getTime() + offset * 60000)
  const year = shifted.getUTCFullYear()
  const month = pad2(shifted.getUTCMonth() + 1)
  const day = pad2(shifted.getUTCDate())
  const hour = pad2(shifted.getUTCHours())
  const minute = pad2(shifted.getUTCMinutes())
  const second = pad2(shifted.getUTCSeconds())
  const sign = offset >= 0 ? '+' : '-'
  const abs = Math.abs(offset)
  return `${year}-${month}-${day}T${hour}:${minute}:${second}${sign}${pad2(Math.floor(abs / 60))}:${pad2(abs % 60)}`
}

export function toDateKeyInZone(instant: string | Date, timeZone: string): string {
  const parts = zonedParts(instant, timeZone)
  return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`
}

export function instantToZonedInput(instant: string | Date, timeZone: string): string {
  const parts = zonedParts(instant, timeZone)
  return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}T${pad2(parts.hour)}:${pad2(parts.minute)}`
}

/** datetime-local 值（wall time）转带时区偏移的 ISO。 */
export function zonedInputToIso(value: string, timeZone: string): string {
  const [dateKey, timePart = '00:00'] = value.split('T')
  const [hour = '00', minute = '00'] = timePart.split(':')
  return isoWithOffset(buildZonedInstant(dateKey, `${pad2(Number(hour))}:${pad2(Number(minute))}`, timeZone), timeZone)
}

export function addDaysToKey(dateKey: string, amount: number): string {
  const [year, month, day] = dateKey.split('-').map(Number)
  const date = new Date(Date.UTC(year, month - 1, day + amount))
  return `${date.getUTCFullYear()}-${pad2(date.getUTCMonth() + 1)}-${pad2(date.getUTCDate())}`
}

export function diffDateKeys(left: string, right: string): number {
  const [ly, lm, ld] = left.split('-').map(Number)
  const [ry, rm, rd] = right.split('-').map(Number)
  return Math.round((Date.UTC(ly, lm - 1, ld) - Date.UTC(ry, rm - 1, rd)) / 86400000)
}

export function weekdayOfKey(dateKey: string): number {
  const [year, month, day] = dateKey.split('-').map(Number)
  const dayOfWeek = new Date(Date.UTC(year, month - 1, day)).getUTCDay()
  return dayOfWeek === 0 ? 7 : dayOfWeek
}

export function startOfWeekKey(dateKey: string): string {
  return addDaysToKey(dateKey, 1 - weekdayOfKey(dateKey))
}

export function weekDayKeys(weekStartKey: string): string[] {
  return Array.from({ length: 7 }, (_, index) => addDaysToKey(weekStartKey, index))
}

export function shiftMonthFocusKey(dateKey: string, delta: number): string {
  const [year, month] = dateKey.split('-').map(Number)
  const shifted = new Date(Date.UTC(year, month - 1 + delta, 1))
  return `${shifted.getUTCFullYear()}-${pad2(shifted.getUTCMonth() + 1)}-01`
}

/** 月视图网格（以周一为一周起点，覆盖该月所有日期）。 */
export function monthGridDays(dateKey: string): string[] {
  const [year, month] = dateKey.split('-').map(Number)
  const firstKey = `${year}-${pad2(month)}-01`
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate()
  const lastKey = `${year}-${pad2(month)}-${pad2(lastDay)}`
  const start = startOfWeekKey(firstKey)
  const end = addDaysToKey(startOfWeekKey(lastKey), 6)
  const days: string[] = []
  let cursor = start
  while (diffDateKeys(cursor, end) <= 0) {
    days.push(cursor)
    cursor = addDaysToKey(cursor, 1)
  }
  return days
}

export function formatWeekRangeLabel(weekStartKey: string): string {
  const endKey = addDaysToKey(weekStartKey, 6)
  const [sy, sm, sd] = weekStartKey.split('-').map(Number)
  const [ey, em, ed] = endKey.split('-').map(Number)
  if (sy === ey && sm === em) return `${sy}年${sm}月${sd}日 – ${ed}日`
  if (sy === ey) return `${sy}年${sm}月${sd}日 – ${em}月${ed}日`
  return `${sy}年${sm}月${sd}日 – ${ey}年${em}月${ed}日`
}

export function formatMonthLabel(dateKey: string): string {
  const [year, month] = dateKey.split('-').map(Number)
  return `${year}年${month}月`
}

export function formatDateKeyLabel(dateKey: string, withWeekday = true): string {
  const [, month, day] = dateKey.split('-').map(Number)
  return withWeekday ? `${month}月${day}日 周${WEEKDAY_SHORT[weekdayOfKey(dateKey) - 1]}` : `${month}月${day}日`
}

export function relativeDateKeyLabel(dateKey: string, todayKey: string): string {
  const delta = diffDateKeys(dateKey, todayKey)
  if (delta === 0) return '今天'
  if (delta === 1) return '明天'
  if (delta === 2) return '后天'
  if (delta === -1) return '昨天'
  return formatDateKeyLabel(dateKey, true)
}

export function formatInstantDate(iso: string, timeZone: string): string {
  return formatDateKeyLabel(toDateKeyInZone(iso, timeZone), true)
}

export function formatInstantTime(iso: string, timeZone: string): string {
  const parts = zonedParts(iso, timeZone)
  return `${pad2(parts.hour)}:${pad2(parts.minute)}`
}

export function formatInstant(iso: string, timeZone: string): string {
  return `${formatInstantDate(iso, timeZone)} ${formatInstantTime(iso, timeZone)}`
}

export function formatTimeRange(range: { start: string; end: string }, timeZone: string): string {
  const startKey = toDateKeyInZone(range.start, timeZone)
  const endKey = toDateKeyInZone(range.end, timeZone)
  const startTime = formatInstantTime(range.start, timeZone)
  const endTime = formatInstantTime(range.end, timeZone)
  if (startKey === endKey) return `${formatDateKeyLabel(startKey, true)} ${startTime}–${endTime}`
  return `${formatDateKeyLabel(startKey, true)} ${startTime} – ${formatDateKeyLabel(endKey, true)} ${endTime}`
}

export function formatSeconds(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds))
  if (safe > 0 && safe < 60) return `${safe} 秒`
  const minutes = Math.round(safe / 60)
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? `${hours} 小时 ${rest} 分钟` : `${hours} 小时`
}

export function formatDurationMinutes(minutes: number): string {
  const safe = Math.max(1, Math.round(minutes))
  if (safe < 60) return `${safe} 分钟`
  const hours = Math.floor(safe / 60)
  const rest = safe % 60
  return rest ? `${hours} 小时 ${rest} 分钟` : `${hours} 小时`
}

export function formatUpdatedAt(iso: string, timeZone: string): string {
  return `${formatInstantDate(iso, timeZone)} ${formatInstantTime(iso, timeZone)}`
}

/* ------------------------------ 日历排布 ------------------------------ */

export interface DaySegment {
  item: ScheduleItem
  dayKey: string
  startMinute: number
  endMinute: number
  column: number
  columnCount: number
}

function layoutCluster(cluster: DaySegment[]): void {
  const columnEnds: number[] = []
  for (const segment of cluster) {
    let column = columnEnds.findIndex((end) => end <= segment.startMinute)
    if (column === -1) {
      column = columnEnds.length
      columnEnds.push(segment.endMinute)
    } else {
      columnEnds[column] = segment.endMinute
    }
    segment.column = column
  }
  const total = columnEnds.length
  for (const segment of cluster) segment.columnCount = total
}

function layoutDaySegments(segments: DaySegment[]): DaySegment[] {
  const sorted = [...segments].sort((left, right) => {
    if (left.startMinute !== right.startMinute) return left.startMinute - right.startMinute
    if (left.endMinute !== right.endMinute) return right.endMinute - left.endMinute
    return left.item.item_id.localeCompare(right.item.item_id)
  })
  let cluster: DaySegment[] = []
  let clusterEnd = -1
  const finish = () => {
    if (cluster.length) layoutCluster(cluster)
    cluster = []
    clusterEnd = -1
  }
  for (const segment of sorted) {
    if (cluster.length && segment.startMinute >= clusterEnd) finish()
    cluster.push(segment)
    clusterEnd = Math.max(clusterEnd, segment.endMinute)
  }
  finish()
  return sorted
}

/** 把跨天/跨多日日程按天切分，重叠簇内的列号按确定性规则分配。 */
export function buildDaySegments(
  items: ScheduleItem[],
  dayKeys: string[],
  timeZone: string,
): Record<string, DaySegment[]> {
  const result: Record<string, DaySegment[]> = {}
  for (const dayKey of dayKeys) {
    const dayStart = buildZonedInstant(dayKey, '00:00', timeZone).getTime()
    const dayEnd = buildZonedInstant(addDaysToKey(dayKey, 1), '00:00', timeZone).getTime()
    const segments: DaySegment[] = []
    for (const item of items) {
      const start = new Date(item.time_range.start).getTime()
      const end = new Date(item.time_range.end).getTime()
      if (!Number.isFinite(start) || !Number.isFinite(end)) continue
      if (end <= dayStart || start >= dayEnd) continue
      const startMinute = Math.max(0, (Math.max(start, dayStart) - dayStart) / 60000)
      const endMinute = Math.min(DAY_MINUTES, (Math.min(end, dayEnd) - dayStart) / 60000)
      if (endMinute <= startMinute) continue
      segments.push({
        item,
        dayKey,
        startMinute,
        endMinute,
        column: 0,
        columnCount: 1,
      })
    }
    result[dayKey] = layoutDaySegments(segments)
  }
  return result
}

export function conflictItemIds(conflicts: ConflictResult[]): Set<string> {
  const ids = new Set<string>()
  for (const conflict of conflicts) {
    ids.add(conflict.first_item_id)
    ids.add(conflict.second_item_id)
  }
  return ids
}

export function conflictsForItem(conflicts: ConflictResult[], itemId: string): ConflictResult[] {
  return conflicts.filter((conflict) => conflict.first_item_id === itemId || conflict.second_item_id === itemId)
}

export function describeConflictDetail(conflict: ConflictResult): string {
  if (conflict.kind === 'overlap') {
    return `时间重叠 ${formatSeconds(conflict.overlap_seconds)}`
  }
  return `间隔 ${formatSeconds(conflict.gap_seconds)}，要求 ${formatSeconds(conflict.required_buffer_seconds)} 缓冲（不足 ${formatSeconds(conflict.buffer_shortfall_seconds)}）`
}

export function conflictKindLabel(conflict: ConflictResult): string {
  return conflict.kind === 'overlap' ? '时间重叠' : '缓冲不足'
}

/* ------------------------------ 时间输入归一化 ------------------------------ */

/** 把后端 HH:MM:SS / HH:MM 转为 <input type=time> 可显示的 HH:MM；非法原文返回空串。 */
export function timeInputValue(raw: string): string {
  const match = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec((raw || '').trim())
  if (!match) return ''
  const hour = Number(match[1])
  const minute = Number(match[2])
  if (hour > 23 || minute > 59) return ''
  return `${pad2(hour)}:${pad2(minute)}`
}

/** 提交给后端的 HH:MM；无法解析的原文保留，让后端校验给出可读错误。 */
export function normalizeClockForSubmit(raw: string): string {
  return timeInputValue(raw) || (raw || '').trim()
}

export function parseOptionalInt(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? Math.trunc(value) : null
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? Math.trunc(parsed) : null
  }
  return null
}

export function parseWeeksText(text: string): number[] {
  const unique = new Set<number>()
  for (const token of text.split(/[，,、;；\s]+/)) {
    if (!token) continue
    const value = Number(token)
    if (Number.isInteger(value) && value >= 1) unique.add(value)
  }
  return [...unique].sort((a, b) => a - b)
}

/* ------------------------------ 课程草稿表单 ------------------------------ */

export function createEmptyCourseEntry(): CourseEntryForm {
  return {
    entry_id: newLocalId('entry'),
    course_name: '',
    weekday: '',
    start_time: '',
    end_time: '',
    start_period: '',
    end_period: '',
    location: '',
    start_week: '',
    end_week: '',
    week_pattern: 'all',
    specific_weeks_text: '',
  }
}

export function createEmptyCourseDraftForm(timezone = 'Asia/Shanghai'): CourseDraftForm {
  return {
    term_name: '',
    first_week_start: '',
    timezone,
    period_times: [],
    entries: [createEmptyCourseEntry()],
  }
}

function numberToText(value: number | null | undefined): string {
  return value === null || value === undefined ? '' : String(value)
}

export function courseDraftToForm(draft: CourseDraft): CourseDraftForm {
  return {
    term_name: draft.term_name,
    first_week_start: draft.first_week_start ?? '',
    timezone: draft.timezone,
    period_times: draft.period_times.map((item) => ({
      period: numberToText(item.period),
      start_time: item.start_time,
      end_time: item.end_time,
    })),
    entries: draft.entries.map((entry) => ({
      entry_id: entry.entry_id,
      course_name: entry.course_name,
      weekday: numberToText(entry.weekday),
      start_time: entry.start_time,
      end_time: entry.end_time,
      start_period: numberToText(entry.start_period),
      end_period: numberToText(entry.end_period),
      location: entry.location,
      start_week: numberToText(entry.start_week),
      end_week: numberToText(entry.end_week),
      week_pattern: entry.week_pattern ?? 'all',
      specific_weeks_text: entry.specific_weeks.join(', '),
    })),
  }
}

export function sanitizePeriodForms(periods: CoursePeriodForm[]): PeriodTime[] {
  return periods.map((item, index) => ({
    period: parseOptionalInt(item.period) ?? index + 1,
    start_time: normalizeClockForSubmit(item.start_time),
    end_time: normalizeClockForSubmit(item.end_time),
  }))
}

export function sanitizeEntryForms(entries: CourseEntryForm[]): CourseEntryDraft[] {
  return entries.map((entry) => ({
    entry_id: entry.entry_id || newLocalId('entry'),
    course_name: entry.course_name.trim(),
    weekday: parseOptionalInt(entry.weekday),
    start_time: normalizeClockForSubmit(entry.start_time),
    end_time: normalizeClockForSubmit(entry.end_time),
    start_period: parseOptionalInt(entry.start_period),
    end_period: parseOptionalInt(entry.end_period),
    location: entry.location.trim(),
    start_week: parseOptionalInt(entry.start_week),
    end_week: parseOptionalInt(entry.end_week),
    week_pattern: entry.week_pattern,
    specific_weeks: parseWeeksText(entry.specific_weeks_text),
  }))
}

export function courseFormToPayload(form: CourseDraftForm): {
  term_name: string
  first_week_start: string | null
  timezone: string
  period_times: PeriodTime[]
  entries: CourseEntryDraft[]
} {
  return {
    term_name: form.term_name.trim(),
    first_week_start: form.first_week_start || null,
    timezone: form.timezone.trim(),
    period_times: sanitizePeriodForms(form.period_times),
    entries: sanitizeEntryForms(form.entries),
  }
}

export function cloneForm<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

export function draftToCsvTemplate(): string {
  const lines = [
    '学期名称,2026-2027学年第一学期',
    '第一教学周起始日期,2026-09-07',
    '时区,Asia/Shanghai',
    '',
    '节次,开始时间,结束时间',
    '1,08:00,08:45',
    '2,08:55,09:40',
    '3,10:00,10:45',
    '4,10:55,11:40',
    '',
    '课程名称,星期,开始时间,结束时间,开始节次,结束节次,上课地点,起始周,结束周,周次模式,指定周次',
    '示例课程（导入前请改成你的课程）,周一,08:00,09:40,1,2,教学楼 A101,1,16,每周,',
    '示例单周课程,周三,,,3,4,线上,1,16,单周,',
  ]
  return '\uFEFF' + lines.join('\r\n') + '\r\n'
}

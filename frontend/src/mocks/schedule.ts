/** 智能日程演示模式的合成数据与纯函数；不访问网络，也不连接真实邮箱/模型。 */
import {
  addDaysToKey,
  buildDaySegments,
  buildZonedInstant,
  formatWeekRangeLabel,
  isoWithOffset,
  pad2,
  SCHEDULE_KIND_ORDER,
  startOfWeekKey,
  toDateKeyInZone,
  weekdayOfKey,
} from '@/lib/schedule'
import type {
  CandidateOption,
  ConflictResult,
  CourseDraft,
  CourseEntryDraft,
  CourseTable,
  FreeSlot,
  FreeSlotResponse,
  JobMailEvent,
  MailEventDispositionView,
  MailWorkspaceView,
  PeriodTime,
  PlanningRun,
  PlanningTaskView,
  ScheduleItem,
  ScheduleKind,
  ScheduleWorkspaceView,
  TimeRange,
  WeekPattern,
  WorkspaceRangeRequest,
} from '@/types/schedule'

export interface MockScheduleState {
  timezone: string
  items: ScheduleItem[]
  courseTable: CourseTable | null
  courseItemIds: Set<string>
  drafts: Map<string, CourseDraft>
  mail: MailWorkspaceView
  planning: PlanningTaskView[]
  sequence: number
}

export const MOCK_TEMPLATE_CSV = [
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
  '示例课程（演示模板）,周一,08:00,09:40,1,2,教学楼 A101,1,16,每周,',
  '示例单周课程（演示模板）,周三,,,3,4,线上,1,16,单周,',
].join('\r\n') + '\r\n'

/* ------------------------------ 合成状态 ------------------------------ */

function mockTime(now: Date): string {
  return now.toISOString()
}

function weekDates(firstWeekStart: string, weekday: number, week: number): string {
  return addDaysToKey(firstWeekStart, (week - 1) * 7 + (weekday - 1))
}

export function validWeeksForEntry(entry: CourseEntryDraft): number[] {
  const start = entry.start_week ?? 1
  const end = entry.end_week ?? start
  const pattern: WeekPattern = entry.week_pattern ?? 'all'
  const weeks: number[] = []
  for (let week = start; week <= end; week += 1) {
    if (pattern === 'odd' && week % 2 === 0) continue
    if (pattern === 'even' && week % 2 === 1) continue
    if (pattern === 'specific' && !entry.specific_weeks.includes(week)) continue
    weeks.push(week)
  }
  return weeks
}

export function resolveMockPeriodTimes(entry: CourseEntryDraft, periods: PeriodTime[]): { start: string; end: string } | null {
  let start = entry.start_time
  let end = entry.end_time
  if ((!start || !end) && entry.start_period != null && entry.end_period != null) {
    const first = periods.find((item) => item.period === entry.start_period)
    const last = periods.find((item) => item.period === entry.end_period)
    if (!first || !last) return null
    start = first.start_time
    end = last.end_time
  }
  const startMatch = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec(start.trim())
  const endMatch = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec(end.trim())
  if (!startMatch || !endMatch) return null
  return {
    start: `${pad2(Number(startMatch[1]))}:${startMatch[2]}`,
    end: `${pad2(Number(endMatch[1]))}:${endMatch[2]}`,
  }
}

export function generateMockCourseItems(
  entries: CourseEntryDraft[],
  firstWeekStart: string,
  periodTimes: PeriodTime[],
  timezone: string,
  nowIso: string,
): ScheduleItem[] {
  const items: ScheduleItem[] = []
  let count = 0
  for (const entry of entries) {
    if (entry.weekday == null || entry.weekday < 1 || entry.weekday > 7) continue
    const clock = resolveMockPeriodTimes(entry, periodTimes)
    if (!clock || clock.start >= clock.end) continue
    for (const week of validWeeksForEntry(entry)) {
      const dateKey = weekDates(firstWeekStart, entry.weekday, week)
      const start = buildZonedInstant(dateKey, clock.start, timezone)
      const end = buildZonedInstant(dateKey, clock.end, timezone)
      count += 1
      if (count > 5000) break
      items.push({
        item_id: `mock-course-${entry.entry_id}-w${week}`,
        title: entry.course_name,
        kind: 'course',
        flexibility: 'fixed',
        time_range: { start: isoWithOffset(start, timezone), end: isoWithOffset(end, timezone) },
        location: entry.location,
        note: `演示课程日程 · 第 ${week} 周`,
        linked_application_id: null,
        created_at: nowIso,
        updated_at: nowIso,
      })
    }
  }
  return items
}

function makeItem(
  id: string,
  title: string,
  kind: ScheduleKind,
  dateKey: string,
  startHM: string,
  endHM: string,
  timezone: string,
  nowIso: string,
  options: { location?: string; note?: string; flexibility?: ScheduleItem['flexibility'] } = {},
): ScheduleItem {
  return {
    item_id: id,
    title,
    kind,
    flexibility: options.flexibility ?? 'negotiable',
    time_range: {
      start: isoWithOffset(buildZonedInstant(dateKey, startHM, timezone), timezone),
      end: isoWithOffset(buildZonedInstant(dateKey, endHM, timezone), timezone),
    },
    location: options.location ?? '',
    note: options.note ?? '',
    linked_application_id: null,
    created_at: nowIso,
    updated_at: nowIso,
  }
}

function candidate(
  candidateId: string,
  rank: number,
  dateKey: string,
  startHM: string,
  endHM: string,
  timezone: string,
): CandidateOption {
  const start = buildZonedInstant(dateKey, startHM, timezone)
  const end = buildZonedInstant(dateKey, endHM, timezone)
  return {
    candidate_id: candidateId,
    rank,
    start: isoWithOffset(start, timezone),
    end: isoWithOffset(end, timezone),
    duration_minutes: Math.round((end.getTime() - start.getTime()) / 60000),
  }
}

export function createEmptyMockRun(taskId: string): PlanningRun {
  return {
    task_id: taskId,
    stage: 'not_started',
    plan_version: 0,
    replan_count: 0,
    decision_outcome: null,
    target: null,
    waiting_type: null,
    outcome: null,
    request: null,
    candidates: [],
    conflict_details: [],
    manual_reasons: [],
    selected_candidate_id: null,
    recruiter_accepted_slot: null,
    registration_slot: null,
    registration_source: '',
    simulated_communication: null,
    registered_item_id: null,
    registered_at: null,
    pending_nodes: [],
    invalid_reason: '',
    note: '',
    schedule_written: false,
    registration_recorded: false,
    checkpoint_error: '',
  }
}

export function createMockScheduleState(timezone: string, now = new Date()): MockScheduleState {
  const nowIso = mockTime(now)
  const todayKey = toDateKeyInZone(now, timezone)
  const weekStart = startOfWeekKey(todayKey)
  const termFirstWeek = addDaysToKey(weekStart, -7)
  const periodTimes: PeriodTime[] = [
    { period: 1, start_time: '08:00', end_time: '08:45' },
    { period: 2, start_time: '08:55', end_time: '09:40' },
    { period: 3, start_time: '10:00', end_time: '10:45' },
    { period: 4, start_time: '10:55', end_time: '11:40' },
    { period: 5, start_time: '14:00', end_time: '14:45' },
    { period: 6, start_time: '14:55', end_time: '15:40' },
    { period: 7, start_time: '16:00', end_time: '16:45' },
    { period: 8, start_time: '16:55', end_time: '17:40' },
  ]
  const entries: CourseEntryDraft[] = [
    {
      entry_id: 'mock-course-entry-1',
      course_name: '数据结构与算法',
      weekday: 1,
      start_time: '09:00',
      end_time: '10:40',
      start_period: 1,
      end_period: 2,
      location: '主楼 A203',
      start_week: 1,
      end_week: 16,
      week_pattern: 'all',
      specific_weeks: [],
    },
    {
      entry_id: 'mock-course-entry-2',
      course_name: '计算机网络',
      weekday: 3,
      start_time: '14:00',
      end_time: '15:40',
      start_period: 5,
      end_period: 6,
      location: '实验楼 B105',
      start_week: 1,
      end_week: 16,
      week_pattern: 'all',
      specific_weeks: [],
    },
    {
      entry_id: 'mock-course-entry-3',
      course_name: '线性代数',
      weekday: 5,
      start_time: '10:00',
      end_time: '11:40',
      start_period: 3,
      end_period: 4,
      location: '阶梯教室 101',
      start_week: 1,
      end_week: 16,
      week_pattern: 'odd',
      specific_weeks: [],
    },
  ]
  const courseItems = generateMockCourseItems(entries, termFirstWeek, periodTimes, timezone, nowIso)
  const table: CourseTable = {
    table_id: 'mock-course-table-1',
    revision: 1,
    term_name: '2026 秋季学期（演示）',
    first_week_start: termFirstWeek,
    timezone,
    period_times: periodTimes,
    entries,
    schedule_item_count: courseItems.length,
    created_at: nowIso,
    updated_at: nowIso,
  }
  const syntheticItems: ScheduleItem[] = [
    makeItem('mock-item-interview-bytedance', '字节跳动 · 前端开发一面', 'interview', addDaysToKey(weekStart, 0), '14:00', '15:00', timezone, nowIso, {
      location: '线上 · 视频面试',
      note: '演示数据：来自合成面试邀请。',
    }),
    makeItem('mock-item-exam-tencent', '腾讯 · 后端开发笔试', 'exam', addDaysToKey(weekStart, 1), '10:00', '11:00', timezone, nowIso, {
      location: '在线笔试系统',
      note: '演示数据：需提前 15 分钟登录。',
    }),
    makeItem('mock-item-prep-tencent', '准备腾讯笔试错题', 'other', addDaysToKey(weekStart, 1), '15:00', '16:00', timezone, nowIso, {
      note: '演示准备任务，可拖动时间（示意）。',
    }),
    makeItem('mock-item-personal-gym', '健身训练', 'personal', addDaysToKey(weekStart, 2), '19:00', '20:30', timezone, nowIso, {
      location: '社区健身房',
      flexibility: 'preferred',
    }),
    makeItem('mock-item-interview-alibaba', '阿里巴巴 · 产品实习面试', 'interview', addDaysToKey(weekStart, 3), '14:00', '15:00', timezone, nowIso, {
      location: '线上 · 视频面试',
    }),
    makeItem('mock-item-exam-meituan', '美团 · 数据分析笔试', 'exam', addDaysToKey(weekStart, 3), '14:30', '16:00', timezone, nowIso, {
      location: '在线笔试系统',
    }),
    makeItem('mock-item-prep-weekly', '整理本周投递记录', 'other', addDaysToKey(weekStart, 4), '13:00', '13:30', timezone, nowIso, {}),
    makeItem('mock-item-interview-xiaohongshu', '小红书 · 运营一面', 'interview', addDaysToKey(weekStart, 7), '10:00', '11:00', timezone, nowIso, {
      location: '线上 · 视频面试',
    }),
    makeItem('mock-item-interview-next-two', '拼多多 · 后端开发二面', 'interview', addDaysToKey(weekStart, 9), '15:00', '16:00', timezone, nowIso, {
      location: '线上 · 视频面试',
    }),
    makeItem('mock-item-exam-pending', '京东 · 前端开发笔试', 'exam', addDaysToKey(weekStart, 10), '19:00', '20:30', timezone, nowIso, {
      location: '在线笔试系统',
    }),
  ]
  const tomorrowKey = addDaysToKey(todayKey, 1)
  const interviewStart = buildZonedInstant(addDaysToKey(todayKey, 1), '14:00', timezone)
  const interviewEnd = buildZonedInstant(addDaysToKey(todayKey, 1), '15:00', timezone)
  const eventTimeIso = (key: string, hm: string): string => isoWithOffset(buildZonedInstant(key, hm, timezone), timezone)
  const events: JobMailEvent[] = [
    {
      event_id: 'mock-event-interview-bytedance',
      mailbox: { account_id: 'mock-account', mailbox: 'INBOX' },
      source_message_id: 'mock-message-1',
      event_index: 0,
      event_type: 'interview',
      status: 'extracted',
      company: '字节跳动',
      position: '前端开发工程师',
      event_time: eventTimeIso(tomorrowKey, '14:00'),
      location: '线上视频面试',
      deadline: null,
      evidence: {
        company: '字节跳动校园招聘',
        position: '前端开发工程师（实习）',
        event_time: '面试时间：明天 14:00（北京时间）',
        location: '线上视频面试，会议链接将在确认后发送',
      },
      warnings: [],
      extracted_at: nowIso,
    },
    {
      event_id: 'mock-event-written-tencent',
      mailbox: { account_id: 'mock-account', mailbox: 'INBOX' },
      source_message_id: 'mock-message-2',
      event_index: 0,
      event_type: 'written_test',
      status: 'needs_review',
      company: '腾讯',
      position: '后端开发工程师',
      event_time: eventTimeIso(addDaysToKey(todayKey, 2), '10:00'),
      location: '在线笔试',
      deadline: null,
      evidence: {
        company: '腾讯招聘',
        position: '后端开发工程师',
        event_time: '笔试将于周三上午 10:00 开始，时长 60 分钟',
      },
      warnings: ['邮件未明确写出时区，暂按 Asia/Shanghai 记录，请人工核对。'],
      extracted_at: nowIso,
    },
    {
      event_id: 'mock-event-reschedule-pinduoduo',
      mailbox: { account_id: 'mock-account', mailbox: 'INBOX' },
      source_message_id: 'mock-message-3',
      event_index: 0,
      event_type: 'reschedule',
      status: 'needs_review',
      company: '拼多多',
      position: '后端开发工程师',
      event_time: eventTimeIso(addDaysToKey(todayKey, 3), '16:00'),
      location: '',
      deadline: null,
      evidence: {
        company: '拼多多招聘团队',
        position: '后端开发工程师',
        event_time: '原面试改期至本周四 16:00，请确认是否方便',
      },
      warnings: ['改期时间尚未确认，邮件未提供新的会议室信息。'],
      extracted_at: nowIso,
    },
  ]
  const mail: MailWorkspaceView = {
    status: {
      configured: true,
      status: 'ready',
      account_id: 'mock-account',
      mailbox: 'INBOX',
      source_version: 'mock-source-v1',
      message_count: 4,
      last_sync_at: null,
      message: '演示模式：已载入合成招聘邮件，不会连接真实邮箱。',
    },
    messages: [
      {
        message_id: 'mock-message-1',
        subject: '【面试邀请】字节跳动 前端开发工程师 一面',
        sender: 'campus@example.com',
        received_at: new Date(now.getTime() - 2 * 3600000).toISOString(),
        has_attachments: false,
        event_count: 1,
        account_id: 'mock-account',
        mailbox: 'INBOX',
        source_version: 'mock-source-v1',
      },
      {
        message_id: 'mock-message-2',
        subject: '【笔试通知】腾讯 后端开发工程师',
        sender: 'hr@example.com',
        received_at: new Date(now.getTime() - 5 * 3600000).toISOString(),
        has_attachments: true,
        event_count: 1,
        account_id: 'mock-account',
        mailbox: 'INBOX',
        source_version: 'mock-source-v1',
      },
      {
        message_id: 'mock-message-3',
        subject: '关于后续面试安排的通知',
        sender: 'recruiter@example.com',
        received_at: new Date(now.getTime() - 26 * 3600000).toISOString(),
        has_attachments: false,
        event_count: 1,
        account_id: 'mock-account',
        mailbox: 'INBOX',
        source_version: 'mock-source-v1',
      },
      {
        message_id: 'mock-message-4',
        subject: '【待识别】秋招进度沟通',
        sender: 'talent@example.com',
        received_at: new Date(now.getTime() - 30 * 3600000).toISOString(),
        has_attachments: false,
        event_count: 0,
        account_id: 'mock-account',
        mailbox: 'INBOX',
        source_version: 'mock-source-v1',
      },
    ],
    events,
  }
  const candidates: CandidateOption[] = [
    candidate('mock-candidate-1', 1, tomorrowKey, '16:00', '17:00', timezone),
    candidate('mock-candidate-2', 2, addDaysToKey(todayKey, 2), '10:00', '11:00', timezone),
    candidate('mock-candidate-3', 3, addDaysToKey(todayKey, 2), '14:00', '15:00', timezone),
  ]
  const candidateTaskId = 'mock-planning-candidate'
  const conflictDetails = ['原定时间与课程《计算机网络》重叠，需从候选时段中选择。']
  const candidateRun: PlanningRun = {
    ...createEmptyMockRun(candidateTaskId),
    stage: 'awaiting_input',
    plan_version: 1,
    decision_outcome: 'candidates_found',
    target: { title: '字节跳动 · 前端开发工程师 一面', kind: 'interview', time_range: { start: isoWithOffset(interviewStart, timezone), end: isoWithOffset(interviewEnd, timezone) } },
    waiting_type: 'candidate_selection',
    candidates,
    conflict_details: conflictDetails,
    request: {
      kind: 'candidate_selection',
      task_id: candidateTaskId,
      plan_version: 1,
      candidates,
      conflict_details: conflictDetails,
      message: '原定时间存在冲突，请选择一个候选时段。',
    },
    note: '演示模式：由合成规划状态机构成，不会调用模型或发送邮件。',
  }
  const candidateTask: PlanningTaskView = {
    task_id: candidateTaskId,
    target: { title: '字节跳动 · 前端开发工程师 一面', kind: 'interview', time_range: { start: isoWithOffset(interviewStart, timezone), end: isoWithOffset(interviewEnd, timezone) } },
    candidate_windows: [
      { start: eventTimeIso(tomorrowKey, '09:00'), end: eventTimeIso(tomorrowKey, '12:00') },
      { start: eventTimeIso(tomorrowKey, '14:00'), end: eventTimeIso(tomorrowKey, '18:00') },
      { start: eventTimeIso(addDaysToKey(todayKey, 2), '09:00'), end: eventTimeIso(addDaysToKey(todayKey, 2), '18:00') },
    ],
    created_at: nowIso,
    updated_at: new Date(now.getTime() - 60000).toISOString(),
    link: {
      account_id: 'mock-account',
      mailbox: 'INBOX',
      event_id: 'mock-event-interview-bytedance',
      source_message_id: 'mock-message-1',
      event_index: 0,
      event_type: 'interview',
    },
    run: candidateRun,
    error: '',
  }
  const registeredItem = syntheticItems.find((item) => item.item_id === 'mock-item-exam-tencent')!
  const finishedRun: PlanningRun = {
    ...createEmptyMockRun('mock-planning-registered'),
    stage: 'finished',
    plan_version: 1,
    decision_outcome: 'no_conflict',
    target: { title: '腾讯 · 后端开发笔试', kind: 'exam', time_range: registeredItem.time_range },
    outcome: 'registered',
    registration_slot: {
      start: registeredItem.time_range.start,
      end: registeredItem.time_range.end,
      duration_minutes: 60,
    },
    registration_source: 'no_conflict',
    registered_item_id: registeredItem.item_id,
    registered_at: nowIso,
    note: '演示模式：已完成登记。',
    schedule_written: true,
    registration_recorded: true,
  }
  const finishedTask: PlanningTaskView = {
    task_id: 'mock-planning-registered',
    target: { title: '腾讯 · 后端开发笔试', kind: 'exam', time_range: registeredItem.time_range },
    candidate_windows: [{ start: eventTimeIso(addDaysToKey(weekStart, 1), '09:00'), end: eventTimeIso(addDaysToKey(weekStart, 1), '12:00') }],
    created_at: nowIso,
    updated_at: new Date(now.getTime() - 24 * 3600000).toISOString(),
    link: null,
    run: finishedRun,
    error: '',
  }
  return {
    timezone,
    items: [...courseItems, ...syntheticItems],
    courseTable: table,
    courseItemIds: new Set(courseItems.map((item) => item.item_id)),
    drafts: new Map(),
    mail,
    planning: [candidateTask, finishedTask],
    sequence: 1,
  }
}

/* ------------------------------ 工作区聚合 ------------------------------ */

function cloneJson<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function overlaps(left: ScheduleItem, startMs: number, endMs: number): boolean {
  return new Date(left.time_range.start).getTime() < endMs && new Date(left.time_range.end).getTime() > startMs
}

export function computeMockConflicts(items: ScheduleItem[]): ConflictResult[] {
  const sorted = [...items].sort((a, b) => {
    const delta = new Date(a.time_range.start).getTime() - new Date(b.time_range.start).getTime()
    return delta !== 0 ? delta : a.item_id.localeCompare(b.item_id)
  })
  const conflicts: ConflictResult[] = []
  for (let i = 0; i < sorted.length; i += 1) {
    for (let j = i + 1; j < sorted.length; j += 1) {
      const first = sorted[i]
      const second = sorted[j]
      const firstStart = new Date(first.time_range.start).getTime()
      const firstEnd = new Date(first.time_range.end).getTime()
      const secondStart = new Date(second.time_range.start).getTime()
      const secondEnd = new Date(second.time_range.end).getTime()
      const start = Math.max(firstStart, secondStart)
      const end = Math.min(firstEnd, secondEnd)
      if (end <= start) continue
      conflicts.push({
        kind: 'overlap',
        first_item_id: first.item_id,
        second_item_id: second.item_id,
        overlap_start: new Date(start).toISOString(),
        overlap_end: new Date(end).toISOString(),
        overlap_seconds: Math.round((end - start) / 1000),
        gap_start: null,
        gap_end: null,
        gap_seconds: 0,
        required_buffer_seconds: 0,
        buffer_shortfall_seconds: 0,
      })
    }
  }
  return conflicts
}

function mockPlanningPending(task: PlanningTaskView): boolean {
  return Boolean(task.error) || !task.run || (task.run.stage !== 'finished' && !task.run.outcome)
}

function mockEventExpired(event: JobMailEvent, now: Date): boolean {
  if (event.event_time) return new Date(event.event_time).getTime() <= now.getTime()
  if (event.deadline) return new Date(event.deadline).getTime() <= now.getTime()
  return false
}

function buildMockEventStates(
  events: JobMailEvent[],
  planning: PlanningTaskView[],
  now: Date,
): MailEventDispositionView[] {
  const byEventId = new Map<string, PlanningTaskView>()
  for (const task of planning) {
    if (task.link) byEventId.set(task.link.event_id, task)
  }
  const states: MailEventDispositionView[] = []
  for (const event of events) {
    const add = (
      category: MailEventDispositionView['category'],
      label: string,
      reason: string,
      canPlan = false,
      taskId: string | null = null,
    ) => states.push({ event_id: event.event_id, category, label, reason, can_plan: canPlan, task_id: taskId })
    const task = byEventId.get(event.event_id)
    if (task) {
      const run = task.run
      if (task.error || !run) {
        add('unavailable', '状态不可用', '该事件已关联规划任务，但任务状态暂时无法读取，未按已完成处理。', false, task.task_id)
      } else if (mockPlanningPending(task)) {
        add('waiting_confirmation', '等待人工确认', '该事件已进入规划任务，正在等待你的确认或处理，不重复计入邮件待办。', false, task.task_id)
      } else if (run.outcome === 'manual_review' || run.outcome === 'invalid') {
        add('needs_review', '需人工核对', '关联的规划任务已结束但需人工核对；不能重复创建任务，请查看已结束任务详情。', false, task.task_id)
      } else {
        add('completed', '已完成', '该事件关联的规划任务已结束，不重复计入待处理。', false, task.task_id)
      }
      continue
    }
    if (event.status === 'linked') {
      add('completed', '已完成', '该招聘事件已标记为关联，不重复计入待处理。')
      continue
    }
    if (mockEventExpired(event, now)) {
      add('expired', '已过期', '该招聘事件的活动或截止时间已过，不进入待处理且不能新建规划任务。')
      continue
    }
    const plannable = event.event_type === 'interview' || event.event_type === 'written_test'
    if (event.status === 'needs_review') {
      add('needs_review', '待核对', plannable ? '信息不足或存在警告，请查看原文证据；核对后可创建规划任务。' : '请查看招聘事件原文证据并人工核对。', plannable)
      continue
    }
    if (plannable) {
      add('ready_to_plan', '待规划', '已识别为未来的面试或笔试通知，尚未创建规划任务。', true)
      continue
    }
    if (event.event_type === 'unknown') {
      add('informational', '无需处理', '未能识别为可规划的招聘事件，仅保留原文记录。')
      continue
    }
    add('needs_review', '待核对', '改期、取消或截止通知需人工核对；系统不会自动改期或取消日程。')
  }
  return states
}
export function buildMockWorkspace(
  state: MockScheduleState,
  rangeRequest: WorkspaceRangeRequest | null,
  now: Date,
): ScheduleWorkspaceView {
  const timezone = state.timezone
  const nowIso = now.toISOString()
  const todayKey = toDateKeyInZone(now, timezone)
  let range: TimeRange
  if (rangeRequest) {
    range = { start: rangeRequest.start, end: rangeRequest.end }
  } else {
    const monday = startOfWeekKey(todayKey)
    range = {
      start: isoWithOffset(buildZonedInstant(monday, '00:00', timezone), timezone),
      end: isoWithOffset(buildZonedInstant(addDaysToKey(monday, 7), '00:00', timezone), timezone),
    }
  }
  const rangeStartMs = new Date(range.start).getTime()
  const rangeEndMs = new Date(range.end).getTime()
  const items = state.items
    .filter((item) => overlaps(item, rangeStartMs, rangeEndMs))
    .sort((a, b) => {
      const delta = new Date(a.time_range.start).getTime() - new Date(b.time_range.start).getTime()
      return delta !== 0 ? delta : a.item_id.localeCompare(b.item_id)
    })
  const conflicts = computeMockConflicts(items)
  const todayStart = buildZonedInstant(todayKey, '00:00', timezone)
  const todayEnd = buildZonedInstant(addDaysToKey(todayKey, 1), '00:00', timezone)
  const weekStartKey = startOfWeekKey(todayKey)
  const weekStart = buildZonedInstant(weekStartKey, '00:00', timezone)
  const weekEnd = buildZonedInstant(addDaysToKey(weekStartKey, 7), '00:00', timezone)
  const todayCount = state.items.filter((item) => overlaps(item, todayStart.getTime(), todayEnd.getTime())).length
  const weekInterviewCount = state.items.filter(
    (item) => item.kind === 'interview' && overlaps(item, weekStart.getTime(), weekEnd.getTime()),
  ).length
  const horizon = now.getTime() + 14 * 86400000
  const upcoming = state.items
    .filter(
      (item) =>
        (item.kind === 'interview' || item.kind === 'exam') &&
        new Date(item.time_range.end).getTime() > now.getTime() &&
        new Date(item.time_range.start).getTime() < horizon,
    )
    .sort((a, b) => {
      const delta = new Date(a.time_range.start).getTime() - new Date(b.time_range.start).getTime()
      return delta !== 0 ? delta : a.item_id.localeCompare(b.item_id)
    })
    .slice(0, 12)
  const planningSorted = [...state.planning].sort((a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime())
  const eventStates = buildMockEventStates(state.mail.events, state.planning, now)
  const pendingMail = eventStates.filter((item) => item.category === 'needs_review' || item.category === 'ready_to_plan').length
  const pendingPlanning = state.planning.filter(mockPlanningPending).length
  const planningStatusErrors = state.planning.filter((task) => Boolean(task.error) || !task.run).length
  return cloneJson({
    server_time: nowIso,
    timezone,
    range,
    items,
    conflicts,
    summary: {
      today_count: todayCount,
      week_interview_count: weekInterviewCount,
      pending_count: pendingMail + pendingPlanning,
      pending_mail_count: pendingMail,
      pending_planning_count: pendingPlanning,
      planning_status_error_count: planningStatusErrors,
      conflict_count: conflicts.length,
    },
    upcoming,
    course_table: state.courseTable,
    mail: state.mail,
    event_states: eventStates,
    planning: planningSorted,
    vision: {
      configured: true,
      supported: true,
      message: '演示模式：合成视觉能力状态，不会调用模型或发送截图。',
    },
    notices: [],
  })
}

export function mockFreeSlots(
  state: MockScheduleState,
  startIso: string,
  endIso: string,
  minMinutes: number,
  bufferMinutes: number,
): FreeSlotResponse {
  const windowStart = new Date(startIso).getTime()
  const windowEnd = new Date(endIso).getTime()
  const bufferMs = bufferMinutes * 60000
  const busy: Array<[number, number]> = []
  for (const item of state.items) {
    const start = new Date(item.time_range.start).getTime() - bufferMs
    const end = new Date(item.time_range.end).getTime() + bufferMs
    if (end <= windowStart || start >= windowEnd) continue
    busy.push([Math.max(start, windowStart), Math.min(end, windowEnd)])
  }
  busy.sort((a, b) => a[0] - b[0])
  const merged: Array<[number, number]> = []
  for (const interval of busy) {
    const last = merged[merged.length - 1]
    if (last && interval[0] <= last[1]) last[1] = Math.max(last[1], interval[1])
    else merged.push([interval[0], interval[1]])
  }
  const slots: FreeSlot[] = []
  let cursor = windowStart
  for (const [busyStart, busyEnd] of [...merged, [windowEnd, windowEnd] as [number, number]]) {
    if (busyStart - cursor >= minMinutes * 60000) {
      slots.push({
        start: isoWithOffset(new Date(cursor), state.timezone),
        end: isoWithOffset(new Date(busyStart), state.timezone),
        duration_seconds: Math.round((busyStart - cursor) / 1000),
      })
    }
    cursor = Math.max(cursor, busyEnd)
  }
  return {
    window: { start: startIso, end: endIso },
    slots,
    buffer_minutes: bufferMinutes,
    min_minutes: minMinutes,
  }
}

/* ------------------------------ 课程 CSV / 模板 ------------------------------ */

const WEEKDAY_TEXT: Record<string, number> = {
  '1': 1, '一': 1, '周一': 1, '星期一': 1, 'monday': 1, 'mon': 1,
  '2': 2, '二': 2, '周二': 2, '星期二': 2, 'tuesday': 2, 'tue': 2,
  '3': 3, '三': 3, '周三': 3, '星期三': 3, 'wednesday': 3, 'wed': 3,
  '4': 4, '四': 4, '周四': 4, '星期四': 4, 'thursday': 4, 'thu': 4,
  '5': 5, '五': 5, '周五': 5, '星期五': 5, 'friday': 5, 'fri': 5,
  '6': 6, '六': 6, '周六': 6, '星期六': 6, 'saturday': 6, 'sat': 6,
  '7': 7, '日': 7, '天': 7, '周日': 7, '周天': 7, '星期日': 7, '星期天': 7, 'sunday': 7, 'sun': 7,
}

export function parseCsvRows(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let inQuotes = false
  const input = text.replace(/^\uFEFF/, '')
  for (let i = 0; i < input.length; i += 1) {
    const char = input[i]
    if (inQuotes) {
      if (char === '"') {
        if (input[i + 1] === '"') {
          cell += '"'
          i += 1
        } else {
          inQuotes = false
        }
      } else {
        cell += char
      }
      continue
    }
    if (char === '"') {
      inQuotes = true
    } else if (char === ',') {
      row.push(cell)
      cell = ''
    } else if (char === '\n') {
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
    } else if (char !== '\r') {
      cell += char
    }
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell)
    rows.push(row)
  }
  return rows
}

function clockText(value: string): string {
  const match = /^(\d{1,2})[:：](\d{2})(?::\d{2})?$/.exec((value || '').trim())
  if (!match) return (value || '').trim()
  return `${pad2(Number(match[1]))}:${match[2]}`
}

function weekPatternFromText(value: string): WeekPattern {
  const normalized = (value || '').trim().toLowerCase()
  if (normalized === 'odd' || normalized === '单周') return 'odd'
  if (normalized === 'even' || normalized === '双周') return 'even'
  if (normalized === 'specific' || normalized === '指定周次') return 'specific'
  return 'all'
}

export interface ParsedMockCsv {
  term_name: string
  first_week_start: string | null
  timezone: string
  period_times: PeriodTime[]
  entries: CourseEntryDraft[]
  messages: string[]
}

/** 演示模式宽松解析标准课程表 CSV；真实解析规则仍以后端为准。 */
export function parseMockCourseCsv(text: string, fallbackTimezone: string): ParsedMockCsv {
  const rows = parseCsvRows(text)
  const result: ParsedMockCsv = {
    term_name: '',
    first_week_start: null,
    timezone: fallbackTimezone,
    period_times: [],
    entries: [],
    messages: ['演示模式：使用前端合成解析器读取 CSV，不会上传到后端。'],
  }
  let header: string[] | null = null
  let columnIndex: Record<string, number> = {}
  let mode: 'none' | 'periods' | 'entries' = 'none'
  let entryCounter = 0
  const setHeader = (row: string[]): void => {
    header = row.map((cell) => cell.trim())
    columnIndex = {}
    header.forEach((cell, index) => {
      if (cell) columnIndex[cell] = index
    })
  }
  for (const row of rows) {
    const first = (row[0] ?? '').trim()
    if (!first && row.every((cell) => !cell.trim())) {
      mode = 'none'
      continue
    }
    if (first === '学期名称') {
      result.term_name = (row[1] ?? '').trim()
      mode = 'none'
      continue
    }
    if (first === '第一教学周起始日期') {
      result.first_week_start = (row[1] ?? '').trim() || null
      mode = 'none'
      continue
    }
    if (first === '时区') {
      result.timezone = (row[1] ?? '').trim() || fallbackTimezone
      mode = 'none'
      continue
    }
    if (first === '节次') {
      setHeader(row)
      mode = 'periods'
      continue
    }
    if (first === '课程名称') {
      setHeader(row)
      mode = 'entries'
      continue
    }
    if (mode === 'periods') {
      const period = Number(first)
      if (Number.isInteger(period) && period >= 1) {
        result.period_times.push({
          period,
          start_time: clockText(row[columnIndex['开始时间'] ?? 1] ?? ''),
          end_time: clockText(row[columnIndex['结束时间'] ?? 2] ?? ''),
        })
      } else {
        mode = 'none'
      }
      continue
    }
    if (mode === 'entries' && header) {
      const get = (name: string): string => {
        const index = columnIndex[name]
        return index === undefined ? '' : (row[index] ?? '').trim()
      }
      entryCounter += 1
      const weekdayRaw = get('星期').toLowerCase()
      const startWeek = Number(get('起始周'))
      const endWeek = Number(get('结束周'))
      result.entries.push({
        entry_id: `mock-entry-${entryCounter}`,
        course_name: get('课程名称'),
        weekday: WEEKDAY_TEXT[weekdayRaw] ?? null,
        start_time: clockText(get('开始时间')),
        end_time: clockText(get('结束时间')),
        start_period: get('开始节次') ? Number(get('开始节次')) : null,
        end_period: get('结束节次') ? Number(get('结束节次')) : null,
        location: get('上课地点'),
        start_week: Number.isFinite(startWeek) && get('起始周') ? startWeek : null,
        end_week: Number.isFinite(endWeek) && get('结束周') ? endWeek : null,
        week_pattern: weekPatternFromText(get('周次模式')),
        specific_weeks: get('指定周次')
          .split(/[，,、\s]+/)
          .map((token) => Number(token))
          .filter((value) => Number.isInteger(value) && value >= 1),
      })
    }
  }
  if (!result.entries.length) {
    result.messages.push('未从 CSV 中读取到课程行，请检查表头是否包含“课程名称、星期、起始周、结束周”。')
  }
  return result
}

/* ------------------------------ 最小 XLSX 模板 ------------------------------ */

const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let n = 0; n < 256; n += 1) {
    let value = n
    for (let k = 0; k < 8; k += 1) {
      value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1
    }
    table[n] = value >>> 0
  }
  return table
})()

function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff
  for (const byte of bytes) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8)
  return (crc ^ 0xffffffff) >>> 0
}

function xmlEscape(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function columnLetter(index: number): string {
  let value = index + 1
  let label = ''
  while (value > 0) {
    const remainder = (value - 1) % 26
    label = String.fromCharCode(65 + remainder) + label
    value = Math.floor((value - 1) / 26)
  }
  return label
}

function zipStored(files: Array<{ name: string; data: Uint8Array }>): Blob {
  const encoder = new TextEncoder()
  const parts: Uint8Array[] = []
  const central: Uint8Array[] = []
  let offset = 0
  for (const file of files) {
    const nameBytes = encoder.encode(file.name)
    const crc = crc32(file.data)
    const local = new Uint8Array(30 + nameBytes.length)
    const localView = new DataView(local.buffer)
    localView.setUint32(0, 0x04034b50, true)
    localView.setUint16(4, 20, true)
    localView.setUint16(6, 0x0800, true)
    localView.setUint16(8, 0, true)
    localView.setUint16(10, 0, true)
    localView.setUint16(12, 0x21, true)
    localView.setUint32(14, crc, true)
    localView.setUint32(18, file.data.length, true)
    localView.setUint32(22, file.data.length, true)
    localView.setUint16(26, nameBytes.length, true)
    localView.setUint16(28, 0, true)
    local.set(nameBytes, 30)
    parts.push(local, file.data)
    const centralEntry = new Uint8Array(46 + nameBytes.length)
    const centralView = new DataView(centralEntry.buffer)
    centralView.setUint32(0, 0x02014b50, true)
    centralView.setUint16(4, 20, true)
    centralView.setUint16(6, 20, true)
    centralView.setUint16(8, 0x0800, true)
    centralView.setUint16(10, 0, true)
    centralView.setUint16(12, 0, true)
    centralView.setUint16(14, 0x21, true)
    centralView.setUint32(16, crc, true)
    centralView.setUint32(20, file.data.length, true)
    centralView.setUint32(24, file.data.length, true)
    centralView.setUint16(28, nameBytes.length, true)
    centralView.setUint16(30, 0, true)
    centralView.setUint16(32, 0, true)
    centralView.setUint16(34, 0, true)
    centralView.setUint16(36, 0, true)
    centralView.setUint32(38, 32, true)
    centralView.setUint32(42, offset, true)
    centralEntry.set(nameBytes, 46)
    central.push(centralEntry)
    offset += local.length + file.data.length
  }
  const centralSize = central.reduce((total, entry) => total + entry.length, 0)
  const end = new Uint8Array(22)
  const endView = new DataView(end.buffer)
  endView.setUint32(0, 0x06054b50, true)
  endView.setUint16(8, files.length, true)
  endView.setUint16(10, files.length, true)
  endView.setUint32(12, centralSize, true)
  endView.setUint32(16, offset, true)
  return new Blob([...parts, ...central, end].map((part) => part.slice().buffer as ArrayBuffer), {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
}

export function buildMockTemplateBlob(format: 'xlsx' | 'csv'): Blob {
  if (format === 'csv') return new Blob([MOCK_TEMPLATE_CSV], { type: 'text/csv;charset=utf-8' })
  const rows = parseCsvRows(MOCK_TEMPLATE_CSV)
  const sheetRows = rows
    .filter((row) => row.some((cell) => (cell ?? '').trim() !== ''))
    .map((row, rowIndex) => {
      const cells = row
        .map((cell, colIndex) => {
          const ref = `${columnLetter(colIndex)}${rowIndex + 1}`
          return `<c r="${ref}" t="inlineStr"><is><t xml:space="preserve">${xmlEscape(cell ?? '')}</t></is></c>`
        })
        .join('')
      return `<row r="${rowIndex + 1}">${cells}</row>`
    })
    .join('')
  const encoder = new TextEncoder()
  const files: Array<{ name: string; data: Uint8Array }> = [
    {
      name: '[Content_Types].xml',
      data: encoder.encode('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'),
    },
    {
      name: '_rels/.rels',
      data: encoder.encode('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
    },
    {
      name: 'xl/workbook.xml',
      data: encoder.encode('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="课程表" sheetId="1" r:id="rId1"/></sheets></workbook>'),
    },
    {
      name: 'xl/_rels/workbook.xml.rels',
      data: encoder.encode('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'),
    },
    {
      name: 'xl/worksheets/sheet1.xml',
      data: encoder.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>${sheetRows}</sheetData></worksheet>`),
    },
  ]
  return zipStored(files)
}

export function validateMockWeekPatternContainsWeeks(entry: CourseEntryDraft): boolean {
  return validWeeksForEntry(entry).length > 0
}

/** 供组件做“今天在视图中的列索引”等判断。 */
export function mockWeekColumnIndex(dateKey: string, weekStartKey: string): number {
  return Math.round((new Date(`${dateKey}T00:00:00Z`).getTime() - new Date(`${weekStartKey}T00:00:00Z`).getTime()) / 86400000)
}

export { buildDaySegments, SCHEDULE_KIND_ORDER, formatWeekRangeLabel, weekdayOfKey }

import { addDaysToKey, buildZonedInstant, isoWithOffset, monthGridDays, pad2, toDateKeyInZone } from '@/lib/schedule'
import type {
  DashboardOverview,
  DashboardPendingItem,
  DashboardScheduleItem,
  ProgressStatus,
} from '@/types/dashboard'

export const MOCK_DASHBOARD_NOTICE =
  'Mock 合成演示：以下统计、待办与日程均为虚构，不请求真实后端、模型、邮箱或招聘数据源。'

const STATUS_COUNTS: Record<ProgressStatus, number> = {
  draft: 2,
  submitted: 4,
  interviewing: 3,
  offered: 1,
  rejected: 1,
  cancelled: 1,
}

const STATUS_LABELS: Record<ProgressStatus, string> = {
  draft: '待投递',
  submitted: '已投递',
  interviewing: '面试中',
  offered: '已获 Offer',
  rejected: '已拒绝',
  cancelled: '已撤回',
}

function isoAt(dateKey: string, timeHM: string, timezone: string): string {
  return isoWithOffset(buildZonedInstant(dateKey, timeHM, timezone), timezone)
}

function withinRange(iso: string, start: string, end: string): boolean {
  const moment = new Date(iso).getTime()
  return moment >= new Date(start).getTime() && moment <= new Date(end).getTime()
}

/** 明确标记的合成数据：与真实 API 响应同形，便于验证 Real/Mock 视觉与交互一致。 */
export function createMockDashboardOverview(
  monthInput: string | null,
  timezone: string,
  now: Date = new Date(),
): DashboardOverview {
  const todayKey = toDateKeyInZone(now.toISOString(), timezone)
  const month = monthInput && /^\d{4}-\d{2}$/.test(monthInput) ? monthInput : todayKey.slice(0, 7)
  const [year, monthNumber] = month.split('-').map(Number)
  const lastDayNumber = new Date(Date.UTC(year, monthNumber, 0)).getUTCDate()
  const firstKey = `${month}-01`
  const lastKey = `${month}-${pad2(lastDayNumber)}`
  const gridDays = monthGridDays(firstKey)
  const rangeStart = isoAt(gridDays[0], '00:00', timezone)
  const rangeEnd = isoAt(addDaysToKey(gridDays[gridDays.length - 1], 1), '00:00', timezone)
  const anchorDay = month === todayKey.slice(0, 7) ? todayKey : firstKey
  const personalDay = `${month}-${pad2(Math.min(18, lastDayNumber))}`
  const crossStartDay = `${month}-${pad2(Math.min(20, lastDayNumber))}`
  const crossEndDay = addDaysToKey(crossStartDay, 1)

  const candidates: DashboardScheduleItem[] = [
    {
      item_id: 'mock-course-1',
      title: '合成演示 · 数据结构课程',
      kind: 'course',
      start: isoAt(anchorDay, '08:00', timezone),
      end: isoAt(anchorDay, '09:40', timezone),
      location: '线上教室',
      linked_application_id: null,
    },
    {
      item_id: 'mock-exam-1',
      title: '合成演示 · 在线笔试',
      kind: 'exam',
      start: isoAt(anchorDay, '10:00', timezone),
      end: isoAt(anchorDay, '11:00', timezone),
      location: '线上会议',
      linked_application_id: null,
    },
    {
      item_id: 'mock-interview-1',
      title: '合成演示 · 技术面试',
      kind: 'interview',
      start: isoAt(anchorDay, '14:00', timezone),
      end: isoAt(anchorDay, '15:00', timezone),
      location: '线上会议',
      linked_application_id: null,
    },
    {
      item_id: 'mock-prep-1',
      title: '合成演示 · 面试准备',
      kind: 'other',
      start: isoAt(anchorDay, '16:30', timezone),
      end: isoAt(anchorDay, '17:30', timezone),
      location: '',
      linked_application_id: null,
    },
    {
      item_id: 'mock-personal-1',
      title: '合成演示 · 个人安排',
      kind: 'personal',
      start: isoAt(personalDay, '19:00', timezone),
      end: isoAt(personalDay, '20:00', timezone),
      location: '',
      linked_application_id: null,
    },
    {
      item_id: 'mock-cross-day-1',
      title: '合成演示 · 跨天课程设计',
      kind: 'personal',
      start: isoAt(crossStartDay, '23:00', timezone),
      end: isoAt(crossEndDay, '01:00', timezone),
      location: '',
      linked_application_id: null,
    },
    {
      item_id: 'mock-boundary-1',
      title: '合成演示 · 月末跨月安排',
      kind: 'personal',
      start: isoAt(lastKey, '22:30', timezone),
      end: isoAt(addDaysToKey(lastKey, 1), '01:30', timezone),
      location: '',
      linked_application_id: null,
    },
  ]
  const items = candidates.filter(
    (item) =>
      withinRange(item.end, rangeStart, rangeEnd) &&
      new Date(item.end).getTime() > new Date(rangeStart).getTime() &&
      new Date(item.start).getTime() < new Date(rangeEnd).getTime(),
  )

  const pendingItems: DashboardPendingItem[] = [
    {
      id: 'pending_approval:mock-approval-1',
      kind: 'pending_approval',
      title: '待审批的模拟投递（合成演示）',
      detail: '合成岗位 · 材料 v2；批准后也只执行本地模拟提交。',
      status_label: '待审批',
      status_tone: 'amber',
      icon: 'clipboard',
      icon_tone: 'amber',
      target: '/applications',
      due_at: isoAt(anchorDay, '12:00', timezone),
      reference_id: 'mock-approval-1',
      source: '合成演示数据',
    },
    {
      id: 'planning_confirmation:mock-planning-1',
      kind: 'planning_confirmation',
      title: '待你确认的日程规划（合成演示）',
      detail: '候选时段方案 v1，需要你选择并确认登记。',
      status_label: '待确认',
      status_tone: 'amber',
      icon: 'pending',
      icon_tone: 'amber',
      target: '/schedule',
      due_at: isoAt(anchorDay, '18:00', timezone),
      reference_id: 'mock-planning-1',
      source: '合成演示数据',
    },
    {
      id: 'mail_event:mock-event-1',
      kind: 'mail_event',
      title: '面试邀请：合成演示公司 · 后端实习生',
      detail: '演示事件：请查看原文证据后确认，不会自动登记或发信。',
      status_label: '待核对',
      status_tone: 'brand',
      icon: 'mail',
      icon_tone: 'indigo',
      target: '/schedule',
      due_at: null,
      reference_id: 'mock-event-1',
      source: '合成演示数据',
    },
  ]

  const total = Object.values(STATUS_COUNTS).reduce((sum, count) => sum + count, 0)
  return {
    generated_at: now.toISOString(),
    timezone,
    month,
    metrics: [
      {
        id: 'applications',
        label: '累计投递',
        value: total - STATUS_COUNTS.draft,
        description: `仅统计已提交记录 · 本地待投递草稿 ${STATUS_COUNTS.draft} 条`,
        available: true,
        incomplete: false,
      },
      {
        id: 'interviewing',
        label: '面试中',
        value: STATUS_COUNTS.interviewing,
        description: '当前投递状态 · 非面试日程数量',
        available: true,
        incomplete: false,
      },
      { id: 'favorites', label: '收藏岗位', value: 8, description: '已收藏的目标岗位', available: true, incomplete: false },
      {
        id: 'pending',
        label: '待处理事项',
        value: pendingItems.length,
        description: '提醒、审批、规划与招聘事件',
        available: true,
        incomplete: false,
      },
    ],
    pending: {
      available: true,
      message: '当前为合成演示待办，不代表真实业务记录。',
      items: pendingItems,
      incomplete: false,
      sources: [
        { kind: 'upcoming_interview', label: '即将开始的面试或笔试', available: true, message: '合成演示', count: 0, incomplete: false },
        { kind: 'pending_approval', label: '等待人工审批的模拟投递', available: true, message: '合成演示', count: 1, incomplete: false },
        { kind: 'planning_confirmation', label: '等待确认的日程规划', available: true, message: '合成演示', count: 1, incomplete: false },
        { kind: 'recruiter_reply', label: '等待招聘方回复的规划任务', available: true, message: '合成演示', count: 0, incomplete: false },
        { kind: 'planning_manual', label: '需要人工介入的异常工作流', available: true, message: '合成演示', count: 0, incomplete: false },
        { kind: 'mail_event', label: '待核对的招聘事件', available: true, message: '合成演示', count: 1, incomplete: false },
      ],
    },
    schedule: {
      available: true,
      message: '',
      month,
      timezone,
      range_start: rangeStart,
      range_end: rangeEnd,
      items,
      truncated: false,
    },
    progress: {
      available: true,
      message: '',
      total,
      truncated: false,
      segments: (Object.keys(STATUS_COUNTS) as ProgressStatus[]).map((status) => ({
        status,
        label: STATUS_LABELS[status],
        count: STATUS_COUNTS[status],
      })),
    },
    warnings: [],
  }
}

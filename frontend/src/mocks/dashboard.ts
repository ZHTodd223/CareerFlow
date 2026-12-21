import { addDays, startOfDay, startOfWeek, toDateKey } from '@/lib/date'
import type {
  DashboardMetric,
  DashboardSnapshot,
  PendingAction,
  ProgressSegment,
  QuickCommand,
  ScheduleEvent,
} from '@/types/dashboard'

// UI mock values only. These do not redefine backend statistics.
// In particular, “累计投递” and the draft segment are independent samples here;
// their production definition must be confirmed when the real API is connected.
const mockMetrics: DashboardMetric[] = [
  { id: 'total-applications', label: '累计投递', value: 12, description: '全部投递记录', icon: 'send', tone: 'indigo' },
  { id: 'interviewing', label: '面试中', value: 3, description: '当前面试状态', icon: 'interview', tone: 'teal' },
  { id: 'saved-jobs', label: '收藏岗位', value: 8, description: '已收藏的目标岗位', icon: 'bookmark', tone: 'amber' },
  { id: 'pending', label: '待处理', value: 3, description: '需要你确认的事项', icon: 'pending', tone: 'rose' },
]

const mockPendingActions: PendingAction[] = [
  {
    id: 'confirm-simulated-application',
    title: '确认模拟投递申请',
    description: 'Java 后端实习 · 材料 v2',
    statusLabel: '待审批',
    statusTone: 'amber',
    icon: 'clipboard',
    iconTone: 'amber',
    to: '/applications',
  },
  {
    id: 'handle-interview-conflict',
    title: '处理面试时间冲突',
    description: '技术面试与另一项安排时间重叠',
    statusLabel: '有冲突',
    statusTone: 'rose',
    icon: 'warning',
    iconTone: 'rose',
    to: '/schedule',
  },
  {
    id: 'verify-recruitment-email',
    title: '核对招聘邮件事件',
    description: '面试邀请邮件待确认并合并至日程',
    statusLabel: '待核对',
    statusTone: 'brand',
    icon: 'mail',
    iconTone: 'indigo',
    to: '/schedule',
  },
]

const mockProgressSegments: ProgressSegment[] = [
  { id: 'draft', label: '草稿', count: 2, tone: 'draft' },
  { id: 'applied', label: '已投递', count: 5, tone: 'applied' },
  { id: 'interviewing', label: '面试中', count: 3, tone: 'interviewing' },
  { id: 'ended', label: '已结束', count: 2, tone: 'ended' },
]

const mockQuickCommands: QuickCommand[] = [
  { id: 'find-jobs', label: '寻找合适岗位' },
  { id: 'check-schedule', label: '检查日程冲突' },
  { id: 'analyze-resume', label: '分析简历' },
]

export function createMockDashboardSnapshot(now: Date): DashboardSnapshot {
  const today = startOfDay(now)
  const weekStart = startOfWeek(today)
  const todayIndex = (today.getDay() + 6) % 7
  const otherIndex = todayIndex + 2 <= 6 ? todayIndex + 2 : todayIndex - 2

  const scheduleEvents: ScheduleEvent[] = [
    {
      id: 'java-interview',
      type: 'interview',
      typeLabel: '面试',
      title: 'Java 技术面试',
      dateKey: toDateKey(today),
      startTime: '14:00',
      endTime: '15:00',
    },
    {
      id: 'online-assessment',
      type: 'assessment',
      typeLabel: '笔试',
      title: '在线笔试',
      dateKey: toDateKey(addDays(weekStart, otherIndex)),
      startTime: '10:00',
      endTime: '11:00',
    },
  ]

  return {
    metrics: mockMetrics.map((metric) => ({ ...metric })),
    pendingActions: mockPendingActions.map((action) => ({ ...action })),
    scheduleEvents,
    progressSegments: mockProgressSegments.map((segment) => ({ ...segment })),
    quickCommands: mockQuickCommands.map((command) => ({ ...command })),
  }
}

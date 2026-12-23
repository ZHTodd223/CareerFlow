import type {
  AccentTone,
  DashboardIconKey,
  DashboardMetricId,
  QuickCommand,
} from '@/types/dashboard'

/** 统计卡的图标与色调是固定的展示元数据；文案和数字全部来自服务端。 */
export const DASHBOARD_METRIC_META: Record<
  DashboardMetricId,
  { icon: DashboardIconKey; tone: AccentTone }
> = {
  applications: { icon: 'send', tone: 'indigo' },
  interviewing: { icon: 'interview', tone: 'teal' },
  favorites: { icon: 'bookmark', tone: 'amber' },
  pending: { icon: 'pending', tone: 'rose' },
}

export const DASHBOARD_QUICK_COMMANDS: QuickCommand[] = [
  { id: 'find-jobs', label: '寻找合适岗位' },
  { id: 'check-schedule', label: '检查日程冲突' },
  { id: 'analyze-resume', label: '分析简历' },
]

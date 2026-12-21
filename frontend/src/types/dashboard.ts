export type AccentTone = 'indigo' | 'teal' | 'amber' | 'rose'
export type BadgeTone = 'brand' | 'amber' | 'rose'
export type DashboardIconKey = 'send' | 'interview' | 'bookmark' | 'pending' | 'clipboard' | 'warning' | 'mail'

export interface DashboardMetric {
  id: string
  label: string
  value: number
  description: string
  icon: DashboardIconKey
  tone: AccentTone
}

export interface PendingAction {
  id: string
  title: string
  description: string
  statusLabel: string
  statusTone: BadgeTone
  icon: DashboardIconKey
  iconTone: AccentTone
  to: string
}

export type ScheduleEventType = 'interview' | 'assessment'

export interface ScheduleEvent {
  id: string
  type: ScheduleEventType
  typeLabel: string
  title: string
  dateKey: string
  startTime: string
  endTime: string
}

export type ProgressTone = 'draft' | 'applied' | 'interviewing' | 'ended'

export interface ProgressSegment {
  id: string
  label: string
  count: number
  tone: ProgressTone
}

export interface QuickCommand {
  id: string
  label: string
}

export interface DashboardSnapshot {
  metrics: DashboardMetric[]
  pendingActions: PendingAction[]
  scheduleEvents: ScheduleEvent[]
  progressSegments: ProgressSegment[]
  quickCommands: QuickCommand[]
}

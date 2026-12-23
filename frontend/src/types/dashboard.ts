import type { Ref } from 'vue'
import type { ScheduleKind } from '@/types/schedule'

export type AccentTone = 'indigo' | 'teal' | 'amber' | 'rose'
export type BadgeTone = 'brand' | 'amber' | 'rose'
export type DashboardIconKey = 'send' | 'interview' | 'bookmark' | 'pending' | 'clipboard' | 'warning' | 'mail'
export type DashboardMetricId = 'applications' | 'interviewing' | 'favorites' | 'pending'

export interface DashboardMetric {
  id: DashboardMetricId
  label: string
  value: number | null
  description: string
  available: boolean
  incomplete: boolean
}

export type DashboardPendingKind =
  | 'upcoming_interview'
  | 'pending_approval'
  | 'planning_confirmation'
  | 'recruiter_reply'
  | 'planning_manual'
  | 'mail_event'

export interface DashboardPendingItem {
  id: string
  kind: DashboardPendingKind
  title: string
  detail: string
  status_label: string
  status_tone: BadgeTone
  icon: DashboardIconKey
  icon_tone: AccentTone
  target: string
  due_at: string | null
  reference_id: string
  source: string
  audit_detail?: string
}

export interface DashboardPendingSource {
  kind: DashboardPendingKind
  label: string
  available: boolean
  message: string
  count: number
  incomplete: boolean
}

export interface DashboardPending {
  available: boolean
  message: string
  items: DashboardPendingItem[]
  sources: DashboardPendingSource[]
  incomplete: boolean
}

export type ProgressStatus = 'draft' | 'submitted' | 'interviewing' | 'offered' | 'rejected' | 'cancelled'

export interface DashboardProgressSegment {
  status: ProgressStatus
  label: string
  count: number
}

export interface DashboardProgress {
  available: boolean
  message: string
  total: number | null
  segments: DashboardProgressSegment[]
  truncated: boolean
}

export interface DashboardScheduleItem {
  item_id: string
  title: string
  kind: ScheduleKind
  start: string
  end: string
  location: string
  linked_application_id: string | null
}

export interface DashboardSchedule {
  available: boolean
  message: string
  month: string
  timezone: string
  range_start: string
  range_end: string
  items: DashboardScheduleItem[]
  truncated: boolean
}

export interface DashboardOverview {
  generated_at: string
  timezone: string
  month: string
  metrics: DashboardMetric[]
  pending: DashboardPending
  schedule: DashboardSchedule
  progress: DashboardProgress
  warnings: string[]
}

export interface QuickCommand {
  id: string
  label: string
}

export interface DashboardController {
  overview: Ref<DashboardOverview | null>
  loading: Ref<boolean>
  error: Ref<string>
  loadOverview(month: string, timezone: string, now?: Date): Promise<boolean>
}

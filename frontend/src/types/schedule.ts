/** 与 FastAPI `/api/schedule/*` 白名单 DTO 对齐的智能日程类型。 */
import type { Ref } from 'vue'

export type ScheduleKind = 'course' | 'exam' | 'interview' | 'personal' | 'other'
export type ScheduleFlexibility = 'fixed' | 'negotiable' | 'preferred'
export type ScheduleViewMode = 'week' | 'month'

export interface TimeRange {
  start: string
  end: string
}

export interface ScheduleItem {
  item_id: string
  title: string
  kind: ScheduleKind
  flexibility: ScheduleFlexibility
  time_range: TimeRange
  location: string
  note: string
  linked_application_id: string | null
  created_at: string
  updated_at: string
}

export type ConflictKind = 'overlap' | 'buffer_violation'

export interface ConflictResult {
  kind: ConflictKind
  first_item_id: string
  second_item_id: string
  overlap_start: string | null
  overlap_end: string | null
  overlap_seconds: number
  gap_start: string | null
  gap_end: string | null
  gap_seconds: number
  required_buffer_seconds: number
  buffer_shortfall_seconds: number
}

export interface FreeSlot {
  start: string
  end: string
  duration_seconds: number
}

export interface ConflictCheckResult {
  has_conflict: boolean
  conflicts: ConflictResult[]
  checked_at: string
  buffer_minutes: number
}

export interface FreeSlotResponse {
  window: TimeRange
  slots: FreeSlot[]
  buffer_minutes: number
  min_minutes: number
}

export interface PreparationSuggestion {
  title: string
  kind: 'other'
  start: string
  end: string
  duration_minutes: number
  reason: string
}

export interface PreparationPlanView {
  item: ScheduleItem
  window: TimeRange
  suggestions: PreparationSuggestion[]
  message: string
}

export interface PreparationPlanRequest {
  item_id: string
  start: string
  end: string
  session_minutes: number
  max_sessions: number
  buffer_minutes: number
}

/* ------------------------------ 招聘邮件 ------------------------------ */

export type MailEventType =
  | 'interview'
  | 'written_test'
  | 'deadline'
  | 'reschedule'
  | 'cancellation'
  | 'unknown'
export type MailEventStatus = 'extracted' | 'needs_review' | 'linked'

export interface MailboxKey {
  account_id: string
  mailbox: string
}

export interface JobMailEvent {
  event_id: string
  mailbox: MailboxKey
  source_message_id: string
  event_index: number
  event_type: MailEventType
  status: MailEventStatus
  company: string
  position: string
  event_time: string | null
  location: string
  deadline: string | null
  evidence: Record<string, string>
  warnings: string[]
  extracted_at: string
}

export interface MailMessageView {
  message_id: string
  subject: string
  sender: string
  received_at: string
  has_attachments: boolean
  event_count: number
  account_id: string
  mailbox: string
  source_version: string
}

export type MailStatusValue = 'unconfigured' | 'ready' | 'ok' | 'failed' | string

export interface MailStatusView {
  configured: boolean
  status: MailStatusValue
  account_id: string
  mailbox: string
  source_version: string
  message_count: number
  last_sync_at: string | null
  message: string
}

export interface MailWorkspaceView {
  status: MailStatusView
  messages: MailMessageView[]
  events: JobMailEvent[]
}

export type MailFetchStatus = 'ok' | 'empty' | 'partial' | 'failed' | 'unavailable'

export interface MailSyncResult {
  status: MailFetchStatus
  mailbox: MailboxKey
  uid_validity: number
  fetched: number
  new_messages: number
  duplicates: number
  parse_failed: number
  cursor_advanced_to: number
  cursor_blocked_by_uid: number | null
  rescan_triggered: boolean
  message: string
}

/* ------------------------------ 课程表 ------------------------------ */

export type WeekPattern = 'all' | 'odd' | 'even' | 'specific'
export type CourseSource = 'csv' | 'xlsx' | 'screenshot' | 'manual'
export type CourseDraftStatus = 'active' | 'confirmed' | 'cancelled'

export interface PeriodTime {
  period: number
  start_time: string
  end_time: string
}

export interface CourseEntryDraft {
  entry_id: string
  course_name: string
  weekday: number | null
  start_time: string
  end_time: string
  start_period: number | null
  end_period: number | null
  location: string
  start_week: number | null
  end_week: number | null
  week_pattern: WeekPattern | null
  specific_weeks: number[]
}

export interface CourseDraft {
  draft_id: string
  revision: number
  status: CourseDraftStatus
  source: CourseSource
  file_name: string
  term_name: string
  first_week_start: string | null
  timezone: string
  period_times: PeriodTime[]
  entries: CourseEntryDraft[]
  parse_messages: string[]
  replace_table_id: string | null
  base_table_revision: number | null
  confirmed_table_id: string | null
  confirmed_table_revision: number | null
  created_at: string
  updated_at: string
  expires_at: string
  validation_errors: string[]
}

export interface CourseTable {
  table_id: string
  revision: number
  term_name: string
  first_week_start: string
  timezone: string
  period_times: PeriodTime[]
  entries: CourseEntryDraft[]
  schedule_item_count: number
  created_at: string
  updated_at: string
}

export interface CourseDraftPatch {
  term_name?: string
  first_week_start?: string | null
  timezone?: string
  period_times?: PeriodTime[]
  entries?: CourseEntryDraft[]
}

export interface CourseDraftUpdateRequest extends CourseDraftPatch {
  expected_revision: number
}

export interface CourseManualDraftRequest {
  term_name: string
  first_week_start: string | null
  timezone: string
  period_times: PeriodTime[]
  entries: CourseEntryDraft[]
}

export interface CourseConfirmResponse {
  table: CourseTable
  created: boolean
}

export interface ScheduleRemovedResponse {
  removed: boolean
}

/* ------------------------------ 规划工作流 ------------------------------ */

export type PlanningStage = 'not_started' | 'awaiting_input' | 'interrupted' | 'finished'
export type WaitingType =
  | 'candidate_selection'
  | 'communication_confirmation'
  | 'recruiter_reply'
  | 'registration_confirmation'
export type PlanningOutcome = 'registered' | 'manual_review' | 'rejected' | 'invalid'
export type DecisionOutcome = 'no_conflict' | 'candidates_found' | 'manual_required'
export type ConfirmationDecision = 'approved' | 'rejected'
export type RecruiterReplyType = 'accept' | 'reject' | 'propose_new_time'

export interface TargetSchedule {
  title: string
  kind: ScheduleKind
  time_range: TimeRange
}

export interface CandidateOption {
  candidate_id: string
  rank: number
  start: string
  end: string
  duration_minutes: number
}

export interface RegistrationSlot {
  start: string
  end: string
  duration_minutes: number
}

export interface RegistrationConfirmationRequestView {
  kind: 'registration_confirmation'
  task_id: string
  plan_version: number
  title: string
  schedule_kind: ScheduleKind
  start: string
  end: string
  duration_minutes: number
  source: 'no_conflict' | 'recruiter_accepted'
  message: string
}

export interface CandidateSelectionRequestView {
  kind: 'candidate_selection'
  task_id: string
  plan_version: number
  candidates: CandidateOption[]
  conflict_details: string[]
  message: string
}

export interface CommunicationConfirmationRequestView {
  kind: 'communication_confirmation'
  task_id: string
  plan_version: number
  title: string
  candidate: CandidateOption
  simulated: true
  channel: 'simulated'
  message: string
}

export interface RecruiterReplyRequestView {
  kind: 'recruiter_reply'
  task_id: string
  plan_version: number
  communication_id: string
  candidate: CandidateOption
  simulated: true
  message: string
}

export type PlanningConfirmationRequest =
  | RegistrationConfirmationRequestView
  | CandidateSelectionRequestView
  | CommunicationConfirmationRequestView
  | RecruiterReplyRequestView

export interface SimulatedRescheduleCommunication {
  communication_id: string
  task_id: string
  plan_version: number
  title: string
  candidate: CandidateOption
  simulated: true
  channel: 'simulated'
  real_email_sent: false
  content: string
  recorded_at: string
}

export interface PlanningRun {
  task_id: string
  stage: PlanningStage
  plan_version: number
  replan_count: number
  decision_outcome: DecisionOutcome | null
  target: TargetSchedule | null
  waiting_type: WaitingType | null
  outcome: PlanningOutcome | null
  request: PlanningConfirmationRequest | null
  candidates: CandidateOption[]
  conflict_details: string[]
  manual_reasons: string[]
  selected_candidate_id: string | null
  recruiter_accepted_slot: RegistrationSlot | null
  registration_slot: RegistrationSlot | null
  registration_source: string
  simulated_communication: SimulatedRescheduleCommunication | null
  registered_item_id: string | null
  registered_at: string | null
  pending_nodes: string[]
  invalid_reason: string
  note: string
  schedule_written: boolean
  registration_recorded: boolean
  checkpoint_error: string
}

export interface PlanningTaskLink {
  account_id: string
  mailbox: string
  event_id: string
  source_message_id: string
  event_index: number
  event_type: string
}

export interface PlanningTaskView {
  task_id: string
  target: TargetSchedule
  candidate_windows: TimeRange[]
  created_at: string
  updated_at: string
  link: PlanningTaskLink | null
  run: PlanningRun | null
  error: string
}

export interface PlanningCreateRequest {
  event_id: string
  title: string
  start: string
  end: string
  candidate_windows: TimeRange[]
  buffer_minutes: number
  confirmed: boolean
}

export interface PlanningChooseRequest {
  plan_version: number
  candidate_id: string
  confirmed: boolean
}

export interface PlanningDecisionRequest {
  plan_version: number
  decision: ConfirmationDecision
  acknowledged: boolean
}

export interface PlanningReplyRequest {
  plan_version: number
  communication_id: string
  reply_type: RecruiterReplyType
  proposed_time?: TimeRange | null
  confirmed: boolean
}

/* ------------------------------ 工作区与请求 ------------------------------ */

export type MailEventCategory =
  | 'needs_review'
  | 'ready_to_plan'
  | 'waiting_confirmation'
  | 'completed'
  | 'expired'
  | 'informational'
  | 'unavailable'

export interface MailEventDispositionView {
  event_id: string
  category: MailEventCategory
  label: string
  can_plan: boolean
  reason: string
  task_id: string | null
}

export interface ScheduleSummary {
  today_count: number
  week_interview_count: number
  pending_count: number
  pending_mail_count: number
  pending_planning_count: number
  planning_status_error_count: number
  conflict_count: number
}

export interface VisionStatusView {
  configured: boolean
  supported: boolean
  message: string
}

export interface AssistantHandoffView {
  prompt: string
  requires_schedule_authorization: boolean
  auto_sent: boolean
}

export interface ScheduleMutationView {
  item: ScheduleItem
  conflicts: ConflictResult[]
}

export interface ScheduleWorkspaceView {
  server_time: string
  timezone: string
  range: TimeRange
  items: ScheduleItem[]
  conflicts: ConflictResult[]
  summary: ScheduleSummary
  upcoming: ScheduleItem[]
  course_table: CourseTable | null
  mail: MailWorkspaceView
  event_states: MailEventDispositionView[]
  planning: PlanningTaskView[]
  vision: VisionStatusView
  notices: string[]
}

export interface ScheduleCreateRequest {
  title: string
  kind: ScheduleKind
  flexibility: ScheduleFlexibility
  start: string
  end: string
  location: string
  note: string
}

export interface ScheduleUpdateRequest {
  title?: string
  kind?: ScheduleKind
  flexibility?: ScheduleFlexibility
  start?: string
  end?: string
  location?: string
  note?: string
  expected_updated_at?: string
}

export interface FreeSlotsRequest {
  start: string
  end: string
  min_minutes: number
  buffer_minutes: number
}

export interface WorkspaceRangeRequest {
  start: string
  end: string
}

export interface AssistantHandoffRequest {
  item_id?: string
  task_id?: string
  request?: string
}

/* ------------------------------ 表单辅助类型 ------------------------------ */

export interface CourseEntryForm {
  entry_id: string
  course_name: string
  weekday: string
  start_time: string
  end_time: string
  start_period: string
  end_period: string
  location: string
  start_week: string
  end_week: string
  week_pattern: WeekPattern
  specific_weeks_text: string
}

export interface CoursePeriodForm {
  period: string
  start_time: string
  end_time: string
}

export interface CourseDraftForm {
  term_name: string
  first_week_start: string
  timezone: string
  period_times: CoursePeriodForm[]
  entries: CourseEntryForm[]
}

export interface ScheduleItemFormPayload {
  title: string
  kind: ScheduleKind
  flexibility: ScheduleFlexibility
  start: string
  end: string
  location: string
  note: string
}

/* ------------------------------ 控制器接口 ------------------------------ */

export interface ScheduleWorkspaceController {
  workspace: Ref<ScheduleWorkspaceView | null>
  loading: Ref<boolean>
  busyAction: Ref<string | null>
  error: Ref<string>
  notice: Ref<string>
  isMock: boolean
  loadWorkspace: (range?: WorkspaceRangeRequest | null) => Promise<boolean>
  refreshWorkspace: () => Promise<boolean>
  clearFeedback: () => void
  createItem: (payload: ScheduleCreateRequest) => Promise<boolean>
  updateItem: (itemId: string, payload: ScheduleUpdateRequest) => Promise<boolean>
  deleteItem: (itemId: string, expectedUpdatedAt: string) => Promise<boolean>
  syncMail: () => Promise<MailSyncResult | null>
  extractMail: (message: MailMessageView, consented: boolean) => Promise<boolean>
  importCourseFile: (file: File) => Promise<CourseDraft | null>
  importCourseScreenshot: (file: File, consented: boolean) => Promise<CourseDraft | null>
  createManualDraft: (payload: CourseManualDraftRequest) => Promise<CourseDraft | null>
  reloadCourseDraft: (draftId: string) => Promise<CourseDraft | null>
  saveCourseDraft: (draftId: string, payload: CourseDraftUpdateRequest) => Promise<CourseDraft | null>
  confirmCourseDraft: (draftId: string, expectedRevision: number, acknowledged: boolean) => Promise<CourseConfirmResponse | null>
  cancelCourseDraft: (draftId: string, expectedRevision: number) => Promise<CourseDraft | null>
  removeCourseTable: (tableId: string, expectedRevision: number, acknowledged: boolean) => Promise<boolean>
  findFreeSlots: (payload: FreeSlotsRequest) => Promise<FreeSlotResponse | null>
  generatePreparationPlan: (payload: PreparationPlanRequest) => Promise<PreparationPlanView | null>
  createPlanningTask: (payload: PlanningCreateRequest) => Promise<PlanningTaskView | null>
  getPlanningTask: (taskId: string) => Promise<PlanningTaskView | null>
  startPlanningTask: (taskId: string, confirmed: boolean) => Promise<PlanningTaskView | null>
  chooseCandidate: (taskId: string, planVersion: number, candidateId: string, confirmed: boolean) => Promise<PlanningTaskView | null>
  decideCommunication: (taskId: string, planVersion: number, decision: ConfirmationDecision, acknowledged: boolean) => Promise<PlanningTaskView | null>
  decideRegistration: (taskId: string, planVersion: number, decision: ConfirmationDecision, acknowledged: boolean) => Promise<PlanningTaskView | null>
  submitReply: (taskId: string, planVersion: number, communicationId: string, replyType: RecruiterReplyType, proposedTime: TimeRange | null, confirmed: boolean) => Promise<PlanningTaskView | null>
  resumePlanningTask: (taskId: string, confirmed: boolean) => Promise<PlanningTaskView | null>
  assistantHandoff: (payload: AssistantHandoffRequest) => Promise<AssistantHandoffView | null>
  courseTemplateUrl: (format: 'xlsx' | 'csv') => string
  downloadCourseTemplate: (format: 'xlsx' | 'csv') => void
}

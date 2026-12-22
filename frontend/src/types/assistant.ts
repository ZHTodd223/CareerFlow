export type DataScope = 'resume' | 'applications' | 'recruitment_emails' | 'schedule' | 'material_generation'
export type AuthorizationStatus = 'none' | 'pending' | 'authorized' | 'denied'
export type AuthorizationDecision = 'allowed' | 'denied'

export interface AuthorizationState {
  scope: DataScope
  status: AuthorizationStatus
  purpose: string
  scopeNote: string
  requestedAt?: string
  decidedAt?: string
  /** Incremented on every grant/revoke so stale tasks can detect a change. */
  revision: number
}

export type AuthorizationsByScope = Record<DataScope, AuthorizationState>

export type AssistantIconName = 'search' | 'resume' | 'calendar' | 'application' | 'email' | 'progress' | 'sparkles' | 'check'

export interface DataScopeMeta {
  label: string
  description: string
  purpose: string
  scopeNote: string
  icon: AssistantIconName
}

export interface QuickTask {
  id: string
  title: string
  subtitle: string
  prompt: string
  icon: AssistantIconName
  tone: 'indigo' | 'teal' | 'amber' | 'rose'
}

export interface TextBlock {
  id: string
  type: 'text'
  content: string
}

export type ToolRunStatus = 'running' | 'completed' | 'failed' | 'denied'

export interface ToolRunBlock {
  id: string
  type: 'tool'
  name: string
  icon: AssistantIconName
  description: string
  status: ToolRunStatus
  summary: string
  error?: string
  toolCallId?: string
  resultStatus?: string
  authorizationState?: string
  /** Authorisation scope required by this tool, used to show the current decision. */
  scope?: DataScope
}

export interface AuthorizationBlock {
  id: string
  type: 'authorization'
  scope: DataScope
}

export type ApprovalStatus = 'pending' | 'approved' | 'rejected'

export type ApprovalExecutionStatus =
  | 'awaiting_decision'
  | 'approved_not_executed'
  | 'resumable'
  | 'executed'
  | 'rejected'
  | 'invalid'
  | 'unknown'
  | 'unavailable'
  | 'missing'

export interface ApprovalBlock {
  id: string
  type: 'approval'
  /** Stable id of the simulated business approval; card ids stay unique per message. */
  approvalKey: string
  jobTitle: string
  company: string
  location: string
  materialVersion: string
  status: ApprovalStatus
  decidedAt?: string
  resultNote?: string
  applicationId?: string
  materialId?: string
  taskStage?: string
  /** 后端推导的审批执行状态；Mock 块可省略。 */
  executionStatus?: ApprovalExecutionStatus
  /** 仅后端确有 channel=simulated 的有效业务回执时为 true。 */
  receiptValid?: boolean
  canResume?: boolean
  staleReason?: string
  checkpointError?: string
  receiptChannel?: string
  receiptSubmittedAt?: string
  receiptMessage?: string
}

export interface JobMatchItem {
  id: string
  title: string
  company: string
  location: string
  skills: string[]
  basis: string[]
  checks: string[]
}

export interface JobMatchBlock {
  id: string
  type: 'job_matches'
  items: JobMatchItem[]
  eyebrow?: string
  title?: string
  badge?: string
  badgeVariant?: 'brand' | 'amber' | 'rose' | 'teal' | 'secondary' | 'outline'
  note?: string
}

export interface ScheduleConflictItem {
  id: string
  title: string
  items: string[]
  timeRange: string
  suggestion: string
}

export interface ScheduleConflictBlock {
  id: string
  type: 'schedule_conflicts'
  conflicts: ScheduleConflictItem[]
  eyebrow?: string
  title?: string
  badge?: string
  badgeVariant?: 'brand' | 'amber' | 'rose' | 'teal' | 'secondary' | 'outline'
  slots?: ScheduleSlot[]
  windowText?: string
  emptyMessage?: string
  note?: string
}

export interface ScheduleSlot {
  id: string
  start: string
  end: string
  durationSeconds: number
}

export interface MaterialDraftBlock {
  id: string
  type: 'material_draft'
  materialType: string
  version: string
  factualBasis: string[]
  itemsToVerify: string[]
  preview: string
  eyebrow?: string
  title?: string
  badge?: string
  badgeVariant?: 'brand' | 'amber' | 'rose' | 'teal' | 'secondary' | 'outline'
  note?: string
}

export interface StructuredResultItem {
  id: string
  title: string
  subtitle?: string
  lines: string[]
}

export interface StructuredResultBlock {
  id: string
  type: 'structured_result'
  eyebrow?: string
  title: string
  badge?: string
  badgeVariant?: 'brand' | 'amber' | 'rose' | 'teal' | 'secondary' | 'outline'
  items: StructuredResultItem[]
  emptyMessage?: string
  note?: string
}

export type MessageBlock =
  | TextBlock
  | ToolRunBlock
  | AuthorizationBlock
  | ApprovalBlock
  | JobMatchBlock
  | ScheduleConflictBlock
  | MaterialDraftBlock
  | StructuredResultBlock

export type MessageRole = 'user' | 'assistant'
export type MessageStatus = 'generating' | 'complete' | 'failed' | 'cancelled'

export type ScenarioId = 'job_search' | 'schedule_conflict' | 'application_approval' | 'resume_material' | 'email_check' | 'general'

export type RetryContext =
  | { kind: 'prompt'; prompt: string }
  | {
      kind: 'authorization'
      scope: DataScope
      scenario: ScenarioId
      sourcePrompt: string
      /** Only affects the copy shown; execution always re-reads live state. */
      deniedNow?: boolean
    }

export interface ChatMessage {
  id: string
  role: MessageRole
  createdAt: string
  status: MessageStatus
  blocks: MessageBlock[]
  retryContext?: RetryContext
  errorMessage?: string
}

export interface PendingAuthorization {
  id: string
  assistantMessageId: string
  scenario: ScenarioId
  scope: DataScope
  sourcePrompt: string
  /** Authorization request this pending turn belongs to; revocation invalidates it. */
  requestId: string
}

export interface ApprovalBusinessEvent {
  id: string
  type: 'approval'
  /** Business approval id shared by every card that references the same item. */
  approvalId: string
  /** Card that produced the decision, for traceability only. */
  blockId?: string
  decision: 'approved' | 'rejected'
  createdAt: string
}

export interface AuthorizationBusinessEvent {
  id: string
  type: 'authorization'
  scope: DataScope
  decision: 'allowed' | 'denied' | 'revoked'
  createdAt: string
}

export type BusinessEvent = AuthorizationBusinessEvent | ApprovalBusinessEvent

export interface AssistantConversation {
  id: string
  title: string
  createdAt: string
  updatedAt: string
  messages: ChatMessage[]
  authorizations: AuthorizationsByScope
  events: BusinessEvent[]
  pendingTurn: PendingAuthorization | null
}

export interface AssistantWorkspaceState {
  conversations: AssistantConversation[]
  activeConversationId: string
}

export type HistoryGroupId = 'today' | 'yesterday' | 'week' | 'earlier'

export interface HistoryGroup {
  id: HistoryGroupId
  label: string
  conversations: AssistantConversation[]
}

export type DataScope = 'resume' | 'applications' | 'recruitment_emails' | 'schedule'
export type AuthorizationStatus = 'none' | 'pending' | 'authorized' | 'denied'
export type AuthorizationDecision = 'allowed' | 'denied'

export interface AuthorizationState {
  scope: DataScope
  status: AuthorizationStatus
  purpose: string
  scopeNote: string
  requestedAt?: string
  decidedAt?: string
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

export type ToolRunStatus = 'running' | 'completed' | 'failed'

export interface ToolRunBlock {
  id: string
  type: 'tool'
  name: string
  icon: AssistantIconName
  description: string
  status: ToolRunStatus
  summary: string
  error?: string
}

export interface AuthorizationBlock {
  id: string
  type: 'authorization'
  scope: DataScope
}

export type ApprovalStatus = 'pending' | 'approved' | 'rejected'

export interface ApprovalBlock {
  id: string
  type: 'approval'
  jobTitle: string
  company: string
  location: string
  materialVersion: string
  status: ApprovalStatus
  decidedAt?: string
  resultNote?: string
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
}

export interface MaterialDraftBlock {
  id: string
  type: 'material_draft'
  materialType: string
  version: string
  factualBasis: string[]
  itemsToVerify: string[]
  preview: string
}

export type MessageBlock =
  | TextBlock
  | ToolRunBlock
  | AuthorizationBlock
  | ApprovalBlock
  | JobMatchBlock
  | ScheduleConflictBlock
  | MaterialDraftBlock

export type MessageRole = 'user' | 'assistant'
export type MessageStatus = 'generating' | 'complete' | 'failed' | 'cancelled'

export type ScenarioId = 'job_search' | 'schedule_conflict' | 'application_approval' | 'resume_material' | 'email_check' | 'general'

export type RetryContext =
  | { kind: 'prompt'; prompt: string }
  | {
      kind: 'authorization'
      scope: DataScope
      decision: AuthorizationDecision
      scenario: ScenarioId
      sourcePrompt: string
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
}

export interface ApprovalBusinessEvent {
  id: string
  type: 'approval'
  approvalId: string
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

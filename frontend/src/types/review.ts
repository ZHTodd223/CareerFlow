/** P6-C7 求职复盘 DTO：与 FastAPI 白名单响应一一对应；不提交完整业务对象。 */
import type { ApplicationStatus, FeedbackSource } from './applications'
import type { RecruitType } from './jobs'

export type ReviewRange = '7d' | '30d' | 'all'
export type ReviewStatus = 'ok' | 'needs_review' | 'insufficient_data' | 'failed'
export type ReviewEvidenceSource = 'feedback' | 'status_history' | 'job' | 'resume' | 'application'

export interface ReviewResumeSummary {
  version_id: string
  version_number: number
  filename: string
  confirmed_at: string
  skill_count: number
  project_count: number
}

export interface ReviewApplicationOption {
  application_id: string
  job_title: string
  company: string
  cities: string[]
  status: ApplicationStatus
  created_at: string
  updated_at: string
  resume_confirmed_at: string | null
  note: string
  feedback_count: number
  status_event_count: number
  has_usable_evidence: boolean
}

export interface ReviewFeedbackItem {
  feedback_id: string
  application_id: string
  job_title: string
  company: string
  application_status: ApplicationStatus
  source: FeedbackSource
  content: string
  related_status: ApplicationStatus | null
  occurred_at: string
  created_at: string
}

export interface ReviewOverviewStatistics {
  application_count: number
  status_counts: Record<string, number>
  interviewing_count: number
  offered_count: number
  feedback_count: number
  recruiter_feedback_count: number
  feedback_source_counts: Record<string, number>
  applications_without_feedback: number
  status_change_count: number
}

export interface ReviewOverview {
  range: ReviewRange
  range_start: string | null
  range_end: string
  generated_at: string
  statistics: ReviewOverviewStatistics
  applications: ReviewApplicationOption[]
  feedbacks: ReviewFeedbackItem[]
  active_resume: ReviewResumeSummary | null
  total_application_count: number
  warnings: string[]
  applications_truncated: boolean
  feedbacks_truncated: boolean
}

export interface ReviewSelectionItem {
  application_id: string
  job_title: string
  company: string
  status: ApplicationStatus
  created_at: string
  updated_at: string
  resume_confirmed_at: string | null
  feedback_count: number
  status_event_count: number
  has_usable_evidence: boolean
}

export interface ReviewPreparation {
  application_ids: string[]
  items: ReviewSelectionItem[]
  active_resume: ReviewResumeSummary | null
  consent_digest: string
  application_count: number
  feedback_count: number
  status_history_count: number
  note_count: number
  usable_evidence_count: number
  insufficient_data: boolean
  insufficient_reason: string | null
  generated_at: string
}

export interface ReviewEvidenceRef {
  source: ReviewEvidenceSource
  reference: string
  quote: string
}

export interface ReviewFinding {
  statement: string
  evidence: ReviewEvidenceRef[]
}

export interface ReviewHypothesis {
  statement: string
  basis: string
  how_to_verify: string
}

export interface ResumeAdvice {
  advice: string
  reason: string
}

export interface SearchSuggestion {
  suggestion_id: string
  keyword: string | null
  cities: string[]
  recruit_types: RecruitType[]
  rationale: string
  evidence: ReviewEvidenceRef[]
}

export interface ReviewAnalysis {
  summary: string
  findings: ReviewFinding[]
  hypotheses: ReviewHypothesis[]
  resume_advice: ResumeAdvice[]
  search_suggestions: SearchSuggestion[]
  missing_information: string[]
}

export interface ReviewStatistics {
  application_count: number
  status_counts: Record<string, number>
  status_change_count: number
  feedback_count: number
  feedback_source_counts: Record<string, number>
  applications_without_feedback: number
}

export interface JobSearchReview {
  status: ReviewStatus
  message: string
  application_ids: string[]
  statistics: ReviewStatistics
  resume_confirmed_at: string | null
  resume_version_notes: string[]
  analysis: ReviewAnalysis | null
  issues: string[]
  reviewed_at: string | null
  disclaimer: string
}

export interface ReviewEvidenceDetail {
  source: ReviewEvidenceSource
  reference: string
  source_label: string
  record_title: string
  original_text: string
  context_label: string
  occurred_at: string | null
  is_current_resume: boolean
  note: string
}

export interface ReviewRunResponse {
  review: JobSearchReview
  consent_digest: string
  resume: ReviewResumeSummary | null
  is_current: boolean
  stale_reasons: string[]
  evidence: ReviewEvidenceDetail[]
  verified_at: string
}

export interface FeedbackCreatePayload {
  application_id: string
  content: string
  source: FeedbackSource
  related_status: ApplicationStatus | null
  occurred_at?: string
}

export interface ReviewController {
  isMock: boolean
  overview: ReviewOverview | null
  overviewLoading: boolean
  overviewError: string
  preparation: ReviewPreparation | null
  preparationLoading: boolean
  preparationError: string
  generating: boolean
  submittingFeedback: boolean
  error: string
  errorCode: string
  notice: string
  reviewResult: ReviewRunResponse | null
  loadOverview: (range: ReviewRange) => Promise<boolean>
  prepareReview: (applicationIds: string[]) => Promise<ReviewPreparation | null>
  generateReview: (applicationIds: string[], consentDigest: string) => Promise<ReviewRunResponse | null>
  recordFeedback: (payload: FeedbackCreatePayload) => Promise<boolean>
  clearReviewResult: () => void
  clearPreparation: () => void
  clearFeedback: () => void
}

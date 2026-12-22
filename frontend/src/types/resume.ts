/** 与 FastAPI `/api/resumes/*` 白名单 DTO 对齐的简历类型。 */
export interface EvidenceFact {
  value: string
  evidence: string
}

export interface Skill {
  name: string
  evidence: string
}

export interface ProjectExperience {
  name: string
  description: string
  tech_stack: string[]
  evidence: string
}

export interface ConflictStatement {
  value: string
  evidence: string
}

export interface ResumeConflict {
  field: string
  statements: ConflictStatement[]
  note: string
}

export interface ResumeProfile {
  name: EvidenceFact
  school: EvidenceFact
  major: EvidenceFact
  grade: EvidenceFact
  work_experience_years: EvidenceFact
  skills: Skill[]
  projects: ProjectExperience[]
  conflicts: ResumeConflict[]
}

export interface JobPreferences {
  target_roles: string[]
  target_cities: string[]
  availability: string
  evidence: Record<string, string>
}

export interface ResumeIssue {
  path: string
  message: string
  value: string
  evidence: string
}

export interface ResumeSnapshot {
  profile: ResumeProfile
  preferences: JobPreferences
  user_fields: string[]
  confirmed_at: string
}

export interface ResumeDraft {
  filename: string
  page_count: number
  revision: number
  extracted: boolean
  updated_at: string
  profile: ResumeProfile
  preferences: JobPreferences
  issues: ResumeIssue[]
  user_fields: string[]
  matches_active: boolean
}

export interface ResumeVersionSummary {
  version_id: string
  version_number: number
  filename: string
  confirmed_at: string
  is_active: boolean
  skill_count: number
  project_count: number
}

export interface ResumeVersionDetail extends ResumeVersionSummary {
  page_count: number
  source_revision: number
  snapshot: ResumeSnapshot
}

export interface ResumeWorkspace {
  draft: ResumeDraft | null
  active: ResumeVersionDetail | null
  draft_matches_active: boolean
  version_count: number
}

export interface ResumePage {
  page: number
  total_pages: number
  text: string
}

export type ResumeTabKey = 'basic' | 'education' | 'skills' | 'projects' | 'other'
export type EvidenceStatus = 'extracted' | 'user' | 'empty'

export interface EvidenceSelection {
  key: string
  label: string
  path: string
  evidence: string
  status: EvidenceStatus
  tab: ResumeTabKey
}

export interface ResumeWorkspaceController {
  workspace: import('vue').Ref<ResumeWorkspace | null>
  versions: import('vue').Ref<ResumeVersionSummary[]>
  loading: import('vue').Ref<boolean>
  busyAction: import('vue').Ref<string | null>
  error: import('vue').Ref<string>
  notice: import('vue').Ref<string>
  isMock: boolean
  loadWorkspace: () => Promise<boolean>
  uploadResume: (file: File) => Promise<boolean>
  extractDraft: (consented: boolean) => Promise<boolean>
  saveDraft: (
    profile: ResumeProfile,
    preferences: JobPreferences,
    expectedRevision: number,
  ) => Promise<boolean>
  confirmDraft: (acknowledged: boolean, expectedRevision: number) => Promise<boolean>
  loadVersions: () => Promise<boolean>
  getVersion: (versionId: string) => Promise<ResumeVersionDetail | null>
  getPage: (page: number, revision: number) => Promise<ResumePage | null>
  sourceUrl: (updatedAt: string, revision: number) => string | null
  clearFeedback: () => void
}

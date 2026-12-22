import type {
  EvidenceSelection,
  JobPreferences,
  ResumeDraft,
  ResumeProfile,
  ResumeTabKey,
} from '@/types/resume'

export function cloneResume<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

export function emptyResumeProfile(): ResumeProfile {
  return {
    name: { value: '', evidence: '' },
    school: { value: '', evidence: '' },
    major: { value: '', evidence: '' },
    grade: { value: '', evidence: '' },
    work_experience_years: { value: '', evidence: '' },
    skills: [],
    projects: [],
    conflicts: [],
  }
}

export function emptyJobPreferences(): JobPreferences {
  return { target_roles: [], target_cities: [], availability: '', evidence: {} }
}

const dateTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

export function formatResumeDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return dateTimeFormatter.format(date)
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

export const SCALAR_FIELD_LABELS: Record<string, string> = {
  name: '姓名',
  school: '学校',
  major: '专业',
  grade: '年级 / 学历信息',
  work_experience_years: '工作年限',
}

export const PREFERENCE_FIELD_LABELS: Record<string, string> = {
  target_roles: '求职方向',
  target_cities: '意向城市',
  availability: '到岗时间',
}

export function isUserField(draft: ResumeDraft, path: string): boolean {
  if (draft.user_fields.includes(path)) return true
  if (path.startsWith('profile.skills')) return draft.user_fields.includes('profile.skills')
  if (path.startsWith('profile.projects')) return draft.user_fields.includes('profile.projects')
  return false
}

export function evidenceStatus(
  draft: ResumeDraft,
  path: string,
  evidence: string,
  hasValue: boolean,
): EvidenceSelection['status'] {
  if (evidence.trim()) return 'extracted'
  if (isUserField(draft, path) || hasValue) return 'user'
  return 'empty'
}

export function selectionForField(
  draft: ResumeDraft,
  field: 'name' | 'school' | 'major' | 'grade' | 'work_experience_years',
  tab: ResumeTabKey,
): EvidenceSelection {
  const fact = draft.profile[field]
  const path = `profile.${field}`
  return {
    key: path,
    label: SCALAR_FIELD_LABELS[field] ?? field,
    path,
    evidence: fact.evidence,
    status: evidenceStatus(draft, path, fact.evidence, Boolean(fact.value.trim())),
    tab,
  }
}

export function selectionForSkill(draft: ResumeDraft, index: number): EvidenceSelection {
  const skill = draft.profile.skills[index]
  const path = `profile.skills.${index}`
  return {
    key: path,
    label: `专业技能 · ${skill?.name || '未命名技能'}`,
    path,
    evidence: skill?.evidence ?? '',
    status: evidenceStatus(draft, path, skill?.evidence ?? '', Boolean(skill?.name.trim())),
    tab: 'skills',
  }
}

export function selectionForProject(draft: ResumeDraft, index: number): EvidenceSelection {
  const project = draft.profile.projects[index]
  const path = `profile.projects.${index}`
  return {
    key: path,
    label: `项目经历 · ${project?.name || '未命名项目'}`,
    path,
    evidence: project?.evidence ?? '',
    status: evidenceStatus(draft, path, project?.evidence ?? '', Boolean(project?.name.trim())),
    tab: 'projects',
  }
}

export function selectionForPreference(
  draft: ResumeDraft,
  field: 'target_roles' | 'target_cities' | 'availability',
): EvidenceSelection {
  const preferences = draft.preferences
  const evidence = preferences.evidence[field] ?? ''
  const value = preferences[field]
  const hasValue = Array.isArray(value) ? value.length > 0 : Boolean(String(value).trim())
  const path = `preferences.${field}`
  return {
    key: path,
    label: PREFERENCE_FIELD_LABELS[field] ?? field,
    path,
    evidence,
    status: evidenceStatus(draft, path, evidence, hasValue),
    tab: 'basic',
  }
}

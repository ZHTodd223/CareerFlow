import type {
  JobPreferences,
  ProjectExperience,
  ResumeConflict,
  ResumeDraft,
  ResumeProfile,
  ResumeSnapshot,
  ResumeVersionDetail,
  ResumeWorkspace,
  Skill,
} from '@/types/resume'

export const MOCK_PAGE_TEXTS: string[] = [
  [
    '合成演示简历 · 以下为 OfferPilot Mock 模式虚构数据，不代表真实个人',
    '姓名：林知夏（合成）',
    '求职方向：AI 应用开发实习生',
    '意向城市：杭州、上海',
    '到岗时间：2027年7月',
    '教育背景',
    '青禾理工大学 · 计算机科学与技术 · 大三',
    '2024.09 – 2028.06',
    '专业技能',
    'Python、SQL、Git、Linux',
    '工作经历年限：暂无明确信息',
  ].join('\n'),
  [
    '项目经历',
    '课程问答助手',
    '技术栈：Python、LangChain、Chroma、Streamlit',
    '为课程资料实现检索问答原型，负责文本清洗与检索测试，使用 Git 管理代码。',
    '实验数据整理脚本',
    '技术栈：Python、SQL、Linux',
    '编写课程实验数据整理脚本，将 CSV 文件中的重复记录合并后写入 SQLite。',
    '其他经历',
    'Mock 模式不包含真实工作或实习经历字段，未填写项保持未知。',
  ].join('\n'),
]

const PROJECT_ONE_EVIDENCE = MOCK_PAGE_TEXTS[1]
  .split('\n')
  .slice(1, 4)
  .join('\n')

const PROJECT_TWO_EVIDENCE = MOCK_PAGE_TEXTS[1]
  .split('\n')
  .slice(4, 7)
  .join('\n')

export function cloneResume<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

export function emptyProfile(): ResumeProfile {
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

export function emptyPreferences(): JobPreferences {
  return { target_roles: [], target_cities: [], availability: '', evidence: {} }
}

export function createMockProfile(): ResumeProfile {
  return {
    name: { value: '林知夏（合成）', evidence: '姓名：林知夏（合成）' },
    school: { value: '青禾理工大学', evidence: '青禾理工大学 · 计算机科学与技术 · 大三' },
    major: { value: '计算机科学与技术', evidence: '青禾理工大学 · 计算机科学与技术 · 大三' },
    grade: { value: '大三', evidence: '青禾理工大学 · 计算机科学与技术 · 大三' },
    work_experience_years: { value: '', evidence: '' },
    skills: [
      { name: 'Python', evidence: 'Python、SQL、Git、Linux' },
      { name: 'SQL', evidence: 'Python、SQL、Git、Linux' },
      { name: 'Git', evidence: 'Python、SQL、Git、Linux' },
      { name: 'Linux', evidence: 'Python、SQL、Git、Linux' },
    ],
    projects: [
      {
        name: '课程问答助手',
        description: '为课程资料实现检索问答原型，负责文本清洗与检索测试，使用 Git 管理代码。',
        tech_stack: ['Python', 'LangChain', 'Chroma', 'Streamlit'],
        evidence: PROJECT_ONE_EVIDENCE,
      },
      {
        name: '实验数据整理脚本',
        description: '编写课程实验数据整理脚本，将 CSV 文件中的重复记录合并后写入 SQLite。',
        tech_stack: ['Python', 'SQL', 'Linux'],
        evidence: PROJECT_TWO_EVIDENCE,
      },
    ],
    conflicts: [],
  }
}

export function createMockPreferences(): JobPreferences {
  const lines = MOCK_PAGE_TEXTS[0].split('\n')
  return {
    target_roles: ['AI 应用开发实习生'],
    target_cities: ['杭州', '上海'],
    availability: '2027年7月',
    evidence: {
      target_roles: lines[2],
      target_cities: lines[3],
      availability: lines[4],
    },
  }
}

export function mockFingerprint(
  profile: ResumeProfile,
  preferences: JobPreferences,
  userFields: string[],
): string {
  return JSON.stringify({
    profile,
    preferences,
    user_fields: [...userFields].sort(),
  })
}

export interface MockResumeState {
  workspace: ResumeWorkspace
  versions: ResumeVersionDetail[]
}

export function createMockResumeState(): MockResumeState {
  const filename = '林知夏_合成演示简历.pdf'
  const confirmedAt = '2026-12-20T08:00:00+00:00'
  const profile = createMockProfile()
  const preferences = createMockPreferences()
  const snapshot: ResumeSnapshot = {
    profile: cloneResume(profile),
    preferences: cloneResume(preferences),
    user_fields: [],
    confirmed_at: confirmedAt,
  }
  const version: ResumeVersionDetail = {
    version_id: 'mock-resume-v1',
    version_number: 1,
    filename,
    confirmed_at: confirmedAt,
    is_active: true,
    skill_count: profile.skills.length,
    project_count: profile.projects.length,
    page_count: MOCK_PAGE_TEXTS.length,
    source_revision: 1,
    snapshot,
  }
  const draft: ResumeDraft = {
    filename,
    page_count: MOCK_PAGE_TEXTS.length,
    revision: 1,
    extracted: true,
    updated_at: confirmedAt,
    profile: cloneResume(profile),
    preferences: cloneResume(preferences),
    issues: [],
    user_fields: [],
    matches_active: true,
  }
  return {
    workspace: {
      draft,
      active: version,
      draft_matches_active: true,
      version_count: 1,
    },
    versions: [cloneResume(version)],
  }
}

export function createMockUploadedDraft(filename: string, revision: number, now: string): ResumeDraft {
  return {
    filename,
    page_count: MOCK_PAGE_TEXTS.length,
    revision,
    extracted: false,
    updated_at: now,
    profile: emptyProfile(),
    preferences: emptyPreferences(),
    issues: [],
    user_fields: [],
    matches_active: false,
  }
}

const SCALAR_FIELDS = ['name', 'school', 'major', 'grade', 'work_experience_years'] as const
const PREFERENCE_FIELDS = ['target_roles', 'target_cities', 'availability'] as const

function mergeMockSkills(oldSkills: Skill[], incoming: Skill[]): { items: Skill[]; changed: boolean } {
  const used = new Set<number>()
  const items: Skill[] = []
  let changed = false
  for (const incomingSkill of incoming) {
    const name = incomingSkill.name.trim()
    if (!name) continue
    let evidence = ''
    let matched = false
    for (let index = 0; index < oldSkills.length; index += 1) {
      if (!used.has(index) && oldSkills[index].name === name) {
        evidence = oldSkills[index].evidence
        used.add(index)
        matched = true
        break
      }
    }
    if (!matched) changed = true
    items.push({ name, evidence })
  }
  if (JSON.stringify(items) !== JSON.stringify(oldSkills)) changed = true
  return { items, changed }
}

function mergeMockProjects(
  oldProjects: ProjectExperience[],
  incoming: ProjectExperience[],
): { items: ProjectExperience[]; changed: boolean } {
  const used = new Set<number>()
  const items: ProjectExperience[] = []
  let changed = false
  for (const incomingProject of incoming) {
    const name = incomingProject.name.trim()
    const description = incomingProject.description.trim()
    const techStack = incomingProject.tech_stack.map((item) => item.trim()).filter(Boolean)
    if (!name) {
      if (description || techStack.length) {
        throw new Error('项目名称不能为空，请补全名称或删除该项目行。')
      }
      continue
    }
    let evidence = ''
    let matched = false
    for (let index = 0; index < oldProjects.length; index += 1) {
      const old = oldProjects[index]
      const unchanged =
        old.name === name &&
        old.description === description &&
        JSON.stringify(old.tech_stack) === JSON.stringify(techStack)
      if (!used.has(index) && unchanged) {
        evidence = old.evidence
        used.add(index)
        matched = true
        break
      }
    }
    if (!matched) changed = true
    items.push({ name, description, tech_stack: techStack, evidence })
  }
  if (JSON.stringify(items) !== JSON.stringify(oldProjects)) changed = true
  return { items, changed }
}

export function applyMockDraftUpdate(
  draft: ResumeDraft,
  incomingProfile: ResumeProfile,
  incomingPreferences: JobPreferences,
  now: string,
): ResumeDraft {
  const oldProfile = draft.profile
  const oldPreferences = draft.preferences
  const newProfile = cloneResume(oldProfile)
  const newPreferences = cloneResume(oldPreferences)
  const userFields = new Set(draft.user_fields)
  let changed = false
  const changedScalarFields = new Set<string>()

  for (const field of SCALAR_FIELDS) {
    const value = incomingProfile[field].value.trim()
    if (value === oldProfile[field].value) continue
    newProfile[field] = { value, evidence: '' }
    userFields.add(`profile.${field}`)
    changedScalarFields.add(field)
    changed = true
  }
  newProfile.conflicts = (oldProfile.conflicts as ResumeConflict[]).filter(
    (conflict) => !changedScalarFields.has(conflict.field),
  )

  const skills = mergeMockSkills(oldProfile.skills, incomingProfile.skills)
  newProfile.skills = skills.items
  if (skills.changed) {
    userFields.add('profile.skills')
    changed = true
  }

  const projects = mergeMockProjects(oldProfile.projects, incomingProfile.projects)
  newProfile.projects = projects.items
  if (projects.changed) {
    userFields.add('profile.projects')
    changed = true
  }

  const nextEvidence: Record<string, string> = {}
  for (const field of PREFERENCE_FIELDS) {
    const oldValue = oldPreferences[field]
    const incomingValue = incomingPreferences[field]
    const value = Array.isArray(incomingValue)
      ? incomingValue.map((item) => item.trim()).filter(Boolean)
      : String(incomingValue).trim()
    if (JSON.stringify(value) === JSON.stringify(oldValue)) {
      ;(newPreferences as unknown as Record<string, unknown>)[field] = oldValue
      if (oldPreferences.evidence[field]) nextEvidence[field] = oldPreferences.evidence[field]
      continue
    }
    ;(newPreferences as unknown as Record<string, unknown>)[field] = value
    userFields.add(`preferences.${field}`)
    changed = true
  }
  newPreferences.evidence = nextEvidence

  if (!changed) return cloneResume(draft)
  return {
    ...cloneResume(draft),
    profile: newProfile,
    preferences: newPreferences,
    user_fields: [...userFields].sort(),
    extracted: true,
    matches_active: false,
    updated_at: now,
    revision: draft.revision + 1,
  }
}

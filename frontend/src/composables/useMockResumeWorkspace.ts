import { ref } from 'vue'
import {
  applyMockDraftUpdate,
  cloneResume,
  createMockResumeState,
  createMockPreferences,
  createMockProfile,
  createMockUploadedDraft,
  MOCK_PAGE_TEXTS,
  mockFingerprint,
} from '@/mocks/resume'
import type {
  JobPreferences,
  ResumeDraft,
  ResumePage,
  ResumeProfile,
  ResumeSnapshot,
  ResumeVersionDetail,
  ResumeVersionSummary,
  ResumeWorkspace,
  ResumeWorkspaceController,
} from '@/types/resume'

const MAX_MOCK_PDF_BYTES = 5 * 1024 * 1024

export function useMockResumeWorkspace(): ResumeWorkspaceController {
  let mockState = createMockResumeState()
  const workspace = ref<ResumeWorkspace | null>(null)
  const versions = ref<ResumeVersionSummary[]>([])
  const loading = ref(false)
  const busyAction = ref<string | null>(null)
  const error = ref('')
  const notice = ref('')

  function syncVersionSummaries(): void {
    versions.value = mockState.versions.map((version) => ({
      version_id: version.version_id,
      version_number: version.version_number,
      filename: version.filename,
      confirmed_at: version.confirmed_at,
      is_active: version.is_active,
      skill_count: version.skill_count,
      project_count: version.project_count,
    }))
  }

  function refreshMatches(): void {
    const current = workspace.value
    if (!current?.draft) return
    const active = current.active
    const matches =
      active !== null &&
      mockFingerprint(
        current.draft.profile,
        current.draft.preferences,
        current.draft.user_fields,
      ) === mockFingerprint(
        active.snapshot.profile,
        active.snapshot.preferences,
        active.snapshot.user_fields,
      )
    current.draft.matches_active = matches
    current.draft_matches_active = matches
  }

  async function loadWorkspace(): Promise<boolean> {
    loading.value = true
    error.value = ''
    try {
      if (!workspace.value) mockState = createMockResumeState()
      workspace.value = cloneResume(mockState.workspace)
      refreshMatches()
      syncVersionSummaries()
      return true
    } finally {
      loading.value = false
    }
  }

  async function runBusy(name: string, action: () => Promise<boolean>): Promise<boolean> {
    busyAction.value = name
    error.value = ''
    notice.value = ''
    try {
      return await action()
    } catch (caught) {
      error.value = caught instanceof Error ? caught.message : '演示操作失败，请重试。'
      return false
    } finally {
      busyAction.value = null
    }
  }

  async function uploadResume(file: File): Promise<boolean> {
    return runBusy('upload', async () => {
      if (!file.name.toLowerCase().endsWith('.pdf')) {
        throw new Error('仅支持 PDF 文件（.pdf）。')
      }
      if (file.size <= 0) throw new Error('文件为空，请重新选择。')
      if (file.size > MAX_MOCK_PDF_BYTES) throw new Error('文件不能超过 5 MB，请压缩后重新上传。')
      const current = workspace.value
      if (!current) throw new Error('演示工作区尚未初始化。')
      const revision = (current.draft?.revision ?? -1) + 1
      const draft: ResumeDraft = createMockUploadedDraft(file.name, revision, new Date().toISOString())
      workspace.value = {
        ...current,
        draft,
        draft_matches_active: false,
      }
      notice.value = '演示模式：已模拟解析 PDF 原文。未调用外部模型，当前生效版本未改变。'
      return true
    })
  }

  async function extractDraft(consented: boolean): Promise<boolean> {
    return runBusy('extract', async () => {
      const current = workspace.value
      const draft = current?.draft
      if (!draft) throw new Error('当前没有可提取的简历草稿。')
      if (!consented) throw new Error('请先明确勾选同意，才能模拟 AI 信息提取。')
      if (draft.extracted) throw new Error('当前草稿已完成信息提取；可修改或上传新的 PDF。')
      const next: ResumeDraft = {
        ...cloneResume(draft),
        extracted: true,
        revision: draft.revision + 1,
        updated_at: new Date().toISOString(),
        profile: createMockProfile(),
        preferences: createMockPreferences(),
        issues: [],
        user_fields: [],
      }
      workspace.value = { ...current, draft: next }
      refreshMatches()
      notice.value = '演示模式：已用合成结构化数据模拟 AI 提取，未调用外部模型。'
      return true
    })
  }

  async function saveDraft(
    profile: ResumeProfile,
    preferences: JobPreferences,
    expectedRevision: number,
  ): Promise<boolean> {
    return runBusy('save', async () => {
      const current = workspace.value
      const draft = current?.draft
      if (!current || !draft) throw new Error('当前没有可编辑的简历草稿。')
      if (draft.revision !== expectedRevision) {
        throw new Error('简历草稿已更新，请刷新后再编辑。')
      }
      const updated = applyMockDraftUpdate(draft, profile, preferences, new Date().toISOString())
      workspace.value = { ...current, draft: updated }
      refreshMatches()
      notice.value =
        updated.revision === draft.revision
          ? '没有检测到内容变化。'
          : '演示草稿已保存；手动修改的字段已标记为用户补充。'
      return true
    })
  }

  async function confirmDraft(acknowledged: boolean, expectedRevision: number): Promise<boolean> {
    return runBusy('confirm', async () => {
      const current = workspace.value
      const draft = current?.draft
      if (!current || !draft) throw new Error('当前没有可确认的简历草稿。')
      if (!acknowledged) throw new Error('请先主动勾选确认，再生成确认快照。')
      if (!draft.extracted) throw new Error('请先完成信息提取，再确认简历。')
      if (draft.revision !== expectedRevision) {
        throw new Error('简历草稿已更新，请刷新后重新核对并确认。')
      }
      const active = current.active
      const fingerprint = mockFingerprint(draft.profile, draft.preferences, draft.user_fields)
      if (
        active &&
        fingerprint === mockFingerprint(
          active.snapshot.profile,
          active.snapshot.preferences,
          active.snapshot.user_fields,
        )
      ) {
        workspace.value = {
          ...current,
          draft_matches_active: true,
          draft: { ...draft, matches_active: true },
        }
        notice.value = '演示模式：当前内容与生效版本一致，无需重复生成快照。'
        return true
      }
      const now = new Date().toISOString()
      const versionNumber = Math.max(0, ...mockState.versions.map((version) => version.version_number)) + 1
      const snapshot: ResumeSnapshot = {
        profile: cloneResume(draft.profile),
        preferences: cloneResume(draft.preferences),
        user_fields: [...draft.user_fields].sort(),
        confirmed_at: now,
      }
      const version: ResumeVersionDetail = {
        version_id: `mock-resume-v${versionNumber}`,
        version_number: versionNumber,
        filename: draft.filename,
        confirmed_at: now,
        is_active: true,
        skill_count: snapshot.profile.skills.length,
        project_count: snapshot.profile.projects.length,
        page_count: draft.page_count,
        source_revision: draft.revision,
        snapshot,
      }
      mockState.versions = [
        version,
        ...mockState.versions.map((item) => ({ ...item, is_active: false })),
      ]
      const matchedDraft: ResumeDraft = { ...draft, matches_active: true }
      mockState.workspace = {
        draft: cloneResume(matchedDraft),
        active: cloneResume(version),
        draft_matches_active: true,
        version_count: mockState.versions.length,
      }
      workspace.value = cloneResume(mockState.workspace)
      syncVersionSummaries()
      notice.value = `演示模式：已生成确认快照 V${versionNumber} 并切换为当前生效版本。`
      return true
    })
  }

  async function loadVersions(): Promise<boolean> {
    return runBusy('versions', async () => {
      syncVersionSummaries()
      return true
    })
  }

  async function getVersion(versionId: string): Promise<ResumeVersionDetail | null> {
    const version = mockState.versions.find((item) => item.version_id === versionId)
    if (!version) {
      error.value = `演示版本不存在：${versionId}`
      return null
    }
    return cloneResume(version)
  }

  async function getPage(page: number, revision: number): Promise<ResumePage | null> {
    if (workspace.value?.draft?.revision !== revision) {
      error.value = '演示草稿已更新，请刷新后再查看原文。'
      return null
    }
    const total = workspace.value?.draft?.page_count ?? MOCK_PAGE_TEXTS.length
    if (page < 1 || page > total || page > MOCK_PAGE_TEXTS.length) {
      error.value = `页码超出范围：${page}（共 ${total} 页）。`
      return null
    }
    return { page, total_pages: total, text: MOCK_PAGE_TEXTS[page - 1] }
  }

  function clearFeedback(): void {
    error.value = ''
    notice.value = ''
  }

  return {
    workspace,
    versions,
    loading,
    busyAction,
    error,
    notice,
    isMock: true,
    loadWorkspace,
    uploadResume,
    extractDraft,
    saveDraft,
    confirmDraft,
    loadVersions,
    getVersion,
    getPage,
    sourceUrl: (_updatedAt: string, _revision: number) => null,
    clearFeedback,
  }
}

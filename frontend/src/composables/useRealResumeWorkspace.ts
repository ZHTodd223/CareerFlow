import { ref } from 'vue'
import { resumeApi, ResumeApiError } from '@/services/resumeApi'
import type {
  JobPreferences,
  ResumePage,
  ResumeProfile,
  ResumeVersionDetail,
  ResumeVersionSummary,
  ResumeWorkspace,
  ResumeWorkspaceController,
} from '@/types/resume'

function messageOf(error: unknown): string {
  if (error instanceof ResumeApiError) return error.message
  if (error instanceof Error && error.message) return error.message
  return '简历请求失败，请稍后重试。'
}

export function useRealResumeWorkspace(): ResumeWorkspaceController {
  const workspace = ref<ResumeWorkspace | null>(null)
  const versions = ref<ResumeVersionSummary[]>([])
  const loading = ref(false)
  const busyAction = ref<string | null>(null)
  const error = ref('')
  const notice = ref('')

  async function loadWorkspace(): Promise<boolean> {
    loading.value = true
    error.value = ''
    try {
      workspace.value = await resumeApi.getWorkspace()
      return true
    } catch (caught) {
      // 真实模式只展示真实错误，绝不自动回退 Mock。
      error.value = messageOf(caught)
      return false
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
      error.value = messageOf(caught)
      return false
    } finally {
      busyAction.value = null
    }
  }

  async function uploadResume(file: File): Promise<boolean> {
    return runBusy('upload', async () => {
      workspace.value = await resumeApi.upload(file)
      notice.value = 'PDF 原文已解析并保存为草稿，尚未发送给外部模型。'
      return true
    })
  }

  async function extractDraft(consented: boolean): Promise<boolean> {
    return runBusy('extract', async () => {
      const draft = workspace.value?.draft
      if (!draft) throw new Error('当前没有可提取的简历草稿。')
      workspace.value = await resumeApi.extractDraft(draft.revision, consented)
      notice.value = 'AI 信息提取完成。请逐项核对原文证据，确认前可以修改或补充。'
      return true
    })
  }

  async function saveDraft(
    profile: ResumeProfile,
    preferences: JobPreferences,
    expectedRevision: number,
  ): Promise<boolean> {
    return runBusy('save', async () => {
      workspace.value = await resumeApi.updateDraft(expectedRevision, profile, preferences)
      notice.value = '草稿已保存；用户修改和补充的信息已清除对应原文证据。'
      return true
    })
  }

  async function confirmDraft(acknowledged: boolean, expectedRevision: number): Promise<boolean> {
    return runBusy('confirm', async () => {
      workspace.value = await resumeApi.confirmDraft(expectedRevision, acknowledged)
      versions.value = versions.value.map((version) => ({
        ...version,
        is_active: version.version_id === workspace.value?.active?.version_id,
      }))
      notice.value = '已生成不可变确认快照并切换为当前生效版本。'
      return true
    })
  }

  async function loadVersions(): Promise<boolean> {
    return runBusy('versions', async () => {
      versions.value = await resumeApi.listVersions()
      return true
    })
  }

  async function getVersion(versionId: string): Promise<ResumeVersionDetail | null> {
    try {
      return await resumeApi.getVersion(versionId)
    } catch (caught) {
      error.value = messageOf(caught)
      return null
    }
  }

  async function getPage(page: number, revision: number): Promise<ResumePage | null> {
    try {
      return await resumeApi.getPage(page, revision)
    } catch (caught) {
      error.value = messageOf(caught)
      return null
    }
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
    isMock: false,
    loadWorkspace,
    uploadResume,
    extractDraft,
    saveDraft,
    confirmDraft,
    loadVersions,
    getVersion,
    getPage,
    sourceUrl: (updatedAt: string, revision: number) => resumeApi.sourceUrl(updatedAt, revision),
    clearFeedback,
  }
}

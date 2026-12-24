<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, RouterLink } from 'vue-router'
import {
  ArrowRight,
  CheckCircle2,
  CircleAlert,
  FileSearch,
  Layers,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { useResumeWorkspace } from '@/composables/useResumeWorkspace'
import { RESUME_MODE_LABEL } from '@/config/resumeMode'
import type {
  EvidenceSelection,
  JobPreferences,
  ResumeDraft,
  ResumeProfile,
  ResumeVersionDetail,
} from '@/types/resume'
import {
  cloneResume,
  emptyJobPreferences,
  emptyResumeProfile,
} from '@/lib/resume'
import ResumeSummaryCard from '@/components/resume/ResumeSummaryCard.vue'
import ResumeSteps from '@/components/resume/ResumeSteps.vue'
import ResumeEditor from '@/components/resume/ResumeEditor.vue'
import ResumeEvidencePanel from '@/components/resume/ResumeEvidencePanel.vue'
import UploadResumeDialog from '@/components/resume/UploadResumeDialog.vue'
import ResumeConsentDialog from '@/components/resume/ResumeConsentDialog.vue'
import ResumeConfirmDialog from '@/components/resume/ResumeConfirmDialog.vue'
import ResumeHistoryDialog from '@/components/resume/ResumeHistoryDialog.vue'

const controller = useResumeWorkspace()
const {
  workspace,
  versions,
  loading,
  busyAction,
  error,
  notice,
  isMock,
  loadWorkspace,
  uploadResume,
  extractDraft,
  saveDraft,
  confirmDraft,
  loadVersions,
  getVersion,
  getPage,
  sourceUrl,
  clearFeedback,
} = controller

const draft = computed<ResumeDraft | null>(() => workspace.value?.draft ?? null)
const active = computed<ResumeVersionDetail | null>(() => workspace.value?.active ?? null)
const isBusy = computed(() => Boolean(busyAction.value))
const isConfirmed = computed(() =>
  Boolean(draft.value?.extracted && active.value && workspace.value?.draft_matches_active),
)
const nextVersion = computed(() => (active.value ? active.value.version_number + 1 : 1))

const editing = ref(false)
const formProfile = ref<ResumeProfile>(emptyResumeProfile())
const formPreferences = ref<JobPreferences>(emptyJobPreferences())
const editBaseline = ref('')

function syncForm(source: ResumeDraft | null = draft.value): void {
  if (!source) {
    formProfile.value = emptyResumeProfile()
    formPreferences.value = emptyJobPreferences()
    return
  }
  formProfile.value = cloneResume(source.profile)
  formPreferences.value = cloneResume(source.preferences)
}

const formDirty = computed(() => {
  if (!editing.value) return false
  return JSON.stringify({ profile: formProfile.value, preferences: formPreferences.value }) !== editBaseline.value
})

function beginEdit(): void {
  if (!draft.value || isBusy.value) return
  clearFeedback()
  syncForm()
  editBaseline.value = JSON.stringify({ profile: formProfile.value, preferences: formPreferences.value })
  editing.value = true
}
function cancelEdit(): void {
  editing.value = false
  syncForm()
  clearFeedback()
}
async function saveEdit(): Promise<void> {
  const current = draft.value
  if (!current || isBusy.value) return
  const saved = await saveDraft(formProfile.value, formPreferences.value, current.revision)
  if (saved) {
    editing.value = false
    syncForm()
  }
}

// ---- 未保存修改离开保护 --------------------------------------------------
const unsavedOpen = ref(false)
const unsavedMessage = ref('')
const unsavedConfirmLabel = ref('放弃修改')
let unsavedConfirmAction: (() => void) | null = null
let unsavedCancelAction: (() => void) | null = null

function discardEditing(): void {
  editing.value = false
  syncForm()
  clearFeedback()
}

function askUnsaved(
  message: string,
  confirmLabel: string,
  onConfirm: () => void,
  onCancel?: () => void,
): void {
  unsavedMessage.value = message
  unsavedConfirmLabel.value = confirmLabel
  unsavedConfirmAction = onConfirm
  unsavedCancelAction = onCancel ?? null
  unsavedOpen.value = true
}

function clearUnsavedActions(): void {
  unsavedOpen.value = false
  unsavedConfirmAction = null
  unsavedCancelAction = null
}

function cancelUnsaved(): void {
  const cancel = unsavedCancelAction
  clearUnsavedActions()
  cancel?.()
}

function confirmUnsaved(): void {
  const confirm = unsavedConfirmAction
  clearUnsavedActions()
  confirm?.()
}

function setUnsavedOpen(open: boolean): void {
  if (!open) cancelUnsaved()
}

function guardUnsaved(message: string, confirmLabel: string, action: () => void): void {
  if (!formDirty.value) {
    action()
    return
  }
  askUnsaved(message, confirmLabel, () => {
    discardEditing()
    action()
  })
}

function handleBeforeUnload(event: BeforeUnloadEvent): void {
  if (!formDirty.value) return
  event.preventDefault()
  event.returnValue = ''
}

onBeforeRouteLeave(() => {
  if (!formDirty.value) return true
  return new Promise<boolean>((resolve) => {
    askUnsaved(
      '当前简历有尚未保存的修改，离开后这些修改将丢失。',
      '放弃修改并离开',
      () => {
        discardEditing()
        resolve(true)
      },
      () => resolve(false),
    )
  })
})

watch(
  () => workspace.value?.draft,
  (next) => {
    if (!editing.value) syncForm(next)
  },
  { immediate: true },
)

// ---- 原文与证据联动 ----------------------------------------------------
const currentPage = ref(1)
const pageCache = reactive<Record<number, string>>({})
const pageLoading = ref(false)
const pageError = ref('')
const selectedEvidence = ref<EvidenceSelection | null>(null)
const evidencePage = ref<number | null>(null)
const mobilePane = ref<'structure' | 'evidence'>('structure')
let pageRequestToken = 0
let evidenceRequestToken = 0

const totalPages = computed(() => Math.max(draft.value?.page_count ?? 0, 1))
const currentText = computed(() => pageCache[currentPage.value] ?? '')
const evidenceViewMode = ref<'text' | 'pdf'>('text')
const currentSourceUrl = computed(() => {
  const current = draft.value
  return current && !isMock ? sourceUrl(current.updated_at, current.revision) : null
})

async function loadPage(page: number, force = false): Promise<boolean> {
  if (!draft.value) return false
  if (!force && pageCache[page] !== undefined) {
    pageError.value = ''
    return true
  }
  const token = ++pageRequestToken
  pageLoading.value = true
  pageError.value = ''
  const result = await getPage(page, draft.value.revision)
  if (token !== pageRequestToken) return false
  pageLoading.value = false
  if (!result) {
    pageError.value = error.value || '读取原文失败，请重试。'
    return false
  }
  pageCache[result.page] = result.text
  return true
}

function changePage(page: number): void {
  if (page < 1 || page > totalPages.value || page === currentPage.value) return
  currentPage.value = page
}

async function handleEvidenceView(mode: 'text' | 'pdf'): Promise<void> {
  if (mode === 'text') {
    evidenceViewMode.value = 'text'
    return
  }
  const current = draft.value
  if (!current || isMock || !currentSourceUrl.value) {
    evidenceViewMode.value = 'text'
    return
  }
  // 打开 PDF 原件前先按当前修订号向服务端核对原文；多标签页上传新草稿后
  // 旧页面会收到 409，保持解析原文视图并展示冲突错误，不加载不匹配的新 PDF。
  const verified = await loadPage(currentPage.value, true)
  if (!verified || !draft.value || draft.value.revision !== current.revision) return
  evidenceViewMode.value = 'pdf'
}

function resetDraftView(): void {
  editing.value = false
  selectedEvidence.value = null
  evidencePage.value = null
  mobilePane.value = 'structure'
  pageError.value = ''
  evidenceViewMode.value = 'text'
}

watch(
  () => (draft.value ? `${draft.value.filename}:${draft.value.revision}` : ''),
  (nextKey, previousKey) => {
    if (nextKey === previousKey) return
    pageRequestToken += 1
    evidenceRequestToken += 1
    evidenceViewMode.value = 'text'
    editedSelectionReset()
    for (const key of Object.keys(pageCache)) delete pageCache[Number(key)]
    currentPage.value = 1
    if (nextKey) void loadPage(1, true)
  },
  { immediate: true },
)

function editedSelectionReset(): void {
  selectedEvidence.value = null
  evidencePage.value = null
}

watch(currentPage, (page) => {
  if (draft.value && pageCache[page] === undefined) void loadPage(page)
})

async function selectEvidence(selection: EvidenceSelection): Promise<void> {
  selectedEvidence.value = selection
  if (!editing.value) mobilePane.value = 'evidence'
  const token = ++evidenceRequestToken
  evidencePage.value = null
  const evidence = selection.evidence.trim()
  if (selection.status !== 'extracted' || !evidence) return
  for (let page = 1; page <= totalPages.value; page += 1) {
    if (token !== evidenceRequestToken) return
    if (pageCache[page] === undefined) {
      const loaded = await loadPage(page)
      if (!loaded) continue
    }
    if (token !== evidenceRequestToken) return
    if ((pageCache[page] ?? '').includes(evidence)) {
      evidencePage.value = page
      if (currentPage.value !== page) currentPage.value = page
      return
    }
  }
}

// ---- 弹窗与动作 --------------------------------------------------------
const uploadOpen = ref(false)
const consentOpen = ref(false)
const confirmOpen = ref(false)
const historyOpen = ref(false)
const historyDetail = ref<ResumeVersionDetail | null>(null)
const historyDetailLoading = ref(false)
const historyError = ref('')

function setUploadOpen(open: boolean): void {
  uploadOpen.value = open
  if (!open) clearFeedback()
}
function openUpload(): void {
  guardUnsaved(
    '当前简历有尚未保存的修改，上传新简历将替换当前草稿。',
    '放弃修改并上传',
    () => {
      clearFeedback()
      uploadOpen.value = true
    },
  )
}
async function handleUpload(file: File): Promise<void> {
  const ok = await uploadResume(file)
  if (!ok) return
  uploadOpen.value = false
  resetDraftView()
  syncForm()
}

function setConsentOpen(open: boolean): void {
  consentOpen.value = open
  if (!open) clearFeedback()
}
function openConsent(): void {
  if (!draft.value || isBusy.value) return
  clearFeedback()
  consentOpen.value = true
}
async function handleExtractConfirm(): Promise<void> {
  const ok = await extractDraft(true)
  if (!ok) return
  consentOpen.value = false
  resetDraftView()
  syncForm()
}

function setConfirmOpen(open: boolean): void {
  confirmOpen.value = open
  if (!open) clearFeedback()
}
function openConfirm(): void {
  if (!draft.value || !draft.value.extracted || editing.value || isBusy.value) return
  clearFeedback()
  confirmOpen.value = true
}
async function handleConfirm(): Promise<void> {
  const current = draft.value
  if (!current) return
  const ok = await confirmDraft(true, current.revision)
  if (!ok) return
  confirmOpen.value = false
  editing.value = false
  syncForm()
}

async function selectHistoryVersion(versionId: string): Promise<void> {
  historyDetailLoading.value = true
  historyError.value = ''
  const detail = await getVersion(versionId)
  historyDetailLoading.value = false
  if (detail) {
    historyDetail.value = detail
  } else {
    historyError.value = error.value || '读取版本详情失败。'
  }
}

function setHistoryOpen(open: boolean): void {
  historyOpen.value = open
  if (!open) {
    historyError.value = ''
    historyDetail.value = null
    clearFeedback()
  }
}
async function openHistory(): Promise<void> {
  guardUnsaved(
    '当前简历有尚未保存的修改，查看或切换版本记录前需要先确认。',
    '放弃修改并查看',
    () => {
      void openHistoryView()
    },
  )
}

async function openHistoryView(): Promise<void> {
  clearFeedback()
  historyOpen.value = true
  historyError.value = ''
  historyDetail.value = null
  const loaded = await loadVersions()
  if (!loaded) {
    historyError.value = error.value || '读取版本记录失败。'
    return
  }
  const first = versions.value.find((version) => version.is_active) ?? versions.value[0]
  if (first) await selectHistoryVersion(first.version_id)
}

onMounted(() => {
  void loadWorkspace()
  window.addEventListener('beforeunload', handleBeforeUnload)
})
onBeforeUnmount(() => {
  pageRequestToken += 1
  evidenceRequestToken += 1
  window.removeEventListener('beforeunload', handleBeforeUnload)
})
</script>

<template>
  <main class="resume-page">
    <div v-if="isMock" class="mock-mode-banner" role="status">
      <span class="mock-pill">{{ RESUME_MODE_LABEL }}</span>
      <span>当前使用合成演示简历，编辑与版本确认仅保存在本页面；不调用外部模型，不与真实数据共享。</span>
    </div>

    <div v-if="loading && !workspace" class="surface-card page-state">
      <LoaderCircle :size="20" class="spin" />
      <span>正在读取简历工作区…</span>
    </div>

    <div v-else-if="error && !workspace" class="surface-card page-state is-error" role="alert">
      <CircleAlert :size="22" />
      <strong>无法读取简历工作区</strong>
      <p>{{ error }}</p>
      <Button variant="outline" size="sm" @click="loadWorkspace"><RefreshCw :size="13" />重试</Button>
    </div>

    <template v-else-if="workspace">
      <ResumeSummaryCard
        :workspace="workspace"
        :disabled="isBusy"
        @open-upload="openUpload"
        @open-history="openHistory"
      />

      <div v-if="error || notice" class="feedback-stack">
        <div v-if="error" class="feedback-banner is-error" role="alert">
          <CircleAlert :size="15" /><span>{{ error }}</span>
          <button type="button" aria-label="关闭错误提示" @click="error = ''"><X :size="13" /></button>
        </div>
        <div v-if="notice" class="feedback-banner is-success" role="status">
          <CheckCircle2 :size="15" /><span>{{ notice }}</span>
          <button type="button" aria-label="关闭成功提示" @click="notice = ''"><X :size="13" /></button>
        </div>
      </div>

      <template v-if="draft">
        <ResumeSteps
          :draft-exists="true"
          :extracted="draft.extracted"
          :confirmed="isConfirmed"
        />

        <template v-if="draft.extracted">
          <div class="mobile-pane-switch" role="tablist" aria-label="移动端核验视图">
            <button type="button" role="tab" :aria-selected="mobilePane === 'structure'" :class="{ 'is-active': mobilePane === 'structure' }" @click="mobilePane = 'structure'">
              <Layers :size="13" />结构化信息
            </button>
            <button type="button" role="tab" :aria-selected="mobilePane === 'evidence'" :class="{ 'is-active': mobilePane === 'evidence' }" @click="mobilePane = 'evidence'">
              <FileSearch :size="13" />原文证据
            </button>
          </div>

          <div class="workspace-grid" :class="`show-${mobilePane}`">
            <ResumeEditor
              v-model:profile="formProfile"
              v-model:preferences="formPreferences"
              :draft="draft"
              :editing="editing"
              :busy="isBusy"
              :has-active-version="Boolean(active)"
              :selected-key="selectedEvidence?.key ?? null"
              @select-evidence="selectEvidence"
              @start-edit="beginEdit"
              @cancel-edit="cancelEdit"
              @save-edit="saveEdit"
            />
            <ResumeEvidencePanel
              :draft="draft"
              :selected="selectedEvidence"
              :current-page="currentPage"
              :current-text="currentText"
              :total-pages="totalPages"
              :page-loading="pageLoading"
              :page-error="pageError"
              :evidence-page="evidencePage"
              :is-mock="isMock"
              :source-url="currentSourceUrl"
              :view-mode="evidenceViewMode"
              @change-page="changePage"
              @retry-page="loadPage(currentPage, true)"
              @request-view="handleEvidenceView"
            />
          </div>

          <section
            v-if="isConfirmed"
            class="resume-status-bar is-confirmed"
            aria-label="简历确认状态"
          >
            <div class="status-copy">
              <span class="status-icon"><ShieldCheck :size="17" /></span>
              <div>
                <strong>当前简历已确认，可在获得授权后用于 AI 岗位匹配与材料生成。</strong>
                <p>当前生效版本 V{{ active?.version_number }} · 确认于 {{ active ? active.confirmed_at.replace('T', ' ').slice(0, 16) : '' }}；系统不独立验证院校、学历或经历等外部事实。</p>
              </div>
            </div>
            <Button as-child class="status-action">
              <RouterLink to="/assistant">前往 AI 助手 <ArrowRight :size="14" /></RouterLink>
            </Button>
          </section>

          <section v-else class="resume-status-bar is-pending" aria-label="简历待确认状态">
            <div class="status-copy">
              <span class="status-icon"><CircleAlert :size="17" /></span>
              <div>
                <strong>{{ active ? '新草稿尚未生效，当前仍使用 V' + active.version_number : '当前草稿尚未确认，不能作为可信简历使用' }}</strong>
                <p v-if="editing">{{ formDirty ? '你有未保存的修改，请先保存或取消后再确认。' : '请先保存或取消编辑状态，再确认。' }}</p>
                <p v-else-if="active">确认成功后会生成不可变快照 V{{ nextVersion }} 并切换生效版本；旧版本保留在版本记录中。</p>
                <p v-else>确认前请逐项核对信息与原文证据。确认仅代表你本人认可当前内容。</p>
              </div>
            </div>
            <Button class="status-action" :disabled="isBusy || editing" @click="openConfirm">
              <ShieldCheck :size="14" />确认并使用{{ active ? ` V${nextVersion}` : '' }}
            </Button>
          </section>
        </template>

        <section v-else class="extract-callout surface-card">
          <span class="callout-icon"><Sparkles :size="21" /></span>
          <div class="callout-copy">
            <h2>PDF 原文已解析，尚未发送给外部模型</h2>
            <p>已读取 {{ draft.page_count }} 页原文并保存为草稿。点击后会先弹出明确授权；你同意后才会调用模型提取结构化信息，上传文件本身并不等于同意外发。</p>
            <p v-if="active" class="callout-sub">当前生效版本仍为 V{{ active.version_number }}；这份新简历草稿尚未生效。</p>
          </div>
          <Button size="lg" :disabled="isBusy" @click="openConsent">
            <LoaderCircle v-if="busyAction === 'extract'" :size="15" class="spin" />
            <Sparkles v-else :size="15" />
            {{ busyAction === 'extract' ? '正在提取…' : '授权并开始 AI 提取' }}
          </Button>
        </section>
      </template>
    </template>

    <UploadResumeDialog
      :open="uploadOpen"
      :busy="busyAction === 'upload'"
      :error="error"
      :active="active"
      :has-unconfirmed-draft="Boolean(draft && !isConfirmed)"
      @update:open="setUploadOpen"
      @upload="handleUpload"
    />
    <ResumeConsentDialog
      :open="consentOpen"
      :busy="busyAction === 'extract'"
      :error="error"
      :is-mock="isMock"
      :filename="draft?.filename ?? ''"
      @update:open="setConsentOpen"
      @confirm="handleExtractConfirm"
    />
    <ResumeConfirmDialog
      v-if="draft"
      :open="confirmOpen"
      :busy="busyAction === 'confirm'"
      :error="error"
      :draft="draft"
      :active="active"
      @update:open="setConfirmOpen"
      @confirm="handleConfirm"
    />
    <ResumeHistoryDialog
      :open="historyOpen"
      :loading="busyAction === 'versions'"
      :error="historyError"
      :versions="versions"
      :detail="historyDetail"
      :detail-loading="historyDetailLoading"
      @update:open="setHistoryOpen"
      @select-version="selectHistoryVersion"
    />
    <Dialog :open="unsavedOpen" @update:open="setUnsavedOpen">
      <DialogContent class="max-w-[460px]">
        <div class="grid gap-3 px-5 py-5">
          <div class="flex items-start gap-3">
            <span class="unsaved-icon"><CircleAlert :size="18" /></span>
            <div>
              <DialogTitle class="m-0 text-[16px] font-semibold tracking-[-0.015em] text-[#242438]">有尚未保存的修改</DialogTitle>
              <DialogDescription class="mt-1 text-[11.5px] leading-relaxed text-[#73778e]">{{ unsavedMessage }}</DialogDescription>
            </div>
          </div>
          <div class="flex flex-wrap justify-end gap-2">
            <Button variant="outline" size="sm" data-testid="resume-unsaved-cancel" @click="cancelUnsaved">继续编辑</Button>
            <Button size="sm" data-testid="resume-unsaved-confirm" @click="confirmUnsaved">{{ unsavedConfirmLabel }}</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  </main>
</template>

<style scoped>
.resume-page {
  display: grid;
  width: 100%;
  max-width: 1420px;
  margin: 0 auto;
  gap: 14px;
  padding: 20px 28px 40px;
}
.mock-mode-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border: 1px solid #d9d1fb;
  border-radius: 10px;
  background: #f5f2ff;
  color: #61578e;
  font-size: 11px;
  line-height: 1.65;
}
.mock-pill {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 999px;
  background: #6366f1;
  color: #ffffff;
  font-size: 9.5px;
  font-weight: 600;
}
.page-state {
  display: flex;
  min-height: 190px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 9px;
  padding: 24px;
  color: #73778e;
  font-size: 12px;
  text-align: center;
}
.page-state.is-error { color: #a14a4a; }
.unsaved-icon { display: flex; width: 36px; height: 36px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 10px; background: #fff7e8; color: #a2711d; }
.page-state p { margin: 0; max-width: 520px; line-height: 1.7; }
.page-state .page-state-hint { color: #8a8ea4; font-size: 10.5px; }
.feedback-stack { display: grid; gap: 7px; }
.feedback-banner {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 11px;
  border: 1px solid #e7e9f2;
  border-radius: 9px;
  font-size: 11.5px;
  line-height: 1.65;
}
.feedback-banner span { flex: 1; min-width: 0; }
.feedback-banner button {
  display: inline-flex;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: inherit;
  opacity: 0.7;
}
.feedback-banner button:hover { background: rgba(0, 0, 0, 0.05); opacity: 1; }
.feedback-banner.is-error { border-color: #f0cdcb; background: #fff5f4; color: #a74646; }
.feedback-banner.is-success { border-color: #cae8d8; background: #f1fbf5; color: #22784d; }
.workspace-grid { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); align-items: start; gap: 14px; }
.workspace-grid > * { min-width: 0; }
.mobile-pane-switch { display: none; }
.extract-callout {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  padding: 18px 20px;
}
.callout-icon {
  display: flex;
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border-radius: 12px;
  background: #eef0ff;
  color: #6366f1;
}
.callout-copy { min-width: 200px; flex: 1 1 280px; }
.callout-copy h2 { margin: 0; color: #2c2e47; font-size: 14px; font-weight: 600; }
.callout-copy p { margin: 5px 0 0; color: #696d84; font-size: 11.5px; line-height: 1.75; }
.callout-copy .callout-sub { color: #8a6b30; }
.resume-status-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 15px;
  border: 1px solid #dce0fb;
  border-radius: 12px;
  background: #f1f2ff;
}
.resume-status-bar.is-confirmed { border-color: #d7e8f4; background: #eff7ff; }
.resume-status-bar.is-pending { border-color: #eedebf; background: #fffaf0; }
.status-copy { display: flex; min-width: 220px; flex: 1 1 430px; align-items: flex-start; gap: 10px; }
.status-icon { display: flex; width: 30px; height: 30px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 8px; background: #ffffff; color: #6366f1; }
.is-pending .status-icon { color: #a26a1d; }
.is-confirmed .status-icon { color: #3e80b6; }
.status-copy strong { color: #3b406c; font-size: 12px; font-weight: 600; line-height: 1.55; }
.is-pending .status-copy strong { color: #6d4e25; }
.status-copy p { margin: 2px 0 0; color: #777b92; font-size: 10.5px; line-height: 1.6; }
.status-action { flex: 0 0 auto; }
.spin { animation: resume-view-spin 850ms linear infinite; }
@keyframes resume-view-spin { to { transform: rotate(360deg); } }

@media (max-width: 1179px) {
  .resume-page { padding: 18px 24px 32px; }
}
@media (min-width: 960px) {
  .workspace-grid {
    height: clamp(440px, calc(100dvh - 355px), 720px);
    align-items: stretch;
  }
}
@media (max-width: 959px) {
  .workspace-grid { grid-template-columns: 1fr; }
  .mobile-pane-switch {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 4px;
    padding: 4px;
    border: 1px solid #e3e6f2;
    border-radius: 10px;
    background: #f1f3fa;
  }
  .mobile-pane-switch button {
    display: inline-flex;
    min-height: 36px;
    align-items: center;
    justify-content: center;
    gap: 5px;
    border: 0;
    border-radius: 7px;
    background: transparent;
    color: #73778e;
    font-size: 11.5px;
    font-weight: 500;
  }
  .mobile-pane-switch button.is-active { background: #ffffff; color: #565acc; font-weight: 600; box-shadow: 0 1px 3px rgba(38, 42, 88, 0.08); }
  .workspace-grid.show-structure :deep(.evidence-panel) { display: none; }
  .workspace-grid.show-evidence :deep(.resume-editor) { display: none; }
}
@media (max-width: 639px) {
  .resume-page { gap: 12px; padding: 14px 16px 28px; }
  .extract-callout { padding: 15px 14px; }
  .callout-copy h2 { font-size: 13px; }
  .status-copy { flex-basis: 100%; }
  .status-action { width: 100%; }
  .resume-status-bar { padding: 12px; }
}
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
</style>

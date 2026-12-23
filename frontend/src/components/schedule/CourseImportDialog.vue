<script setup lang="ts">
import { ref } from 'vue'
import {
  CircleAlert,
  FileSpreadsheet,
  Image,
  Info,
  LoaderCircle,
  PenLine,
  ShieldCheck,
  Trash2,
  Upload,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import CourseDraftFields from './CourseDraftFields.vue'
import {
  courseFormToPayload,
  createEmptyCourseDraftForm,
} from '@/lib/schedule'
import type {
  CourseDraftForm,
  CourseManualDraftRequest,
  CourseTable,
  VisionStatusView,
} from '@/types/schedule'

const props = defineProps<{
  open: boolean
  busy: boolean
  error: string
  vision: VisionStatusView
  table: CourseTable | null
  timezone: string
}>()

const emit = defineEmits<{
  close: []
  'import-file': [file: File]
  'import-screenshot': [file: File, consented: boolean]
  'create-manual': [payload: CourseManualDraftRequest]
  'download-template': [format: 'xlsx' | 'csv']
  'request-remove-table': []
}>()

type ImportTab = 'file' | 'screenshot' | 'manual'
const activeTab = ref<ImportTab>('file')
const fileInput = ref<HTMLInputElement | null>(null)
const screenshotInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const selectedScreenshot = ref<File | null>(null)
const fileError = ref('')
const screenshotError = ref('')
const screenshotConsent = ref(false)
const manualForm = ref<CourseDraftForm>(createEmptyCourseDraftForm(props.timezone))

const FILE_MAX_BYTES = 5 * 1024 * 1024
const SCREENSHOT_MAX_BYTES = 10 * 1024 * 1024

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function requestClose(): void {
  if (!props.busy) emit('close')
}

function switchTab(tab: ImportTab): void {
  if (props.busy) return
  activeTab.value = tab
  fileError.value = ''
  screenshotError.value = ''
}

function openFilePicker(): void {
  if (props.busy) return
  fileInput.value?.click()
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  fileError.value = ''
  selectedFile.value = null
  if (file) {
    const lower = file.name.toLowerCase()
    if (!lower.endsWith('.xlsx') && !lower.endsWith('.csv')) {
      fileError.value = '仅支持 .xlsx 或 .csv 课程表文件。'
    } else if (file.size <= 0) {
      fileError.value = '文件为空，请重新选择。'
    } else if (file.size > FILE_MAX_BYTES) {
      fileError.value = '课程表文件不能超过 5 MB，请精简后导入。'
    } else {
      selectedFile.value = file
    }
  }
  input.value = ''
}

function submitFile(): void {
  if (props.busy || !selectedFile.value) return
  fileError.value = ''
  emit('import-file', selectedFile.value)
}

function openScreenshotPicker(): void {
  if (props.busy || !props.vision.supported) return
  screenshotInput.value?.click()
}

function onScreenshotChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  screenshotError.value = ''
  selectedScreenshot.value = null
  if (file) {
    const lower = file.name.toLowerCase()
    const extensionOk = ['.png', '.jpg', '.jpeg', '.webp'].some((ext) => lower.endsWith(ext))
    const mimeOk = ['image/png', 'image/jpeg', 'image/webp'].includes(file.type)
    if (!extensionOk && !mimeOk) {
      screenshotError.value = '仅支持 PNG、JPEG 或 WebP 截图。'
    } else if (file.size <= 0) {
      screenshotError.value = '截图文件为空，请重新上传。'
    } else if (file.size > SCREENSHOT_MAX_BYTES) {
      screenshotError.value = '截图超过 10 MB 上限，请压缩后重试。'
    } else {
      selectedScreenshot.value = file
    }
  }
  input.value = ''
}

function submitScreenshot(): void {
  if (props.busy || !props.vision.supported || !selectedScreenshot.value || !screenshotConsent.value) return
  screenshotError.value = ''
  emit('import-screenshot', selectedScreenshot.value, true)
}

function submitManual(): void {
  if (props.busy) return
  emit('create-manual', courseFormToPayload(manualForm.value))
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[960px]" data-testid="course-import-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><Upload :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">导入课程表</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            三种方式都只生成可核验草稿；只有你在草稿中勾选确认后，才会写入真实课程日程。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body import-body">
        <div v-if="table" class="table-strip" data-testid="course-import-current-table">
          <div class="min-w-0 flex-1">
            <span class="table-strip-label">当前生效课程表</span>
            <strong>{{ table.term_name }} · 修订 {{ table.revision }} · {{ table.schedule_item_count }} 个课程日程</strong>
            <p>确认新的导入草稿后会自动替换当前课程表；也可以直接移除当前课程表（需二次确认）。</p>
          </div>
          <Button
            variant="outline"
            size="sm"
            class="!h-7 !text-[10.5px] !text-[#B44545]"
            data-testid="course-remove-table-open"
            :disabled="busy"
            @click="emit('request-remove-table')"
          >
            <Trash2 :size="12" /> 移除课程表
          </Button>
        </div>

        <div class="import-tabs" role="tablist" aria-label="课程表导入方式">
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'file'"
            :class="{ 'is-active': activeTab === 'file' }"
            data-testid="course-tab-file"
            @click="switchTab('file')"
          >
            <FileSpreadsheet :size="14" /> Excel / CSV
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'screenshot'"
            :class="{ 'is-active': activeTab === 'screenshot' }"
            data-testid="course-tab-screenshot"
            @click="switchTab('screenshot')"
          >
            <Image :size="14" /> 截图识别
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'manual'"
            :class="{ 'is-active': activeTab === 'manual' }"
            data-testid="course-tab-manual"
            @click="switchTab('manual')"
          >
            <PenLine :size="14" /> 手动录入
          </button>
        </div>

        <section v-if="activeTab === 'file'" class="import-panel" role="tabpanel" aria-label="Excel 或 CSV 上传">
          <div class="template-row">
            <div>
              <strong class="panel-title">1. 下载标准模板</strong>
              <p class="sched-hint">模板支持学期信息、节次时间映射与课程行；也可以上传按相同表头自制的 .xlsx / .csv。</p>
            </div>
            <div class="template-actions">
              <button type="button" class="template-btn" data-testid="download-course-template-xlsx" @click="emit('download-template', 'xlsx')">
                <FileSpreadsheet :size="13" /> 下载 Excel 模板
              </button>
              <button type="button" class="template-btn" data-testid="download-course-template-csv" @click="emit('download-template', 'csv')">
                <FileSpreadsheet :size="13" /> 下载 CSV 模板
              </button>
            </div>
          </div>

          <div class="import-divider" />

          <div>
            <strong class="panel-title">2. 上传文件</strong>
            <p class="sched-hint">仅支持 .xlsx、.csv，最大 5 MB。上传只解析为草稿，不会直接改动日程。</p>
          </div>

          <input
            ref="fileInput"
            class="sr-only"
            type="file"
            accept=".xlsx,.csv"
            data-testid="course-file-input"
            @change="onFileChange"
          />
          <div
            class="drop-zone"
            :class="{ 'has-file': selectedFile, 'is-disabled': busy }"
            role="button"
            tabindex="0"
            :aria-disabled="busy"
            data-testid="course-file-dropzone"
            @click="openFilePicker"
            @keydown.enter.prevent="openFilePicker"
            @keydown.space.prevent="openFilePicker"
          >
            <template v-if="selectedFile">
              <span class="file-mark"><FileSpreadsheet :size="19" /></span>
              <div class="file-copy">
                <strong>{{ selectedFile.name }}</strong>
                <span>课程表文件 · {{ formatBytes(selectedFile.size) }} · 点击可更换</span>
              </div>
              <button
                type="button"
                class="remove-file"
                aria-label="移除已选择的课程表文件"
                :disabled="busy"
                @click.stop="selectedFile = null"
              >
                <Trash2 :size="14" />
              </button>
            </template>
            <template v-else>
              <span class="drop-icon"><Upload :size="20" /></span>
              <strong>点击选择 Excel / CSV 课程表</strong>
              <span>或把文件拖到页面后使用上方按钮选择（演示模式不上传文件）</span>
            </template>
          </div>
          <p v-if="fileError" class="sched-error" role="alert"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ fileError }}</span></p>
          <div class="panel-actions">
            <Button :disabled="busy || !selectedFile" data-testid="course-file-submit" @click="submitFile">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
              {{ busy ? '正在解析…' : '解析并生成草稿' }}
            </Button>
          </div>
        </section>

        <section v-else-if="activeTab === 'screenshot'" class="import-panel" role="tabpanel" aria-label="截图识别">
          <div
            class="vision-status"
            :class="vision.supported ? 'is-supported' : 'is-unsupported'"
            data-testid="course-vision-status"
          >
            <span class="vision-status-icon">
              <ShieldCheck v-if="vision.supported" :size="16" />
              <CircleAlert v-else :size="16" />
            </span>
            <div>
              <strong>{{ vision.supported ? '视觉识别可用' : '截图识别当前不可用' }}</strong>
              <p data-testid="course-vision-message">{{ vision.message }}</p>
              <p v-if="!vision.supported">识别按钮、文件选择与授权勾选已禁用；请改用 Excel / CSV 导入或手动录入。</p>
            </div>
          </div>

          <div class="vision-rules">
            <p><Info :size="13" /> 支持 PNG、JPEG、WebP，最大 10 MB。截图只会在你明确授权后发送给当前配置的视觉模型，仅用于本次识别。</p>
            <p>识别结果仍会进入可编辑草稿；确认前不会写入课程日程，也不会自动接受或发送任何邮件。</p>
          </div>

          <input
            ref="screenshotInput"
            class="sr-only"
            type="file"
            accept="image/png,image/jpeg,image/webp"
            data-testid="course-screenshot-input"
            :disabled="busy || !vision.supported"
            @change="onScreenshotChange"
          />
          <div
            class="drop-zone"
            :class="{ 'has-file': selectedScreenshot, 'is-disabled': busy || !vision.supported }"
            role="button"
            tabindex="0"
            :aria-disabled="busy || !vision.supported"
            data-testid="course-screenshot-dropzone"
            @click="openScreenshotPicker"
            @keydown.enter.prevent="openScreenshotPicker"
            @keydown.space.prevent="openScreenshotPicker"
          >
            <template v-if="selectedScreenshot">
              <span class="file-mark"><Image :size="19" /></span>
              <div class="file-copy">
                <strong>{{ selectedScreenshot.name }}</strong>
                <span>课程表截图 · {{ formatBytes(selectedScreenshot.size) }} · 点击可更换</span>
              </div>
              <button
                type="button"
                class="remove-file"
                aria-label="移除已选择的截图"
                :disabled="busy || !vision.supported"
                @click.stop="selectedScreenshot = null"
              >
                <Trash2 :size="14" />
              </button>
            </template>
            <template v-else>
              <span class="drop-icon"><Image :size="20" /></span>
              <strong>{{ vision.supported ? '点击选择课程表截图' : '截图识别不可用' }}</strong>
              <span>仅支持 PNG / JPEG / WebP · 最大 10 MB</span>
            </template>
          </div>
          <p v-if="screenshotError" class="sched-error" role="alert"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ screenshotError }}</span></p>

          <label class="sched-check consent-box" :class="{ 'is-disabled': !vision.supported }">
            <input
              v-model="screenshotConsent"
              type="checkbox"
              data-testid="screenshot-consent-checkbox"
              :disabled="busy || !vision.supported"
            />
            <span>我已知悉并同意：把所选截图发送给当前配置的视觉模型，仅用于本次课程表识别。此操作不会写入正式日程。</span>
          </label>
          <div class="panel-actions">
            <Button
              :disabled="busy || !vision.supported || !selectedScreenshot || !screenshotConsent"
              data-testid="screenshot-submit"
              @click="submitScreenshot"
            >
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
              {{ busy ? '正在识别…' : '授权并识别截图' }}
            </Button>
          </div>
        </section>

        <section v-else class="import-panel" role="tabpanel" aria-label="手动录入课程表">
          <p class="sched-hint">手动填写学期信息与课程行，点击「创建草稿并核验」后进入统一的草稿核验界面；此时还不会写入正式日程。</p>
          <CourseDraftFields v-model="manualForm" />
          <div class="panel-actions">
            <Button :disabled="busy" data-testid="manual-create-draft" @click="submitManual">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
              {{ busy ? '正在生成草稿…' : '创建草稿并核验' }}
            </Button>
          </div>
        </section>

        <p v-if="error" class="sched-error" role="alert" data-testid="course-import-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ error }}</span>
        </p>
      </div>

      <div class="sched-dialog-foot">
        <span class="foot-note">草稿有效期 24 小时；确认前不会改动任何正式日程。</span>
        <Button variant="outline" :disabled="busy" @click="requestClose">关闭</Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.import-body { gap: 11px; }
.table-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 9px; padding: 9px 11px; border: 1px solid #dfe3fb; border-radius: 10px; background: #f7f8ff; }
.table-strip-label { display: block; color: #7a7f9b; font-size: 10px; line-height: 1.5; }
.table-strip strong { display: block; color: #3f446f; font-size: 11.5px; font-weight: 600; line-height: 1.55; overflow-wrap: anywhere; }
.table-strip p { margin: 2px 0 0; color: #71769b; font-size: 10.5px; line-height: 1.6; }
.import-tabs { display: flex; flex-wrap: wrap; gap: 3px; padding: 3px; border: 1px solid #e4e6f1; border-radius: 10px; background: #f3f4f9; }
.import-tabs button { display: inline-flex; flex: 1 1 auto; min-width: 108px; height: 32px; align-items: center; justify-content: center; gap: 5px; border: 0; border-radius: 8px; background: transparent; color: #777b92; font-family: inherit; font-size: 11.5px; font-weight: 500; }
.import-tabs button.is-active { background: #ffffff; color: #4f54c8; font-weight: 600; box-shadow: 0 1px 3px rgba(38, 42, 88, 0.09); }
.import-panel { display: grid; gap: 10px; }
.template-row { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 9px; }
.template-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.template-btn { display: inline-flex; height: 30px; align-items: center; gap: 5px; border: 1px solid #d9dcf3; border-radius: 8px; background: #ffffff; padding: 0 10px; color: #4f54c8; font-family: inherit; font-size: 11px; font-weight: 500; white-space: nowrap; }
.template-btn:hover { border-color: #bfc4f3; background: #f6f7ff; }
.panel-title { display: block; color: #30324c; font-size: 12px; font-weight: 600; }
.import-divider { height: 1px; background: #eef0f6; }
.drop-zone { display: flex; min-height: 116px; cursor: pointer; flex-direction: column; align-items: center; justify-content: center; gap: 6px; border: 1.5px dashed #cbd0ef; border-radius: 11px; background: #fafbff; padding: 15px; color: #565a7e; text-align: center; outline: none; transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease; }
.drop-zone:hover { border-color: #8f94ec; background: #f3f5ff; }
.drop-zone:focus-visible { box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.15); }
.drop-zone.is-disabled { cursor: not-allowed; opacity: 0.62; }
.drop-zone.has-file { flex-direction: row; justify-content: flex-start; gap: 11px; text-align: left; min-height: 78px; }
.drop-icon { display: flex; width: 36px; height: 36px; align-items: center; justify-content: center; border: 1px solid #e3e6f8; border-radius: 10px; background: #ffffff; color: #6366f1; }
.drop-zone strong { color: #3f4262; font-size: 12px; font-weight: 600; }
.drop-zone > span:last-child { color: #8a8ea4; font-size: 10.5px; line-height: 1.6; }
.file-mark { display: flex; width: 36px; height: 36px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 9px; background: #eef0ff; color: #6366f1; }
.file-copy { display: grid; min-width: 0; flex: 1; gap: 2px; }
.file-copy strong { overflow: hidden; color: #303148; font-size: 12px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.file-copy span { color: #8589a0; font-size: 10.5px; }
.remove-file { display: inline-flex; width: 28px; height: 28px; flex: 0 0 auto; align-items: center; justify-content: center; border: 0; border-radius: 7px; background: transparent; color: #8589a0; }
.remove-file:hover { background: #eef0f7; color: #383b58; }
.vision-status { display: flex; align-items: flex-start; gap: 9px; padding: 10px 11px; border: 1px solid #d9e7dc; border-radius: 10px; background: #f4fbf6; color: #33624c; }
.vision-status.is-unsupported { border-color: #efdfc0; background: #fff9ec; color: #7b5c2e; }
.vision-status-icon { display: flex; flex: 0 0 auto; padding-top: 1px; }
.vision-status strong { display: block; font-size: 11.5px; font-weight: 600; }
.vision-status p { margin: 2px 0 0; font-size: 10.5px; line-height: 1.65; overflow-wrap: anywhere; }
.vision-rules { display: grid; gap: 5px; padding: 9px 11px; border: 1px solid #e4e6f1; border-radius: 9px; background: #fafbfe; }
.vision-rules p { display: flex; align-items: flex-start; gap: 5px; margin: 0; color: #6d7190; font-size: 10.5px; line-height: 1.7; }
.vision-rules svg { flex: 0 0 auto; margin-top: 2px; }
.consent-box { padding: 9px 10px; border: 1px solid #e4e6f1; border-radius: 9px; background: #fbfbfe; }
.consent-box.is-disabled { opacity: 0.58; cursor: not-allowed; }
.panel-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.foot-note { flex: 1 1 220px; color: #8a8ea4; font-size: 10px; line-height: 1.6; }
@media (max-width: 560px) {
  .import-tabs button { min-width: 0; flex: 1 1 30%; padding: 0 4px; font-size: 10.5px; }
  .foot-note { flex-basis: 100%; }
}
</style>

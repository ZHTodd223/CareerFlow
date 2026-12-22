<script setup lang="ts">
import { ref, watch } from 'vue'
import { CircleAlert, FileText, LoaderCircle, Upload, X } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import type { ResumeVersionDetail } from '@/types/resume'
import { formatFileSize } from '@/lib/resume'

const props = defineProps<{
  open: boolean
  busy: boolean
  error: string
  active: ResumeVersionDetail | null
  hasUnconfirmedDraft: boolean
}>()
const emit = defineEmits<{ 'update:open': [open: boolean]; upload: [file: File] }>()

const MAX_BYTES = 5 * 1024 * 1024
const fileInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const localError = ref('')
const dragging = ref(false)

watch(
  () => props.open,
  (open) => {
    if (open) {
      selectedFile.value = null
      localError.value = ''
      dragging.value = false
    }
  },
)

function validateFile(file: File): string {
  if (!file.name.toLowerCase().endsWith('.pdf')) return '仅支持 PDF 文件（.pdf）。'
  if (file.size <= 0) return '文件为空，请重新选择。'
  if (file.size > MAX_BYTES) return '文件不能超过 5 MB，请压缩后重新上传。'
  return ''
}
function chooseFile(file: File | undefined): void {
  if (!file) return
  const message = validateFile(file)
  if (message) {
    localError.value = message
    selectedFile.value = null
    return
  }
  localError.value = ''
  selectedFile.value = file
}
function onInputChange(event: Event): void {
  const input = event.target as HTMLInputElement
  chooseFile(input.files?.[0])
  input.value = ''
}
function onDrop(event: DragEvent): void {
  dragging.value = false
  chooseFile(event.dataTransfer?.files?.[0])
}
function openPicker(): void {
  if (!props.busy) fileInput.value?.click()
}
function submitUpload(): void {
  if (!selectedFile.value || props.busy) return
  emit('upload', selectedFile.value)
}
function setOpen(open: boolean): void {
  if (!props.busy) emit('update:open', open)
}
</script>

<template>
  <Dialog :open="open" @update:open="setOpen">
    <DialogContent show-close-button class="max-w-[500px] p-0">
      <div class="dialog-head">
        <span class="dialog-icon"><Upload :size="19" /></span>
        <div>
          <DialogTitle class="dialog-title">上传简历 PDF</DialogTitle>
          <DialogDescription class="dialog-desc">先检查并解析 PDF 原文，不会自动调用外部模型。</DialogDescription>
        </div>
      </div>
      <div class="dialog-body">
        <div v-if="active" class="notice is-amber">
          上传新文件并开始新草稿，不会覆盖当前生效版本 V{{ active.version_number }}。只有新草稿确认成功后才会切换生效版本。
        </div>
        <div v-else-if="hasUnconfirmedDraft" class="notice">
          当前未确认草稿会被这次上传替换；目前还没有已确认的生效版本。
        </div>

        <input ref="fileInput" class="sr-only" type="file" accept=".pdf,application/pdf" @change="onInputChange" />
        <div
          class="drop-zone"
          :class="{ 'is-dragging': dragging, 'has-file': selectedFile, 'is-disabled': busy }"
          role="button"
          tabindex="0"
          :aria-disabled="busy"
          @click="openPicker"
          @keydown.enter.prevent="openPicker"
          @keydown.space.prevent="openPicker"
          @dragover.prevent="dragging = true"
          @dragleave.prevent="dragging = false"
          @drop.prevent="onDrop"
        >
          <template v-if="selectedFile">
            <span class="file-mark"><FileText :size="20" /></span>
            <div class="file-copy">
              <strong>{{ selectedFile.name }}</strong>
              <span>PDF · {{ formatFileSize(selectedFile.size) }} · 点击可更换</span>
            </div>
            <button type="button" class="remove-file" aria-label="移除已选择的文件" :disabled="busy" @click.stop="selectedFile = null"><X :size="14" /></button>
          </template>
          <template v-else>
            <span class="drop-icon"><Upload :size="21" /></span>
            <strong>点击选择或拖拽 PDF 到这里</strong>
            <span>仅支持文本型 PDF · 最大 5 MB / 20 页</span>
          </template>
        </div>
        <p class="dialog-hint">不提供 OCR。扫描版、加密、损坏或没有文本的 PDF 会明确提示并允许重新选择。</p>
        <div v-if="localError || error" class="form-error" role="alert"><CircleAlert :size="14" /><span>{{ localError || error }}</span></div>
      </div>
      <div class="dialog-foot">
        <Button variant="outline" :disabled="busy" @click="setOpen(false)">取消</Button>
        <Button :disabled="busy || !selectedFile" @click="submitUpload">
          <LoaderCircle v-if="busy" :size="14" class="spin" />
          <Upload v-else :size="14" />
          {{ busy ? '正在解析…' : '上传并解析原文' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.dialog-head { display: flex; align-items: flex-start; gap: 12px; padding: 20px 22px 12px; }
.dialog-icon { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; background: #eef0ff; color: #6366f1; }
.dialog-title { margin: 0; color: #242438; font-size: 17px; font-weight: 600; letter-spacing: -0.015em; }
.dialog-desc { margin: 4px 0 0; color: #73778e; font-size: 11.5px; line-height: 1.6; }
.dialog-body { display: grid; gap: 12px; padding: 4px 22px 16px; }
.notice { padding: 9px 11px; border: 1px solid #dce0fb; border-radius: 8px; background: #f3f4ff; color: #555a89; font-size: 11px; line-height: 1.65; }
.notice.is-amber { border-color: #efdfc0; background: #fff9ec; color: #7b5c2e; }
.drop-zone { display: flex; min-height: 145px; cursor: pointer; flex-direction: column; align-items: center; justify-content: center; gap: 7px; border: 1.5px dashed #cbd0ef; border-radius: 11px; background: #fafbff; color: #565a7e; padding: 18px; text-align: center; outline: none; transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease; }
.drop-zone:hover, .drop-zone.is-dragging { border-color: #8f94ec; background: #f3f5ff; }
.drop-zone:focus-visible { box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.15); }
.drop-zone.is-disabled { cursor: not-allowed; opacity: 0.68; }
.drop-zone.has-file { flex-direction: row; justify-content: flex-start; text-align: left; }
.drop-icon { display: flex; width: 38px; height: 38px; align-items: center; justify-content: center; border-radius: 10px; background: #ffffff; color: #6366f1; border: 1px solid #e3e6f8; }
.drop-zone strong { color: #3f4262; font-size: 12.5px; font-weight: 600; }
.drop-zone > span:last-child { color: #8a8ea4; font-size: 10.5px; }
.file-mark { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 9px; background: #eef0ff; color: #6366f1; }
.file-copy { display: grid; min-width: 0; gap: 2px; flex: 1; }
.file-copy strong { overflow: hidden; color: #303148; font-size: 12px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.file-copy span { color: #8589a0; font-size: 10.5px; }
.remove-file { display: inline-flex; width: 28px; height: 28px; align-items: center; justify-content: center; border: 0; border-radius: 7px; background: transparent; color: #8589a0; }
.remove-file:hover { background: #eef0f7; color: #383b58; }
.dialog-hint { margin: 0; color: #8a8ea4; font-size: 10.5px; line-height: 1.65; }
.form-error { display: flex; align-items: flex-start; gap: 6px; padding: 9px 10px; border: 1px solid #f0cdcb; border-radius: 8px; background: #fff5f4; color: #a74646; font-size: 11.5px; line-height: 1.55; }
.dialog-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 22px 18px; border-top: 1px solid #eef0f6; }
.spin { animation: upload-spin 850ms linear infinite; }
@keyframes upload-spin { to { transform: rotate(360deg); } }
@media (max-width: 520px) {
  .dialog-head { padding: 18px 18px 10px; }
  .dialog-body { padding: 4px 18px 14px; }
  .dialog-foot { padding: 12px 18px 16px; }
}
</style>

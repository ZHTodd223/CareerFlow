<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  CheckCircle2,
  CircleAlert,
  ClipboardCheck,
  Info,
  ListChecks,
  LoaderCircle,
  TriangleAlert,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import CourseDraftFields from './CourseDraftFields.vue'
import {
  COURSE_SOURCE_LABELS,
  COURSE_STATUS_LABELS,
  courseDraftToForm,
  courseFormToPayload,
} from '@/lib/schedule'
import type { CourseDraft, CourseDraftForm, CourseDraftUpdateRequest } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  draft: CourseDraft
  busy: boolean
  error: string
  notice: string
}>()

const emit = defineEmits<{
  close: []
  save: [payload: CourseDraftUpdateRequest]
  confirm: []
  cancel: []
}>()

const form = ref<CourseDraftForm>(courseDraftToForm(props.draft))
const acknowledged = ref(false)

function resetFromDraft(): void {
  form.value = courseDraftToForm(props.draft)
  acknowledged.value = false
}

watch(
  () => [props.draft.draft_id, props.draft.revision, props.draft.status] as const,
  () => resetFromDraft(),
)

const readOnly = computed(() => props.draft.status !== 'active')
const validationErrors = computed(() => props.draft.validation_errors)
const dirty = computed(() => {
  return (
    JSON.stringify(courseFormToPayload(form.value)) !== JSON.stringify(courseFormToPayload(courseDraftToForm(props.draft)))
  )
})
const canConfirm = computed(() => {
  return (
    !props.busy &&
    !readOnly.value &&
    acknowledged.value &&
    !dirty.value &&
    validationErrors.value.length === 0
  )
})

function requestClose(): void {
  if (!props.busy) emit('close')
}

function save(): void {
  if (props.busy || readOnly.value || !dirty.value) return
  emit('save', { ...courseFormToPayload(form.value), expected_revision: props.draft.revision })
}

function confirm(): void {
  if (!canConfirm.value) return
  emit('confirm')
}

function cancel(): void {
  if (!props.busy && !readOnly.value) emit('cancel')
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[1080px]" data-testid="course-draft-review">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><ClipboardCheck :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">核对课程导入草稿</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            草稿尚未写入正式日程。请核对解析/识别结果、修正校验问题并保存，再主动确认。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="draft-meta" data-testid="draft-meta">
          <span class="meta-chip">来源：{{ COURSE_SOURCE_LABELS[draft.source] ?? draft.source }}</span>
          <span v-if="draft.file_name" class="meta-chip">{{ draft.file_name }}</span>
          <span class="meta-chip">修订 {{ draft.revision }}</span>
          <span class="meta-chip" :class="{ 'is-readonly': readOnly }">{{ COURSE_STATUS_LABELS[draft.status] ?? draft.status }}</span>
        </div>

        <div v-if="readOnly" class="sched-warning" role="status">
          当前草稿状态为「{{ COURSE_STATUS_LABELS[draft.status] ?? draft.status }}」，不能再修改、确认或取消。请关闭此窗口并重新开始导入。
        </div>

        <div v-if="draft.replace_table_id" class="sched-info" data-testid="draft-replace-info">
          <strong>将替换当前生效课程表。</strong>
          草稿基于课程表修订 {{ draft.base_table_revision }} 创建；确认时后端会再次校验基准版本，避免覆盖其他人的更新。
        </div>

        <section v-if="validationErrors.length" class="issue-box is-error" aria-label="草稿校验问题" data-testid="draft-validation-errors">
          <h4><TriangleAlert :size="14" /> 仍有 {{ validationErrors.length }} 项校验问题需要修正</h4>
          <p class="issue-hint">以下是上一次保存/解析时的结果；修改后请先保存，再查看新的校验结果。</p>
          <ul>
            <li v-for="(message, index) in validationErrors" :key="`err-${index}`">{{ message }}</li>
          </ul>
        </section>
        <p v-else class="sched-success" data-testid="draft-validation-passed">
          <CheckCircle2 :size="14" class="mt-0.5 shrink-0" />
          <span>当前草稿没有校验问题；确认时后端仍会再次校验并原子写入。</span>
        </p>

        <section v-if="draft.parse_messages.length" class="issue-box" aria-label="解析提示" data-testid="draft-parse-messages">
          <h4><Info :size="14" /> 解析提示（{{ draft.parse_messages.length }}）</h4>
          <ul>
            <li v-for="(message, index) in draft.parse_messages" :key="`msg-${index}`">{{ message }}</li>
          </ul>
        </section>

        <CourseDraftFields v-model="form" :class="{ 'is-locked': readOnly || busy }"/>

        <section class="confirm-box" aria-label="确认生成真实课程日程">
          <h4><ListChecks :size="14" /> 确认并写入真实日程</h4>
          <p v-if="validationErrors.length" class="confirm-block-reason">仍有校验问题，修正并保存后才能确认。</p>
          <p v-else-if="dirty" class="confirm-block-reason">你有未保存的修改，请先点击「保存草稿修改」再确认。</p>
          <label class="sched-check">
            <input
              v-model="acknowledged"
              type="checkbox"
              data-testid="draft-confirm-checkbox"
              :disabled="busy || readOnly || dirty || validationErrors.length > 0"
            />
            <span>
              我已逐项核对学期、第一教学周、节次时间映射与课程行，并确认按以上内容生成真实课程日程（如已有课程表则替换之）。
            </span>
          </label>
        </section>

        <p v-if="notice" class="sched-success" role="status" data-testid="draft-review-notice">
          <CheckCircle2 :size="14" class="mt-0.5 shrink-0" /><span>{{ notice }}</span>
        </p>
        <p v-if="error" class="sched-error" role="alert" data-testid="draft-review-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ error }}</span>
        </p>
      </div>

      <div class="sched-dialog-foot review-foot">
        <Button
          variant="ghost"
          class="!text-[#A45151] hover:!bg-[#FFF1F1]"
          data-testid="draft-cancel"
          :disabled="busy || readOnly"
          @click="cancel"
        >
          取消导入
        </Button>
        <span class="foot-spacer" />
        <Button variant="outline" :disabled="busy" data-testid="draft-close" @click="requestClose">关闭</Button>
        <Button
          variant="outline"
          data-testid="draft-save"
          :disabled="busy || readOnly || !dirty"
          @click="save"
        >
          <LoaderCircle v-if="busy && dirty" :size="14" class="sched-spin" />
          {{ dirty ? '保存草稿修改' : '草稿已是最新' }}
        </Button>
        <Button :disabled="!canConfirm" data-testid="draft-confirm-button" @click="confirm">
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          {{ busy ? '正在处理…' : '确认并生成课程日程' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.draft-meta { display: flex; flex-wrap: wrap; gap: 5px; }
.meta-chip { padding: 2px 8px; border-radius: 999px; background: #f1f2f8; color: #61657e; font-size: 10px; line-height: 1.6; }
.meta-chip.is-readonly { background: #fff4df; color: #8a5a12; }
.issue-box { padding: 10px 12px; border: 1px solid #e5e7f2; border-radius: 10px; background: #fafbfe; }
.issue-box.is-error { border-color: #f0d5b6; background: #fffaf2; }
.issue-box h4, .confirm-box h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #40435f; font-size: 11.5px; font-weight: 600; }
.issue-box.is-error h4 { color: #885b1c; }
.issue-box ul { margin: 6px 0 0; padding-left: 17px; color: #4f526d; font-size: 11px; line-height: 1.75; }
.issue-box li { overflow-wrap: anywhere; }
.issue-hint { margin: 4px 0 0; color: #8a753c; font-size: 10px; line-height: 1.6; }
.is-locked { opacity: 0.75; pointer-events: none; }
.confirm-box { display: grid; gap: 7px; padding: 11px 12px; border: 1px solid #dfe3fb; border-radius: 11px; background: #f8f9ff; }
.confirm-block-reason { margin: 0; color: #8a5a12; font-size: 10.5px; line-height: 1.6; }
.review-foot { align-items: center; }
.foot-spacer { flex: 1 1 auto; }
@media (max-width: 720px) {
  .foot-spacer { display: none; }
  .review-foot { justify-content: stretch; }
  .review-foot :deep(button) { flex: 1 1 auto; }
}
</style>

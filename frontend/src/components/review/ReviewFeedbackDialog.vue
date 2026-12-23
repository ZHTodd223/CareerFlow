<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { CircleAlert, MessageSquarePlus, X } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { APPLICATION_STATUS_META, APPLICATION_STATUS_ORDER } from '@/lib/applications'
import { REVIEW_FEEDBACK_SOURCE_HINTS, REVIEW_FEEDBACK_SOURCE_LABELS } from '@/lib/review'
import type { ApplicationStatus, FeedbackSource } from '@/types/applications'
import type { FeedbackCreatePayload, ReviewApplicationOption } from '@/types/review'

const props = defineProps<{
  open: boolean
  applications: ReviewApplicationOption[]
  initialApplicationId: string | null
  busy: boolean
  error: string
  isMock: boolean
}>()

const emit = defineEmits<{
  'update:open': [open: boolean]
  submit: [payload: FeedbackCreatePayload]
}>()

const SOURCE_ORDER: FeedbackSource[] = ['recruiter', 'self_review', 'unknown']

const applicationId = ref('')
const source = ref<FeedbackSource>('self_review')
const content = ref('')
const relatedStatus = ref<string>('none')
const occurredAtLocal = ref('')
const localError = ref('')
const contentLength = computed(() => content.value.trim().length)

watch(
  () => props.open,
  (open) => {
    if (!open) return
    const initial = props.initialApplicationId
    applicationId.value =
      initial && props.applications.some((item) => item.application_id === initial)
        ? initial
        : (props.applications[0]?.application_id ?? '')
    source.value = 'self_review'
    content.value = ''
    relatedStatus.value = 'none'
    occurredAtLocal.value = ''
    localError.value = ''
  },
  { immediate: true },
)

function setOpen(open: boolean): void {
  if (!props.busy) emit('update:open', open)
}

function submit(): void {
  localError.value = ''
  if (!applicationId.value) {
    localError.value = '请选择要关联的投递记录。'
    return
  }
  if (!content.value.trim()) {
    localError.value = '反馈内容不能为空；没有真实反馈时可以留空，不必编造原因。'
    return
  }
  if (content.value.trim().length > 2000) {
    localError.value = '反馈内容不能超过 2000 字符。'
    return
  }
  let occurred_at: string | undefined
  if (occurredAtLocal.value) {
    const parsed = new Date(occurredAtLocal.value)
    if (Number.isNaN(parsed.getTime())) {
      localError.value = '反馈发生时间格式无效，请重新选择。'
      return
    }
    occurred_at = parsed.toISOString()
  }
  emit('submit', {
    application_id: applicationId.value,
    content: content.value.trim(),
    source: source.value,
    related_status: relatedStatus.value === 'none' ? null : (relatedStatus.value as ApplicationStatus),
    ...(occurred_at ? { occurred_at } : {}),
  })
}
</script>

<template>
  <Dialog :open="open" @update:open="setOpen">
    <DialogContent show-close-button class="review-dialog max-w-[600px]" data-testid="review-feedback-dialog">
      <div class="dialog-head">
        <span class="dialog-icon"><MessageSquarePlus :size="18" /></span>
        <div>
          <DialogTitle class="dialog-title">新增反馈与经验记录</DialogTitle>
          <DialogDescription class="dialog-desc">
            记录真实反馈；它不会推进投递状态，也不会写入状态历史。
          </DialogDescription>
        </div>
      </div>
      <div class="dialog-body">
        <p v-if="isMock" class="dialog-info">
          当前是合成演示模式：只会写入本页面内存，不会请求真实后端，也不会持久化。
        </p>
        <div class="field">
          <label class="label" for="review-feedback-app">关联投递岗位与企业</label>
          <select id="review-feedback-app" v-model="applicationId" class="input" :disabled="busy">
            <option v-if="!applications.length" value="">暂无可关联的投递记录</option>
            <option v-for="item in applications" :key="item.application_id" :value="item.application_id">
              {{ item.company }} · {{ item.job_title }}（{{ APPLICATION_STATUS_META[item.status].label }}）
            </option>
          </select>
        </div>

        <fieldset class="field">
          <legend class="label">反馈来源（请如实选择，不把个人推测标成招聘方结论）</legend>
          <div class="source-grid">
            <label
              v-for="item in SOURCE_ORDER"
              :key="item"
              class="source-option"
              :class="{ 'is-active': source === item }"
              :data-testid="`review-feedback-source-${item}`"
            >
              <input v-model="source" type="radio" name="feedback-source" :value="item" :disabled="busy" />
              <span>
                <strong>{{ REVIEW_FEEDBACK_SOURCE_LABELS[item] }}</strong>
                <small>{{ REVIEW_FEEDBACK_SOURCE_HINTS[item] }}</small>
              </span>
            </label>
          </div>
        </fieldset>

        <div class="field">
          <label class="label" for="review-feedback-content">反馈内容</label>
          <textarea
            id="review-feedback-content"
            v-model="content"
            class="input textarea"
            rows="5"
            maxlength="2000"
            placeholder="例如：招聘方邮件说岗位已招满；或我自己的复盘：项目描述缺少量化结果。"
            :disabled="busy"
            data-testid="review-feedback-content"
          />
          <div class="field-row">
            <span class="hint">没有真实反馈时可以留空；不要编造招聘方的拒绝原因。</span>
            <span class="counter">{{ contentLength }} / 2000</span>
          </div>
        </div>

        <div class="two-fields">
          <div class="field">
            <label class="label" for="review-feedback-status">关联状态（可选）</label>
            <select id="review-feedback-status" v-model="relatedStatus" class="input" :disabled="busy">
              <option value="none">不关联状态</option>
              <option v-for="status in APPLICATION_STATUS_ORDER" :key="status" :value="status">
                {{ APPLICATION_STATUS_META[status].label }}
              </option>
            </select>
          </div>
          <div class="field">
            <label class="label" for="review-feedback-time">反馈发生时间（可选）</label>
            <input id="review-feedback-time" v-model="occurredAtLocal" type="datetime-local" class="input" :disabled="busy" />
            <span class="hint">留空则使用保存时间；仅用于展示与证据时间对照。</span>
          </div>
        </div>

        <p v-if="localError || error" class="dialog-error" role="alert">
          <CircleAlert :size="14" /><span>{{ localError || error }}</span>
        </p>
      </div>
      <div class="dialog-foot">
        <Button variant="outline" size="sm" :disabled="busy" @click="setOpen(false)">
          <X :size="13" /> 取消
        </Button>
        <Button size="sm" :disabled="busy || !applications.length" data-testid="review-feedback-submit" @click="submit">
          {{ busy ? '保存中…' : '保存反馈' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.review-dialog { max-height: calc(100dvh - 24px); overflow-y: auto; }
.dialog-head { display: flex; align-items: flex-start; gap: 12px; padding: 20px 22px 12px; }
.dialog-icon { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; background: #eef0ff; color: #6366f1; }
.dialog-title { margin: 0; color: #242438; font-size: 17px; font-weight: 600; letter-spacing: -0.015em; }
.dialog-desc { margin: 4px 0 0; color: #73778e; font-size: 11.5px; line-height: 1.6; }
.dialog-body { display: grid; gap: 12px; padding: 4px 22px 16px; }
.dialog-info { margin: 0; border: 1px solid #d9d1fb; border-radius: 9px; background: #f5f2ff; padding: 8px 10px; color: #61578e; font-size: 11px; line-height: 1.65; }
.field { display: grid; min-width: 0; align-content: start; gap: 5px; border: 0; margin: 0; padding: 0; }
.label { display: block; color: #5a5e78; font-size: 11px; font-weight: 500; line-height: 1.5; padding: 0; }
.input { width: 100%; height: 36px; min-width: 0; border: 1px solid #dde0ee; border-radius: 9px; background: #ffffff; padding: 0 10px; color: #242438; font-family: inherit; font-size: 12px; outline: none; transition: border-color 150ms ease, box-shadow 150ms ease; }
.input:focus { border-color: #aeb3f7; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.12); }
.input:disabled { background: #f6f7fb; color: #8a8ea4; }
.textarea { height: auto; min-height: 112px; padding: 9px 10px; line-height: 1.65; resize: vertical; }
.hint { margin: 0; color: #7f8399; font-size: 10.5px; line-height: 1.65; }
.counter { flex: 0 0 auto; color: #8a8ea4; font-size: 10px; }
.field-row { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.two-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.source-grid { display: grid; gap: 6px; }
.source-option { display: flex; align-items: flex-start; gap: 8px; border: 1px solid #e7e9f2; border-radius: 9px; padding: 8px 10px; cursor: pointer; transition: border-color 150ms ease, background-color 150ms ease; }
.source-option.is-active { border-color: #b8bcf5; background: #f8f9ff; }
.source-option input { margin: 2px 0 0; width: 14px; height: 14px; flex: 0 0 auto; accent-color: #6366f1; }
.source-option span { display: grid; gap: 1px; }
.source-option strong { color: #34364f; font-size: 11.5px; font-weight: 600; }
.source-option small { color: #7f8399; font-size: 10.5px; line-height: 1.55; }
.dialog-error { display: flex; align-items: flex-start; gap: 6px; margin: 0; border: 1px solid #f0cdcb; border-radius: 9px; background: #fff5f4; padding: 9px 10px; color: #a74646; font-size: 11.5px; line-height: 1.6; overflow-wrap: anywhere; }
.dialog-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 22px 18px; border-top: 1px solid #eef0f6; }
@media (max-width: 560px) {
  .dialog-head { padding: 18px 18px 10px; }
  .dialog-body { padding: 4px 18px 14px; }
  .dialog-foot { padding: 12px 18px 16px; flex-wrap: wrap; }
  .two-fields { grid-template-columns: minmax(0, 1fr); }
}
</style>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { CircleAlert, ListTodo, LoaderCircle, Plus, Trash2, TriangleAlert } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  addDaysToKey,
  formatInstant,
  instantToZonedInput,
  MAIL_EVENT_LABELS,
  MAIL_EVENT_STATUS_LABELS,
  pad2,
  parseOptionalInt,
  toDateKeyInZone,
  zonedInputToIso,
} from '@/lib/schedule'
import type { JobMailEvent, PlanningCreateRequest } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  event: JobMailEvent
  timezone: string
  busy: boolean
  error: string
}>()

const emit = defineEmits<{ close: []; submit: [payload: PlanningCreateRequest] }>()

interface WindowForm {
  start: string
  end: string
}

const fallbackTitle = computed(() => {
  const parts = [props.event.company, props.event.position].filter((value) => value.trim())
  if (parts.length) return parts.join(' · ')
  return MAIL_EVENT_LABELS[props.event.event_type] ?? '招聘事件'
})

const title = ref(fallbackTitle.value)
const targetStart = ref(props.event.event_time ? instantToZonedInput(props.event.event_time, props.timezone) : '')
const targetEnd = ref(
  props.event.event_time
    ? instantToZonedInput(new Date(new Date(props.event.event_time).getTime() + 60 * 60000), props.timezone)
    : '',
)
const bufferMinutes = ref<number | string>(0)
const agreed = ref(false)
const localError = ref('')

const todayKey = toDateKeyInZone(new Date().toISOString(), props.timezone)

function defaultWindow(offset: number, morning: boolean): WindowForm {
  const dayKey = addDaysToKey(todayKey, offset)
  return morning
    ? { start: `${dayKey}T09:30`, end: `${dayKey}T12:00` }
    : { start: `${dayKey}T14:00`, end: `${dayKey}T17:30` }
}

const candidateWindows = ref<WindowForm[]>([
  defaultWindow(1, true),
  defaultWindow(1, false),
  defaultWindow(2, true),
  defaultWindow(2, false),
  defaultWindow(3, true),
  defaultWindow(3, false),
  defaultWindow(4, true),
  defaultWindow(4, false),
])

function addWindow(): void {
  if (candidateWindows.value.length >= 20) return
  const nextOffset = 5 + Math.max(0, candidateWindows.value.length - 8)
  const dayKey = addDaysToKey(todayKey, Math.min(nextOffset, 10))
  candidateWindows.value.push({ start: `${dayKey}T09:30`, end: `${dayKey}T12:00` })
}

function removeWindow(index: number): void {
  if (props.busy) return
  candidateWindows.value.splice(index, 1)
}

function requestClose(): void {
  if (!props.busy) emit('close')
}

function previewWindow(window: WindowForm): string {
  try {
    if (!window.start || !window.end) return '请填写完整的开始与结束时间'
    return formatInstant(zonedInputToIso(window.start, props.timezone), props.timezone) + ' – ' + formatInstant(zonedInputToIso(window.end, props.timezone), props.timezone)
  } catch {
    return ''
  }
}

function submit(): void {
  if (props.busy) return
  localError.value = ''
  if (!agreed.value) {
    localError.value = '请先勾选确认：你已核对事件证据并确认创建规划任务。'
    return
  }
  if (!title.value.trim()) {
    localError.value = '请填写规划目标标题。'
    return
  }
  if (!targetStart.value || !targetEnd.value) {
    localError.value = '请填写目标开始与结束时间（邮件未提供时间时需要手工录入）。'
    return
  }
  let startIso = ''
  let endIso = ''
  try {
    startIso = zonedInputToIso(targetStart.value, props.timezone)
    endIso = zonedInputToIso(targetEnd.value, props.timezone)
  } catch {
    localError.value = '目标时间格式无效，请重新选择。'
    return
  }
  if (new Date(endIso).getTime() <= new Date(startIso).getTime()) {
    localError.value = '目标结束时间必须晚于开始时间。'
    return
  }
  if (!candidateWindows.value.length) {
    localError.value = '请至少提供一个候选时间窗口。'
    return
  }
  const windows: Array<{ start: string; end: string }> = []
  for (let index = 0; index < candidateWindows.value.length; index += 1) {
    const raw = candidateWindows.value[index]
    if (!raw.start || !raw.end) {
      localError.value = `第 ${index + 1} 个候选窗口缺少开始或结束时间。`
      return
    }
    let windowStart = ''
    let windowEnd = ''
    try {
      windowStart = zonedInputToIso(raw.start, props.timezone)
      windowEnd = zonedInputToIso(raw.end, props.timezone)
    } catch {
      localError.value = `第 ${index + 1} 个候选窗口时间格式无效。`
      return
    }
    if (new Date(windowEnd).getTime() <= new Date(windowStart).getTime()) {
      localError.value = `第 ${index + 1} 个候选窗口的结束时间必须晚于开始时间。`
      return
    }
    windows.push({ start: windowStart, end: windowEnd })
  }
  const buffer = parseOptionalInt(bufferMinutes.value)
  if (buffer === null || buffer < 0) {
    localError.value = '缓冲分钟数必须是大于等于 0 的整数。'
    return
  }
  emit('submit', {
    event_id: props.event.event_id,
    title: title.value.trim(),
    start: startIso,
    end: endIso,
    candidate_windows: windows,
    buffer_minutes: buffer,
    confirmed: true,
  })
}

// 时间段标签中用于辅助展示的分钟格式，避免不同浏览器对 Intl 输出的差异。
void pad2
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[760px]" data-testid="planning-create-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><ListTodo :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">创建规划任务</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            基于来源招聘事件创建并启动规划工作流。目标时间与候选窗口会预填，但必须由你人工核对并确认；系统不会自动发送邮件或改期。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="source-card" data-testid="planning-event-summary">
          <div class="min-w-0 flex-1">
            <span class="source-label">来源招聘事件</span>
            <strong>{{ event.company || '未识别公司' }}<template v-if="event.position"> · {{ event.position }}</template></strong>
            <p>
              {{ MAIL_EVENT_LABELS[event.event_type] ?? event.event_type }} ·
              {{ MAIL_EVENT_STATUS_LABELS[event.status] ?? event.status }} ·
              {{ event.event_time ? formatInstant(event.event_time, timezone) : '邮件未给出明确活动时间' }}
            </p>
          </div>
        </div>
        <ul v-if="event.warnings.length" class="warning-list" data-testid="planning-event-warnings">
          <li v-for="(warning, index) in event.warnings" :key="`pw-${index}`"><TriangleAlert :size="12" /> {{ warning }}</li>
        </ul>

        <div class="sched-field">
          <label class="sched-label" for="planning-title">规划目标标题</label>
          <input id="planning-title" v-model="title" class="sched-input" maxlength="200" data-testid="planning-create-title" :disabled="busy" />
        </div>

        <div class="form-grid two">
          <div class="sched-field">
            <label class="sched-label" for="planning-start">对方给定的开始时间（{{ timezone }}）</label>
            <input id="planning-start" v-model="targetStart" type="datetime-local" class="sched-input" data-testid="planning-create-start" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="planning-end">对方给定的结束时间（{{ timezone }}）</label>
            <input id="planning-end" v-model="targetEnd" type="datetime-local" class="sched-input" data-testid="planning-create-end" :disabled="busy" />
          </div>
        </div>
        <p class="sched-hint">目标时间未填写时无法创建；如果邮件中的时间有时区或时长警告，请回到证据面板核对原文后再填写。</p>

        <div class="sched-field">
          <label class="sched-label" for="planning-buffer">与已有日程之间要求的缓冲（分钟，可填 0）</label>
          <input id="planning-buffer" v-model="bufferMinutes" type="number" min="0" step="1" class="sched-input buffer-input" data-testid="planning-buffer" :disabled="busy" />
        </div>

        <section class="window-section" aria-label="候选时间窗口">
          <div class="window-head">
            <div>
              <h4>可协商的候选时间窗口（{{ candidateWindows.length }} / 20）</h4>
              <p class="sched-hint">只有落在这些窗口内、且与已有真实日程不冲突的时段才会成为候选。请至少保留一个窗口。</p>
            </div>
            <button type="button" class="add-window-btn" data-testid="planning-add-window" :disabled="busy || candidateWindows.length >= 20" @click="addWindow">
              <Plus :size="12" /> 添加候选窗口
            </button>
          </div>
          <div v-for="(window, index) in candidateWindows" :key="`window-${index}`" class="window-row" :data-testid="`planning-window-${index}`">
            <span class="window-index">{{ index + 1 }}</span>
            <div class="window-fields">
              <div class="sched-field">
                <label class="sched-label">开始</label>
                <input v-model="window.start" type="datetime-local" class="sched-input" :aria-label="`第 ${index + 1} 个候选窗口开始时间`" :data-testid="`planning-window-${index}-start`" :disabled="busy" />
              </div>
              <div class="sched-field">
                <label class="sched-label">结束</label>
                <input v-model="window.end" type="datetime-local" class="sched-input" :aria-label="`第 ${index + 1} 个候选窗口结束时间`" :data-testid="`planning-window-${index}-end`" :disabled="busy" />
              </div>
            </div>
            <button type="button" class="remove-window-btn" :disabled="busy" :aria-label="`删除第 ${index + 1} 个候选窗口`" :data-testid="`planning-window-remove-${index}`" @click="removeWindow(index)">
              <Trash2 :size="13" />
            </button>
            <p v-if="previewWindow(window)" class="window-preview">{{ previewWindow(window) }}</p>
          </div>
        </section>

        <label class="sched-check ack-box">
          <input v-model="agreed" type="checkbox" data-testid="planning-create-ack" :disabled="busy" />
          <span>我已核对招聘事件证据、目标时间、候选窗口与缓冲设置，并明确确认创建并启动规划任务（系统只会记录模拟沟通，不会发送真实邮件）。</span>
        </label>

        <p v-if="localError || error" class="sched-error" role="alert" data-testid="planning-create-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ localError || error }}</span>
        </p>
      </div>

      <div class="sched-dialog-foot">
        <Button variant="outline" :disabled="busy" @click="requestClose">取消</Button>
        <Button :disabled="busy || !agreed" data-testid="planning-create-submit" @click="submit">
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          {{ busy ? '正在创建…' : '确认创建规划任务' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.source-card { padding: 9px 11px; border: 1px solid #e4e6f1; border-radius: 10px; background: #fafbfe; }
.source-label { display: block; color: #8a8ea4; font-size: 10px; }
.source-card strong { display: block; margin-top: 2px; color: #30324c; font-size: 12.5px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.source-card p { margin: 3px 0 0; color: #73778e; font-size: 10.5px; line-height: 1.6; }
.warning-list { display: grid; gap: 4px; margin: 0; padding: 8px 10px; border: 1px solid #efdfc0; border-radius: 9px; background: #fff9ec; list-style: none; color: #7b5c2e; font-size: 10.5px; line-height: 1.65; }
.warning-list li { display: flex; align-items: flex-start; gap: 5px; }
.warning-list svg { flex: 0 0 auto; margin-top: 3px; }
.form-grid { display: grid; gap: 9px; }
.form-grid.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.buffer-input { max-width: 180px; }
.window-section { display: grid; gap: 8px; padding: 10px 11px; border: 1px solid #e7e9f3; border-radius: 11px; background: #fbfbfe; }
.window-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 7px; }
.window-head h4 { margin: 0 0 2px; color: #34364f; font-size: 12px; font-weight: 600; }
.add-window-btn { display: inline-flex; height: 27px; align-items: center; gap: 4px; border: 1px solid #d9dcf3; border-radius: 8px; background: #ffffff; padding: 0 9px; color: #4f54c8; font-family: inherit; font-size: 10.5px; font-weight: 500; white-space: nowrap; }
.add-window-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.window-row { display: grid; grid-template-columns: 22px minmax(0, 1fr) 28px; gap: 6px; align-items: end; padding: 7px 8px; border: 1px solid #e8eaf3; border-radius: 9px; background: #ffffff; }
.window-index { display: inline-flex; width: 21px; height: 21px; align-items: center; justify-content: center; margin-bottom: 6px; border-radius: 999px; background: #eef0ff; color: #4f54c8; font-size: 10px; font-weight: 600; }
.window-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }
.remove-window-btn { display: inline-flex; width: 28px; height: 28px; align-items: center; justify-content: center; margin-bottom: 4px; border: 0; border-radius: 7px; background: transparent; color: #9a9eb3; }
.remove-window-btn:hover { background: #fff1f1; color: #b44545; }
.window-preview { grid-column: 2 / -1; margin: 0; color: #8a8ea4; font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }
.ack-box { padding: 9px 10px; border: 1px solid #e4e6f1; border-radius: 9px; background: #fbfbfe; }
@media (max-width: 560px) {
  .form-grid.two { grid-template-columns: 1fr; }
  .window-fields { grid-template-columns: 1fr; }
  .window-row { grid-template-columns: 22px minmax(0, 1fr) 28px; }
}
</style>

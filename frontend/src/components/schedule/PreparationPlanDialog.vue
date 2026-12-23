<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { CalendarPlus, CircleAlert, LoaderCircle, RefreshCw, Sparkles } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  formatDurationMinutes,
  formatInstantDate,
  formatInstantTime,
  instantToZonedInput,
  parseOptionalInt,
  zonedInputToIso,
} from '@/lib/schedule'
import type {
  PreparationPlanRequest,
  PreparationPlanView,
  PreparationSuggestion,
  ScheduleItem,
} from '@/types/schedule'

const props = defineProps<{
  open: boolean
  targets: ScheduleItem[]
  initialTargetId: string | null
  busy: boolean
  error: string
  timezone: string
  result: PreparationPlanView | null
}>()

const emit = defineEmits<{
  close: []
  generate: [payload: PreparationPlanRequest]
  'create-task': [suggestion: PreparationSuggestion]
  'handoff-ai': [itemId: string]
}>()

const targetId = ref(props.initialTargetId ?? props.targets[0]?.item_id ?? '')
const windowStart = ref('')
const windowEnd = ref('')
const sessionMinutes = ref<number | string>(45)
const maxSessions = ref<number | string>(3)
const bufferMinutes = ref<number | string>(0)
const localError = ref('')

const selectedTarget = computed(() => props.targets.find((item) => item.item_id === targetId.value) ?? null)

function setDefaultWindow(): void {
  const item = selectedTarget.value
  if (!item) return
  const targetStart = new Date(item.time_range.start).getTime()
  const start = new Date(Math.max(Date.now(), targetStart - 3 * 24 * 60 * 60 * 1000))
  windowStart.value = instantToZonedInput(start, props.timezone)
  windowEnd.value = instantToZonedInput(item.time_range.start, props.timezone)
  localError.value = ''
}

watch(() => props.initialTargetId, (value) => {
  if (value) targetId.value = value
}, { immediate: true })
watch(targetId, setDefaultWindow, { immediate: true })

const suggestionRows = computed(() => {
  if (!props.result) return []
  return props.result.suggestions.map((suggestion, index) => ({
    suggestion,
    index,
    dateLabel: formatInstantDate(suggestion.start, props.timezone),
    timeLabel: `${formatInstantTime(suggestion.start, props.timezone)}–${formatInstantTime(suggestion.end, props.timezone)}`,
    durationLabel: formatDurationMinutes(suggestion.duration_minutes),
  }))
})

function requestClose(): void {
  if (!props.busy) emit('close')
}

function submit(): void {
  if (props.busy) return
  localError.value = ''
  const target = selectedTarget.value
  if (!target) {
    localError.value = '请选择一个即将到来的面试或笔试日程。'
    return
  }
  if (!windowStart.value || !windowEnd.value) {
    localError.value = '请填写可安排准备任务的起止时间。'
    return
  }
  let startIso = ''
  let endIso = ''
  try {
    startIso = zonedInputToIso(windowStart.value, props.timezone)
    endIso = zonedInputToIso(windowEnd.value, props.timezone)
  } catch {
    localError.value = '准备时间范围格式无效，请重新选择。'
    return
  }
  if (new Date(endIso).getTime() <= new Date(startIso).getTime()) {
    localError.value = '准备时间范围的结束时间必须晚于开始时间。'
    return
  }
  if (new Date(endIso).getTime() > new Date(target.time_range.start).getTime()) {
    localError.value = '准备时间范围必须在目标面试或笔试开始前结束。'
    return
  }
  const session = parseOptionalInt(sessionMinutes.value)
  const maximum = parseOptionalInt(maxSessions.value)
  const buffer = parseOptionalInt(bufferMinutes.value)
  if (session === null || session < 15 || session > 240) {
    localError.value = '单次准备时长必须在 15–240 分钟之间。'
    return
  }
  if (maximum === null || maximum < 1 || maximum > 6) {
    localError.value = '建议数量必须在 1–6 次之间。'
    return
  }
  if (buffer === null || buffer < 0 || buffer > 240) {
    localError.value = '缓冲时长必须在 0–240 分钟之间。'
    return
  }
  emit('generate', {
    item_id: target.item_id,
    start: startIso,
    end: endIso,
    session_minutes: session,
    max_sessions: maximum,
    buffer_minutes: buffer,
  })
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[700px]" data-testid="preparation-plan-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><Sparkles :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">生成准备任务建议</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            使用真实日程和空闲时间算法，为即将到来的面试或笔试找出不冲突的准备时段。这里只生成建议，不会自动写入。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="sched-field">
          <label class="sched-label" for="prep-target">目标面试 / 笔试</label>
          <select id="prep-target" v-model="targetId" class="sched-input" data-testid="prep-plan-target" :disabled="busy">
            <option v-for="item in targets" :key="item.item_id" :value="item.item_id">
              {{ item.title }} · {{ formatInstantDate(item.time_range.start, timezone) }} {{ formatInstantTime(item.time_range.start, timezone) }}
            </option>
          </select>
        </div>
        <div class="form-grid two">
          <div class="sched-field">
            <label class="sched-label" for="prep-window-start">可安排准备时间（开始，{{ timezone }}）</label>
            <input id="prep-window-start" v-model="windowStart" type="datetime-local" class="sched-input" data-testid="prep-plan-start" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="prep-window-end">可安排准备时间（结束，{{ timezone }}）</label>
            <input id="prep-window-end" v-model="windowEnd" type="datetime-local" class="sched-input" data-testid="prep-plan-end" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="prep-session">单次准备时长（分钟）</label>
            <input id="prep-session" v-model="sessionMinutes" type="number" min="15" max="240" step="1" class="sched-input" data-testid="prep-plan-session" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="prep-max">最多建议次数</label>
            <input id="prep-max" v-model="maxSessions" type="number" min="1" max="6" step="1" class="sched-input" data-testid="prep-plan-max" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="prep-buffer">与其他日程的缓冲（分钟）</label>
            <input id="prep-buffer" v-model="bufferMinutes" type="number" min="0" max="240" step="1" class="sched-input" data-testid="prep-plan-buffer" :disabled="busy" />
          </div>
        </div>
        <div class="search-row">
          <p class="sched-hint">已选目标：{{ selectedTarget?.title || '未选择' }}。空闲时间由后端基于全部日程计算，包含课程、面试与笔试。</p>
          <Button :disabled="busy" data-testid="prep-plan-submit" @click="submit">
            <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
            <RefreshCw v-else :size="13" />
            {{ busy ? '正在计算…' : '生成准备建议' }}
          </Button>
        </div>
        <p v-if="localError || error" class="sched-error" role="alert" data-testid="prep-plan-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ localError || error }}</span>
        </p>
        <section v-if="result" class="prep-result" data-testid="prep-plan-result">
          <div class="prep-result-head">
            <strong>后端空闲计算：{{ result.suggestions.length }} 条准备建议</strong>
            <p>{{ result.message }}</p>
          </div>
          <p v-if="!result.suggestions.length" class="sched-info">可以扩大准备时间范围、缩短单次时长或降低缓冲后重新计算。</p>
          <ul v-else class="prep-list">
            <li v-for="row in suggestionRows" :key="`${row.suggestion.start}-${row.index}`" class="prep-row" :data-testid="`prep-plan-suggestion-${row.index}`">
              <div class="prep-copy">
                <strong>{{ row.suggestion.title }}</strong>
                <span>{{ row.dateLabel }} · {{ row.timeLabel }} · {{ row.durationLabel }}</span>
                <p>{{ row.suggestion.reason }}</p>
              </div>
              <Button variant="outline" size="sm" class="!h-8 !text-[11px]" :disabled="busy" :data-testid="`prep-plan-create-${row.index}`" @click="emit('create-task', row.suggestion)">
                <CalendarPlus :size="13" /> 创建准备任务
              </Button>
            </li>
          </ul>
          <p class="sched-hint">点击「创建准备任务」后才会调用真实日程写入接口，并由后端重新检测冲突。</p>
        </section>
      </div>

      <div class="sched-dialog-foot foot-between">
        <Button variant="outline" :disabled="busy || !selectedTarget" data-testid="prep-plan-handoff" @click="selectedTarget && emit('handoff-ai', selectedTarget.item_id)">
          <Sparkles :size="13" /> 交给 AI 助手深化
        </Button>
        <Button variant="outline" :disabled="busy" @click="requestClose">关闭</Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.form-grid { display: grid; gap: 9px; }
.form-grid.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.search-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.search-row .sched-hint { flex: 1 1 260px; }
.prep-result { display: grid; gap: 8px; padding: 11px 12px; border: 1px solid #e4e7f5; border-radius: 12px; background: #fafaff; }
.prep-result-head strong { display: block; color: #34374f; font-size: 12px; font-weight: 600; }
.prep-result-head p { margin: 3px 0 0; color: #777b95; font-size: 11px; }
.prep-list { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.prep-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 9px; border: 1px solid #e7e9f4; border-radius: 9px; background: #fff; }
.prep-copy { display: grid; gap: 2px; min-width: 0; flex: 1 1 240px; }
.prep-copy strong { color: #34374f; font-size: 12px; font-weight: 600; }
.prep-copy span { color: #626783; font-size: 11px; }
.prep-copy p { margin: 0; color: #8a8ea4; font-size: 10.5px; }
.foot-between { justify-content: space-between; }
@media (max-width: 560px) {
  .form-grid.two { grid-template-columns: 1fr; }
}
</style>
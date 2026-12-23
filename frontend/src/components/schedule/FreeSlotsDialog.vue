<script setup lang="ts">
import { computed, ref } from 'vue'
import { CalendarPlus, CircleAlert, Clock, LoaderCircle, RefreshCw, Search } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  addDaysToKey,
  formatDurationMinutes,
  formatInstantDate,
  formatInstantTime,
  parseOptionalInt,
  toDateKeyInZone,
  zonedInputToIso,
} from '@/lib/schedule'
import type { FreeSlot, FreeSlotResponse, FreeSlotsRequest } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  busy: boolean
  error: string
  timezone: string
  result: FreeSlotResponse | null
}>()

const emit = defineEmits<{
  close: []
  search: [payload: FreeSlotsRequest]
  'create-interview': [slot: FreeSlot]
}>()

const todayKey = toDateKeyInZone(new Date().toISOString(), props.timezone)
const windowStart = ref(`${todayKey}T09:00`)
const windowEnd = ref(`${addDaysToKey(todayKey, 6)}T18:00`)
const minMinutes = ref<number | string>(30)
const bufferMinutes = ref<number | string>(0)
const localError = ref('')

const slotRows = computed(() => {
  if (!props.result) return []
  return props.result.slots.map((slot, index) => ({
    slot,
    index,
    dateLabel: formatInstantDate(slot.start, props.timezone),
    timeLabel: `${formatInstantTime(slot.start, props.timezone)}–${formatInstantTime(slot.end, props.timezone)}`,
    durationLabel: formatDurationMinutes(slot.duration_seconds / 60),
  }))
})

function requestClose(): void {
  if (!props.busy) emit('close')
}

function submit(): void {
  if (props.busy) return
  localError.value = ''
  if (!windowStart.value || !windowEnd.value) {
    localError.value = '请填写查找窗口的开始和结束时间。'
    return
  }
  let startIso = ''
  let endIso = ''
  try {
    startIso = zonedInputToIso(windowStart.value, props.timezone)
    endIso = zonedInputToIso(windowEnd.value, props.timezone)
  } catch {
    localError.value = '窗口时间格式无效，请重新选择。'
    return
  }
  if (new Date(endIso).getTime() <= new Date(startIso).getTime()) {
    localError.value = '窗口结束时间必须晚于开始时间。'
    return
  }
  const minimum = parseOptionalInt(minMinutes.value)
  const buffer = parseOptionalInt(bufferMinutes.value)
  if (minimum === null || minimum < 1) {
    localError.value = '最短时长必须是大于等于 1 的整数分钟。'
    return
  }
  if (buffer === null || buffer < 0) {
    localError.value = '缓冲分钟数必须是大于等于 0 的整数。'
    return
  }
  emit('search', { start: startIso, end: endIso, min_minutes: minimum, buffer_minutes: buffer })
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[660px]" data-testid="free-slots-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><Search :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">查找空闲时间</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            空闲时段由后端基于全部真实日程（含课程、面试、笔试）计算；本操作只读，不会自动创建日程。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="form-grid two">
          <div class="sched-field">
            <label class="sched-label" for="free-window-start">窗口开始（{{ timezone }}）</label>
            <input id="free-window-start" v-model="windowStart" type="datetime-local" class="sched-input" data-testid="free-window-start" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="free-window-end">窗口结束（{{ timezone }}）</label>
            <input id="free-window-end" v-model="windowEnd" type="datetime-local" class="sched-input" data-testid="free-window-end" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="free-min-minutes">最短空闲时长（分钟）</label>
            <input id="free-min-minutes" v-model="minMinutes" type="number" min="1" step="1" class="sched-input" data-testid="free-min-minutes" :disabled="busy" />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="free-buffer-minutes">要求缓冲（分钟）</label>
            <input id="free-buffer-minutes" v-model="bufferMinutes" type="number" min="0" step="1" class="sched-input" data-testid="free-buffer-minutes" :disabled="busy" />
          </div>
        </div>

        <div class="search-row">
          <p class="sched-hint">缓冲时间会在每段已有日程的前后各保留相应分钟数；周末、晚间等没有日程的时间段也会被如实计算。</p>
          <Button :disabled="busy" data-testid="free-slots-submit" @click="submit">
            <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
            <RefreshCw v-else :size="13" />
            {{ busy ? '正在查找…' : '查找空闲时间' }}
          </Button>
        </div>

        <p v-if="localError || error" class="sched-error" role="alert" data-testid="free-slots-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ localError || error }}</span>
        </p>

        <section v-if="result" class="result-section" aria-label="空闲时间结果" data-testid="free-slots-result">
          <div class="result-head">
            <h4><Clock :size="14" /> 后端找到 {{ result.slots.length }} 段空闲时间</h4>
            <p>窗口内最短 {{ result.min_minutes }} 分钟 · 缓冲 {{ result.buffer_minutes }} 分钟</p>
          </div>
          <p v-if="!result.slots.length" class="sched-info">该时间范围内没有满足条件的空闲时段。可以扩大窗口、缩短最短时长或降低缓冲后重新查找。</p>
          <ul v-else class="slot-list">
            <li v-for="row in slotRows" :key="`${row.slot.start}-${row.slot.end}`" class="slot-row" :data-testid="`free-slot-${row.index}`">
              <div class="slot-copy">
                <strong>{{ row.dateLabel }}</strong>
                <span>{{ row.timeLabel }} · {{ row.durationLabel }}</span>
              </div>
              <Button
                variant="outline"
                size="sm"
                class="!h-7 !text-[10.5px]"
                :data-testid="`free-slot-create-${row.index}`"
                :disabled="busy"
                @click="emit('create-interview', row.slot)"
              >
                <CalendarPlus :size="12" /> 新建面试
              </Button>
            </li>
          </ul>
          <p v-if="result.slots.length" class="sched-hint">点击「新建面试」只会打开发起表单并预填时段；仍需你核对并保存后才会创建真实日程。</p>
        </section>
      </div>

      <div class="sched-dialog-foot">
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
.result-section { display: grid; gap: 7px; padding: 11px 12px; border: 1px solid #e6e8f2; border-radius: 11px; background: #fbfbfe; }
.result-head h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #34374f; font-size: 12px; font-weight: 600; }
.result-head p { margin: 3px 0 0; color: #8a8ea4; font-size: 10.5px; }
.slot-list { display: grid; gap: 5px; margin: 0; padding: 0; list-style: none; }
.slot-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 7px; padding: 6px 8px; border: 1px solid #e9ebf4; border-radius: 8px; background: #ffffff; }
.slot-copy { display: grid; gap: 1px; min-width: 0; }
.slot-copy strong { color: #3b3e59; font-size: 11.5px; font-weight: 600; line-height: 1.5; }
.slot-copy span { color: #70748d; font-size: 11px; line-height: 1.5; }
@media (max-width: 560px) {
  .form-grid.two { grid-template-columns: 1fr; }
}
</style>

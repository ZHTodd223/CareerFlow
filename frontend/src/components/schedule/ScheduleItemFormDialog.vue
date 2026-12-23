<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { CalendarPlus, CircleAlert, LoaderCircle, PencilLine } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  CREATABLE_KINDS,
  FLEXIBILITY_LABELS,
  instantToZonedInput,
  SCHEDULE_KIND_META,
  zonedInputToIso,
} from '@/lib/schedule'
import type {
  ScheduleFlexibility,
  ScheduleItem,
  ScheduleItemFormPayload,
  ScheduleKind,
} from '@/types/schedule'

const props = defineProps<{
  open: boolean
  mode: 'create' | 'edit'
  item: ScheduleItem | null
  initialKind: ScheduleKind
  initialStartInput: string
  initialEndInput: string
  timezone: string
  busy: boolean
  error: string
}>()

const emit = defineEmits<{
  close: []
  submit: [payload: ScheduleItemFormPayload]
}>()

const title = ref(props.item?.title ?? '')
const kind = ref<ScheduleKind>(
  props.item && CREATABLE_KINDS.includes(props.item.kind) ? props.item.kind : props.initialKind,
)
const flexibility = ref<ScheduleFlexibility>(props.item?.flexibility ?? 'negotiable')
const startInput = ref(props.item ? instantToZonedInput(props.item.time_range.start, props.timezone) : props.initialStartInput)
const endInput = ref(props.item ? instantToZonedInput(props.item.time_range.end, props.timezone) : props.initialEndInput)
const location = ref(props.item?.location ?? '')
const note = ref(props.item?.note ?? '')
const localError = ref('')

const isEdit = computed(() => props.mode === 'edit')
const dialogTitle = computed(() => (isEdit.value ? '编辑日程' : '新建日程'))

watch(startInput, (value) => {
  if (!value) return
  try {
    const startMs = new Date(zonedInputToIso(value, props.timezone)).getTime()
    if (!Number.isFinite(startMs)) return
    const endMs = endInput.value ? new Date(zonedInputToIso(endInput.value, props.timezone)).getTime() : Number.NaN
    if (!Number.isFinite(endMs) || endMs <= startMs) {
      endInput.value = instantToZonedInput(new Date(startMs + 60 * 60000), props.timezone)
    }
  } catch {
    // 用户正在输入不完整的日期时不做自动调整。
  }
})

function requestClose(): void {
  if (!props.busy) emit('close')
}

function submit(): void {
  if (props.busy) return
  localError.value = ''
  if (!title.value.trim()) {
    localError.value = '请填写日程标题。'
    return
  }
  if (!startInput.value || !endInput.value) {
    localError.value = '请填写开始和结束时间。'
    return
  }
  let startIso = ''
  let endIso = ''
  try {
    startIso = zonedInputToIso(startInput.value, props.timezone)
    endIso = zonedInputToIso(endInput.value, props.timezone)
  } catch {
    localError.value = '时间格式无效，请重新选择。'
    return
  }
  if (new Date(endIso).getTime() <= new Date(startIso).getTime()) {
    localError.value = '结束时间必须晚于开始时间。'
    return
  }
  emit('submit', {
    title: title.value.trim(),
    kind: kind.value,
    flexibility: flexibility.value,
    start: startIso,
    end: endIso,
    location: location.value.trim(),
    note: note.value.trim(),
  })
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[560px]" data-testid="schedule-item-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon">
          <PencilLine v-if="isEdit" :size="18" />
          <CalendarPlus v-else :size="18" />
        </span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">{{ dialogTitle }}</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            {{ isEdit ? '修改后会由后端重新检测冲突；可移动性仅作为你的标注。' : '保存后会写入真实日程，并由后端检测冲突与更新工作区。' }}
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="sched-field">
          <label class="sched-label" for="schedule-item-title">标题</label>
          <input
            id="schedule-item-title"
            v-model="title"
            class="sched-input"
            maxlength="200"
            placeholder="例如：字节跳动 · 前端开发一面"
            data-testid="schedule-item-title-input"
            :disabled="busy"
          />
        </div>

        <div class="form-grid two">
          <div class="sched-field">
            <label class="sched-label" for="schedule-item-kind">类型</label>
            <select id="schedule-item-kind" v-model="kind" class="sched-input" data-testid="schedule-item-kind-select" :disabled="busy">
              <option v-for="option in CREATABLE_KINDS" :key="option" :value="option">
                {{ SCHEDULE_KIND_META[option].label }}
              </option>
            </select>
          </div>
          <div class="sched-field">
            <label class="sched-label" for="schedule-item-flexibility">可移动性（仅标注）</label>
            <select id="schedule-item-flexibility" v-model="flexibility" class="sched-input" data-testid="schedule-item-flexibility-select" :disabled="busy">
              <option v-for="option in (['fixed', 'negotiable', 'preferred'] as const)" :key="option" :value="option">
                {{ FLEXIBILITY_LABELS[option] }}
              </option>
            </select>
          </div>
        </div>

        <div class="form-grid two">
          <div class="sched-field">
            <label class="sched-label" for="schedule-item-start">开始时间（{{ timezone }}）</label>
            <input
              id="schedule-item-start"
              v-model="startInput"
              type="datetime-local"
              class="sched-input"
              data-testid="schedule-item-start-input"
              :disabled="busy"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label" for="schedule-item-end">结束时间（{{ timezone }}）</label>
            <input
              id="schedule-item-end"
              v-model="endInput"
              type="datetime-local"
              class="sched-input"
              data-testid="schedule-item-end-input"
              :disabled="busy"
            />
          </div>
        </div>

        <div class="sched-field">
          <label class="sched-label" for="schedule-item-location">地点（可选）</label>
          <input
            id="schedule-item-location"
            v-model="location"
            class="sched-input"
            maxlength="200"
            placeholder="线上会议 / 教学楼 A101"
            data-testid="schedule-item-location-input"
            :disabled="busy"
          />
        </div>

        <div class="sched-field">
          <label class="sched-label" for="schedule-item-note">备注（可选）</label>
          <textarea
            id="schedule-item-note"
            v-model="note"
            class="sched-input"
            maxlength="1000"
            rows="3"
            placeholder="需要准备的资料或提醒"
            data-testid="schedule-item-note-input"
            :disabled="busy"
          />
        </div>

        <p v-if="isEdit" class="sched-hint">
          你只能编辑非课程日程；课程日程请通过「管理课程表」维护。保存时会携带当前 updated_at 做并发保护。
        </p>
        <p v-if="localError || error" class="sched-error" role="alert" data-testid="schedule-item-form-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ localError || error }}</span>
        </p>
      </div>

      <div class="sched-dialog-foot">
        <Button variant="outline" :disabled="busy" @click="requestClose">取消</Button>
        <Button :disabled="busy" data-testid="schedule-item-submit" @click="submit">
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          {{ busy ? '正在保存…' : isEdit ? '保存修改' : '创建日程' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.form-grid { display: grid; gap: 10px; }
.form-grid.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
@media (max-width: 520px) {
  .form-grid.two { grid-template-columns: 1fr; }
}
</style>

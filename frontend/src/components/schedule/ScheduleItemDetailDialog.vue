<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  CalendarDays,
  CircleAlert,
  Clock,
  Info,
  LoaderCircle,
  MapPin,
  PencilLine,
  Sparkles,
  Trash2,
  TriangleAlert,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  conflictKindLabel,
  describeConflictDetail,
  FLEXIBILITY_LABELS,
  formatTimeRange,
  formatUpdatedAt,
  SCHEDULE_KIND_META,
} from '@/lib/schedule'
import type { ConflictResult, ScheduleItem } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  item: ScheduleItem
  items: ScheduleItem[]
  conflicts: ConflictResult[]
  timezone: string
  busy: boolean
  error: string
}>()

const emit = defineEmits<{
  close: []
  edit: [item: ScheduleItem]
  delete: [itemId: string]
  handoff: [itemId: string]
  'open-item': [itemId: string]
}>()

const confirmingDelete = ref(false)
const isCourse = computed(() => props.item.kind === 'course')
const meta = computed(() => SCHEDULE_KIND_META[props.item.kind])

watch(
  () => props.item.item_id,
  () => {
    confirmingDelete.value = false
  },
)

const conflictRows = computed(() => {
  return props.conflicts.map((conflict) => {
    const otherId =
      conflict.first_item_id === props.item.item_id ? conflict.second_item_id : conflict.first_item_id
    const other = props.items.find((candidate) => candidate.item_id === otherId)
    return { conflict, otherId, otherTitle: other?.title ?? `日程 ${otherId.slice(0, 8)}`, otherExists: Boolean(other) }
  })
})

function requestClose(): void {
  if (!props.busy) emit('close')
}

function askDelete(): void {
  if (!isCourse.value && !props.busy) confirmingDelete.value = true
}

function confirmDelete(): void {
  if (!isCourse.value && !props.busy) emit('delete', props.item.item_id)
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[580px]" data-testid="schedule-item-detail-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon" :style="{ background: meta.bg, color: meta.accent }">
          <CalendarDays :size="18" />
        </span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">日程详情</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            真实日程与后端冲突检测结果；修改或删除仅对非课程日程开放。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="detail-title-row">
          <h3 class="detail-title" data-testid="schedule-item-detail-title">{{ item.title }}</h3>
          <span
            class="sched-chip"
            :style="{ background: meta.bg, color: meta.text, border: `1px solid ${meta.border}` }"
            data-testid="schedule-item-detail-kind"
          >
            {{ meta.label }}
          </span>
        </div>

        <div class="detail-list">
          <div class="detail-row">
            <Clock :size="14" class="detail-icon" />
            <div>
              <span class="detail-key">时间（{{ timezone }}）</span>
              <strong class="detail-value" data-testid="schedule-item-detail-time">{{ formatTimeRange(item.time_range, timezone) }}</strong>
            </div>
          </div>
          <div class="detail-row">
            <MapPin :size="14" class="detail-icon" />
            <div>
              <span class="detail-key">地点</span>
              <strong class="detail-value">{{ item.location || '未填写' }}</strong>
            </div>
          </div>
          <div class="detail-row">
            <Info :size="14" class="detail-icon" />
            <div>
              <span class="detail-key">可移动性标注 · 更新于 {{ formatUpdatedAt(item.updated_at, timezone) }}</span>
              <strong class="detail-value">{{ FLEXIBILITY_LABELS[item.flexibility] }}</strong>
            </div>
          </div>
        </div>

        <div v-if="item.note" class="detail-note">
          <span class="detail-key">备注</span>
          <p>{{ item.note }}</p>
        </div>

        <div v-if="isCourse" class="sched-info" data-testid="schedule-course-guidance">
          <strong>课程日程为只读</strong>
          <p class="mt-1">该日程由课程表生成，不能在日程详情中编辑或删除。请通过右侧「我的课程表 → 管理课程表」移除或替换课程表。</p>
        </div>

        <section v-if="conflictRows.length" class="conflict-block" aria-label="后端检测到的相关冲突">
          <h4 class="detail-section-title"><TriangleAlert :size="14" /> 后端检测到的相关冲突（{{ conflictRows.length }}）</h4>
          <div v-for="row in conflictRows" :key="`${row.conflict.first_item_id}-${row.conflict.second_item_id}-${row.conflict.kind}`" class="conflict-row">
            <div class="min-w-0 flex-1">
              <strong>{{ conflictKindLabel(row.conflict) }} · 与《{{ row.otherTitle }}》</strong>
              <p>{{ describeConflictDetail(row.conflict) }}</p>
            </div>
            <Button
              v-if="row.otherExists"
              variant="outline"
              size="sm"
              class="!h-7 !text-[10.5px]"
              data-testid="schedule-item-open-conflict-other"
              :disabled="busy"
              @click="emit('open-item', row.otherId)"
            >
              查看另一项
            </Button>
          </div>
        </section>
        <p v-else class="sched-hint">当前工作区范围内，后端没有为该日程返回冲突。</p>

        <div v-if="confirmingDelete" class="delete-confirm" data-testid="schedule-item-delete-panel">
          <p><Trash2 :size="14" /> 确认删除《{{ item.title }}》？删除后不可撤销，后端会重新计算冲突。</p>
        </div>

        <p v-if="error" class="sched-error" role="alert"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ error }}</span></p>
      </div>

      <div class="sched-dialog-foot detail-foot">
        <Button
          variant="outline"
          size="sm"
          class="!text-[11px]"
          data-testid="schedule-item-handoff"
          :disabled="busy"
          @click="emit('handoff', item.item_id)"
        >
          <Sparkles :size="13" /> 让 AI 助手分析
        </Button>
        <span class="foot-spacer" />
        <template v-if="confirmingDelete">
          <Button variant="outline" :disabled="busy" @click="confirmingDelete = false">取消</Button>
          <Button class="!bg-[#C24141] !shadow-none hover:!bg-[#A83737]" :disabled="busy" data-testid="schedule-item-delete-confirm" @click="confirmDelete">
            <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
            {{ busy ? '正在删除…' : '确认删除' }}
          </Button>
        </template>
        <template v-else>
          <Button variant="outline" :disabled="busy" @click="requestClose">关闭</Button>
          <template v-if="!isCourse">
            <Button variant="outline" :disabled="busy" data-testid="schedule-item-edit" @click="emit('edit', item)">
              <PencilLine :size="13" /> 编辑
            </Button>
            <Button variant="ghost" class="!text-[#B44545] hover:!bg-[#FFF3F3]" :disabled="busy" data-testid="schedule-item-delete" @click="askDelete">
              <Trash2 :size="13" /> 删除
            </Button>
          </template>
        </template>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.detail-title-row { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 8px; }
.detail-title { margin: 0; color: #242438; font-size: 17px; font-weight: 600; line-height: 1.45; letter-spacing: -0.015em; overflow-wrap: anywhere; }
.detail-list { display: grid; gap: 9px; padding: 11px 12px; border: 1px solid #e8eaf3; border-radius: 10px; background: #fbfbfe; }
.detail-row { display: flex; align-items: flex-start; gap: 8px; }
.detail-icon { margin-top: 2px; flex: 0 0 auto; color: #7f83a0; }
.detail-key { display: block; color: #8a8ea4; font-size: 10px; line-height: 1.5; }
.detail-value { display: block; color: #34364f; font-size: 12px; font-weight: 500; line-height: 1.55; overflow-wrap: anywhere; }
.detail-note { padding: 9px 11px; border: 1px solid #e8eaf3; border-radius: 10px; background: #fbfbfe; }
.detail-note p { margin: 3px 0 0; color: #454862; font-size: 11.5px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.sched-info strong { font-weight: 600; }
.conflict-block { display: grid; gap: 7px; }
.detail-section-title { display: flex; align-items: center; gap: 5px; margin: 0; color: #6f4b16; font-size: 11.5px; font-weight: 600; }
.conflict-row { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid #f0e0c4; border-radius: 9px; background: #fffaef; }
.conflict-row strong { color: #6b4a1e; font-size: 11.5px; font-weight: 600; }
.conflict-row p { margin: 2px 0 0; color: #87663c; font-size: 10.5px; line-height: 1.55; }
.delete-confirm { padding: 9px 11px; border: 1px solid #f0cdcb; border-radius: 9px; background: #fff5f4; color: #9b3c3c; font-size: 11.5px; line-height: 1.65; }
.delete-confirm p { display: flex; align-items: flex-start; gap: 6px; margin: 0; }
.detail-foot { flex-wrap: wrap; }
.foot-spacer { flex: 1 1 auto; }
@media (max-width: 520px) {
  .foot-spacer { display: none; }
  .detail-foot { justify-content: stretch; }
}
</style>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight } from 'lucide-vue-next'
import {
  buildDaySegments,
  conflictItemIds,
  formatTimeRange,
  HOUR_HEIGHT,
  pad2,
  SCHEDULE_KIND_META,
  SCHEDULE_KIND_ORDER,
  weekdayOfKey,
  WEEKDAY_SHORT,
  zonedParts,
  type DaySegment,
} from '@/lib/schedule'
import type {
  ConflictResult,
  ScheduleItem,
  ScheduleKind,
  ScheduleViewMode,
} from '@/types/schedule'

const props = defineProps<{
  viewMode: ScheduleViewMode
  days: string[]
  monthKey: string
  rangeLabel: string
  todayKey: string
  timezone: string
  nowIso: string
  items: ScheduleItem[]
  conflicts: ConflictResult[]
}>()

const emit = defineEmits<{
  prev: []
  next: []
  today: []
  'update:viewMode': [mode: ScheduleViewMode]
  'slot-click': [payload: { dayKey: string; startTime: string }]
  'item-click': [item: ScheduleItem]
  'day-select': [dayKey: string]
}>()

const SLOT_MINUTES = 30
const SLOTS_PER_DAY = (24 * 60) / SLOT_MINUTES
const slotTimes = Array.from({ length: SLOTS_PER_DAY }, (_, index) => {
  const minutes = index * SLOT_MINUTES
  return `${pad2(Math.floor(minutes / 60))}:${pad2(minutes % 60)}`
})

const visibleKinds = ref<ScheduleKind[]>([...SCHEDULE_KIND_ORDER])
const scrollEl = ref<HTMLDivElement | null>(null)

function toggleKind(kind: ScheduleKind): void {
  if (visibleKinds.value.includes(kind)) {
    visibleKinds.value = visibleKinds.value.filter((item) => item !== kind)
  } else {
    visibleKinds.value = [...visibleKinds.value, kind]
  }
}

const filteredItems = computed(() => props.items.filter((item) => visibleKinds.value.includes(item.kind)))
const hiddenCount = computed(() => props.items.length - filteredItems.value.length)
const conflictIds = computed(() => conflictItemIds(props.conflicts))
const segmentsByDay = computed(() => buildDaySegments(filteredItems.value, props.days, props.timezone))

const nowMinute = computed<number | null>(() => {
  if (!props.nowIso) return null
  try {
    const parts = zonedParts(props.nowIso, props.timezone)
    return parts.hour * 60 + parts.minute
  } catch {
    return null
  }
})

const zoneLabel = computed(() => `时区 ${props.timezone}`)

function hourLabel(minute: number): string {
  const clamped = Math.min(24 * 60, Math.max(0, Math.round(minute)))
  return `${pad2(Math.floor(clamped / 60))}:${pad2(clamped % 60)}`
}

function dayLabel(dayKey: string): string {
  const [, month, day] = dayKey.split('-').map(Number)
  return `${month}月${day}日 周${WEEKDAY_SHORT[weekdayOfKey(dayKey) - 1]}`
}

function segmentsForDay(dayKey: string): DaySegment[] {
  return segmentsByDay.value[dayKey] ?? []
}

function segmentStyle(segment: DaySegment): Record<string, string> {
  const top = (segment.startMinute / 60) * HOUR_HEIGHT
  const height = Math.max(0, ((segment.endMinute - segment.startMinute) / 60) * HOUR_HEIGHT)
  const width = 100 / segment.columnCount
  return {
    top: `${top}px`,
    height: `${height}px`,
    left: `calc(${segment.column * width}% + 2px)`,
    width: `calc(${width}% - 4px)`,
  }
}

function segmentMeta(segment: DaySegment) {
  return SCHEDULE_KIND_META[segment.item.kind]
}

function segmentHasConflict(segment: DaySegment): boolean {
  return conflictIds.value.has(segment.item.item_id)
}

function segmentAria(segment: DaySegment): string {
  const parts = [
    segment.item.title,
    SCHEDULE_KIND_META[segment.item.kind].label,
    formatTimeRange(segment.item.time_range, props.timezone),
  ]
  if (segment.item.location) parts.push(segment.item.location)
  if (segmentHasConflict(segment)) parts.push('后端检测到冲突')
  if (segment.item.kind === 'course') parts.push('课程日程为只读')
  return parts.join('，')
}

function openSlot(dayKey: string, slot: string): void {
  emit('slot-click', { dayKey, startTime: slot })
}

function isToday(dayKey: string): boolean {
  return dayKey === props.todayKey
}

function isOutsideMonth(dayKey: string): boolean {
  return dayKey.slice(0, 7) !== props.monthKey
}

function monthChips(dayKey: string): DaySegment[] {
  return segmentsForDay(dayKey)
}

function scrollToMorning(): void {
  const el = scrollEl.value
  if (!el) return
  el.scrollTop = 7 * HOUR_HEIGHT
}

onMounted(() => {
  void nextTick(scrollToMorning)
})

watch(
  () => [props.viewMode, props.days[0]] as const,
  async ([mode]) => {
    if (mode !== 'week') return
    await nextTick()
    scrollToMorning()
  },
)

// 供父组件在“返回今天”时确认当前周范围；无额外副作用。
defineExpose({ scrollToMorning })
</script>

<template>
  <section class="calendar-card surface-card" data-testid="schedule-calendar" aria-label="日程日历">
    <div class="cal-toolbar">
      <div class="cal-nav">
        <button
          type="button"
          class="cal-nav-btn"
          :aria-label="viewMode === 'week' ? '上一周' : '上一月'"
          data-testid="schedule-prev"
          @click="emit('prev')"
        >
          <ChevronLeft :size="15" />
        </button>
        <button type="button" class="cal-today-btn" data-testid="schedule-today" @click="emit('today')">返回今天</button>
        <button
          type="button"
          class="cal-nav-btn"
          :aria-label="viewMode === 'week' ? '下一周' : '下一月'"
          data-testid="schedule-next"
          @click="emit('next')"
        >
          <ChevronRight :size="15" />
        </button>
        <h2 class="cal-range-label" data-testid="schedule-range-label">{{ rangeLabel }}</h2>
      </div>
      <div class="cal-view-switch" role="group" aria-label="切换日历视图">
        <button
          type="button"
          :class="{ 'is-active': viewMode === 'week' }"
          :aria-pressed="viewMode === 'week'"
          data-testid="schedule-view-week"
          @click="emit('update:viewMode', 'week')"
        >
          周视图
        </button>
        <button
          type="button"
          :class="{ 'is-active': viewMode === 'month' }"
          :aria-pressed="viewMode === 'month'"
          data-testid="schedule-view-month"
          @click="emit('update:viewMode', 'month')"
        >
          月视图
        </button>
      </div>
    </div>

    <div class="cal-filters" role="group" aria-label="日程分类筛选">
      <label
        v-for="kind in SCHEDULE_KIND_ORDER"
        :key="kind"
        class="filter-item"
        :class="{ 'is-off': !visibleKinds.includes(kind) }"
        :data-testid="`schedule-filter-${kind}`"
      >
        <input
          type="checkbox"
          :checked="visibleKinds.includes(kind)"
          :aria-label="`显示${SCHEDULE_KIND_META[kind].label}日程`"
          @change="toggleKind(kind)"
        />
        <span class="filter-dot" :style="{ background: SCHEDULE_KIND_META[kind].accent }" aria-hidden="true" />
        <span>{{ SCHEDULE_KIND_META[kind].label }}</span>
      </label>
      <span class="filter-summary">
        共 {{ items.length }} 项 · 显示 {{ filteredItems.length }} 项<template v-if="hiddenCount > 0">（已隐藏 {{ hiddenCount }} 项）</template>
      </span>
    </div>

    <div v-if="viewMode === 'week'" class="week-scroll-x" data-testid="schedule-week-view">
      <div class="week-inner">
        <div ref="scrollEl" class="week-scroll" data-testid="schedule-week-grid">
          <div class="week-head">
            <div class="week-corner" :title="zoneLabel">GMT</div>
            <div
              v-for="day in days"
              :key="`head-${day}`"
              class="week-day-head"
              :class="{ 'is-today': isToday(day) }"
            >
              <span class="week-day-name">周{{ WEEKDAY_SHORT[weekdayOfKey(day) - 1] }}</span>
              <span class="week-day-num">{{ Number(day.slice(5, 7)) }}/{{ Number(day.slice(8, 10)) }}</span>
            </div>
          </div>

          <div class="week-body" :style="{ height: `${24 * HOUR_HEIGHT}px` }">
            <div class="time-gutter" aria-hidden="true">
              <span
                v-for="hour in 24"
                :key="`hour-${hour}`"
                class="hour-label"
                :style="{ top: `${(hour - 1) * HOUR_HEIGHT}px` }"
              >
                {{ pad2(hour - 1) }}:00
              </span>
            </div>

            <div
              v-for="day in days"
              :key="`col-${day}`"
              class="day-col"
              :class="{ 'is-today': isToday(day) }"
              :data-testid="`schedule-day-${day}`"
            >
              <div
                v-for="hour in 24"
                :key="`line-${day}-${hour}`"
                class="hour-line"
                :style="{ top: `${(hour - 1) * HOUR_HEIGHT}px` }"
              />
              <div
                v-for="hour in 24"
                :key="`half-${day}-${hour}`"
                class="half-line"
                :style="{ top: `${(hour - 1) * HOUR_HEIGHT + HOUR_HEIGHT / 2}px` }"
              />

              <button
                v-for="(slot, slotIndex) in slotTimes"
                :key="`slot-${day}-${slot}`"
                type="button"
                class="time-slot"
                tabindex="-1"
                :style="{ top: `${slotIndex * (HOUR_HEIGHT / 2)}px`, height: `${HOUR_HEIGHT / 2}px` }"
                :aria-label="`新建日程：${dayLabel(day)} ${slot}`"
                :data-testid="`slot-${day}-${slot.replace(':', '')}`"
                @click="openSlot(day, slot)"
              />

              <div
                v-if="isToday(day) && nowMinute !== null"
                class="now-line"
                :style="{ top: `${(nowMinute / 60) * HOUR_HEIGHT}px` }"
                aria-hidden="true"
              >
                <span class="now-dot" />
              </div>

              <button
                v-for="segment in segmentsForDay(day)"
                :key="`seg-${segment.item.item_id}-${segment.dayKey}`"
                type="button"
                class="event-card"
                :class="{
                  'is-course': segment.item.kind === 'course',
                  'has-conflict': segmentHasConflict(segment),
                  'is-overlap': segment.columnCount > 1,
                  'is-short': segment.endMinute - segment.startMinute < 24,
                }"
                :style="{
                  ...segmentStyle(segment),
                  background: segmentMeta(segment).bg,
                  borderColor: segmentMeta(segment).border,
                  color: segmentMeta(segment).text,
                  borderLeftColor: segmentMeta(segment).accent,
                }"
                :title="`${segment.item.title} · ${formatTimeRange(segment.item.time_range, timezone)}${segment.item.location ? ' · ' + segment.item.location : ''}${segmentHasConflict(segment) ? ' · 冲突' : ''}`"
                :aria-label="segmentAria(segment)"
                :data-conflict="segmentHasConflict(segment) ? 'true' : 'false'"
                :data-kind="segment.item.kind"
                :data-testid="`event-${segment.item.item_id}`"
                @click.stop="emit('item-click', segment.item)"
              >
                <span class="event-title">{{ segment.item.title }}</span>
                <span v-if="segment.endMinute - segment.startMinute >= 24" class="event-time">
                  {{ hourLabel(segment.startMinute) }}–{{ hourLabel(segment.endMinute) }}
                  <template v-if="segment.item.location"> · {{ segment.item.location }}</template>
                </span>
                <span
                  v-if="segmentHasConflict(segment) && segment.columnCount === 1 && segment.endMinute - segment.startMinute >= 24"
                  class="event-conflict"
                >
                  冲突
                </span>
                <span
                  v-else-if="segmentHasConflict(segment)"
                  class="event-conflict-dot"
                  aria-hidden="true"
                />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="month-wrap" data-testid="schedule-month-view">
      <div class="month-weekdays" aria-hidden="true">
        <span v-for="label in WEEKDAY_SHORT" :key="`wd-${label}`">周{{ label }}</span>
      </div>
      <div class="month-grid" role="grid" aria-label="月视图，点击日期查看该周">
        <div
          v-for="day in days"
          :key="`month-${day}`"
          class="month-cell"
          :class="{ 'is-today': isToday(day), 'is-outside': isOutsideMonth(day) }"
          role="gridcell"
          tabindex="0"
          :aria-label="`${dayLabel(day)}${isToday(day) ? '，今天' : ''}，点击查看该周日历`"
          :data-testid="`month-day-${day}`"
          @click="emit('day-select', day)"
          @keydown.enter.prevent="emit('day-select', day)"
          @keydown.space.prevent="emit('day-select', day)"
        >
          <div class="month-cell-head">
            <span class="month-daynum">{{ Number(day.slice(8, 10)) }}</span>
            <span v-if="isToday(day)" class="month-today-label">今天</span>
          </div>
          <div class="month-chips">
            <button
              v-for="segment in monthChips(day).slice(0, 3)"
              :key="`chip-${segment.item.item_id}-${segment.dayKey}`"
              type="button"
              class="month-chip"
              :class="{ 'has-conflict': segmentHasConflict(segment) }"
              :style="{
                background: segmentMeta(segment).bg,
                color: segmentMeta(segment).text,
                borderColor: segmentHasConflict(segment) ? '#D99A4E' : 'transparent',
              }"
              :title="segmentAria(segment)"
              :aria-label="segmentAria(segment)"
              :data-conflict="segmentHasConflict(segment) ? 'true' : 'false'"
              :data-testid="`month-event-${segment.item.item_id}-${day}`"
              @click.stop="emit('item-click', segment.item)"
            >
              <span class="month-chip-time">{{ hourLabel(segment.startMinute) }}</span>
              <span class="month-chip-title">{{ segment.item.title }}</span>
              <span v-if="segmentHasConflict(segment)" class="month-chip-flag" aria-hidden="true">!</span>
            </button>
            <button
              v-if="monthChips(day).length > 3"
              type="button"
              class="month-more"
              @click.stop="emit('day-select', day)"
            >
              +{{ monthChips(day).length - 3 }} 更多
            </button>
          </div>
        </div>
      </div>
      <p class="month-hint">点击任意日期查看本周的逐小时时间轴；点击色块查看日程详情。</p>
    </div>
  </section>
</template>

<style scoped>
.calendar-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  overflow: hidden;
}
.cal-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px 10px;
}
.cal-nav {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.cal-nav-btn {
  display: inline-flex;
  width: 28px;
  height: 28px;
  align-items: center;
  justify-content: center;
  border: 1px solid #dfe2ee;
  border-radius: 8px;
  background: #ffffff;
  color: #5b6078;
  transition: border-color 150ms ease, background-color 150ms ease;
}
.cal-nav-btn:hover { border-color: #c8ccf0; background: #f8f8ff; color: #242438; }
.cal-today-btn {
  height: 28px;
  padding: 0 10px;
  border: 1px solid #dfe2ee;
  border-radius: 8px;
  background: #ffffff;
  color: #565acc;
  font-size: 11px;
  font-weight: 500;
}
.cal-today-btn:hover { border-color: #c8ccf0; background: #f4f5ff; }
.cal-nav-btn:focus-visible,
.cal-today-btn:focus-visible,
.cal-view-switch button:focus-visible,
.time-slot:focus-visible,
.event-card:focus-visible,
.month-chip:focus-visible,
.month-cell:focus-visible,
.month-more:focus-visible {
  outline: 2px solid rgba(99, 102, 241, 0.55);
  outline-offset: 1px;
}
.cal-range-label {
  margin: 0 0 0 4px;
  color: #2a2c45;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
}
.cal-view-switch {
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid #e5e7f0;
  border-radius: 9px;
  background: #f4f5fa;
}
.cal-view-switch button {
  height: 25px;
  padding: 0 11px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #74788f;
  font-size: 11px;
  font-weight: 500;
}
.cal-view-switch button.is-active {
  background: #ffffff;
  color: #4f54c8;
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(38, 42, 88, 0.1);
}
.cal-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  padding: 0 14px 10px;
  border-bottom: 1px solid #eef0f6;
}
.filter-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #4e536c;
  font-size: 10.5px;
  line-height: 1.5;
  cursor: pointer;
  user-select: none;
}
.filter-item.is-off { color: #9a9eb3; }
.filter-item input { width: 13px; height: 13px; margin: 0; accent-color: #6366f1; }
.filter-dot { width: 8px; height: 8px; border-radius: 2px; flex: 0 0 auto; }
.filter-item.is-off .filter-dot { opacity: 0.35; }
.filter-summary { margin-left: auto; color: #8a8ea4; font-size: 10px; white-space: nowrap; }

.week-scroll-x { overflow-x: auto; overflow-y: hidden; scrollbar-width: thin; }
.week-inner { min-width: 680px; }
.week-head, .week-body {
  display: grid;
  grid-template-columns: 54px repeat(7, minmax(0, 1fr));
}
.week-head {
  position: sticky;
  top: 0;
  z-index: 4;
  height: var(--week-header-height);
  align-items: center;
  border-bottom: 1px solid #eef0f6;
  background: #ffffff;
}
.week-corner { color: #a0a4b8; font-size: 9.5px; text-align: center; }
.week-day-head {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 100%;
  border-left: 1px solid #eef0f6;
  color: #6a6f88;
  font-size: 11px;
}
.week-day-name { font-weight: 500; }
.week-day-num { color: #8a8ea4; font-size: 11px; }
.week-day-head.is-today { background: #f6f7ff; color: #4f54c8; }
.week-day-head.is-today .week-day-name { font-weight: 600; }
.week-day-head.is-today .week-day-num {
  padding: 2px 7px;
  border-radius: 999px;
  background: #6366f1;
  color: #ffffff;
  font-weight: 600;
}
.week-scroll {
  --week-header-height: 44px;
  max-height: calc(clamp(420px, 58vh, 650px) + var(--week-header-height));
  scroll-padding-top: var(--week-header-height);
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-width: thin;
  scrollbar-color: #dfe2ee transparent;
}
.week-body { position: relative; }
.time-gutter { position: relative; height: 100%; }
.hour-label {
  position: absolute;
  right: 7px;
  color: #9a9eb3;
  font-size: 9.5px;
  line-height: 1;
  white-space: nowrap;
  transform: translateY(2px);
}
.day-col { position: relative; height: 100%; border-left: 1px solid #eef0f6; }
.day-col.is-today { background: #fbfbff; }
.hour-line { position: absolute; left: 0; right: 0; height: 0; border-top: 1px solid #eef0f6; pointer-events: none; }
.half-line { position: absolute; left: 0; right: 0; height: 0; border-top: 1px dashed #f3f4fa; pointer-events: none; }
.time-slot { position: absolute; left: 0; right: 0; z-index: 0; border: 0; background: transparent; padding: 0; }
.time-slot:hover { background: rgba(99, 102, 241, 0.06); }
.time-slot:focus-visible { background: rgba(99, 102, 241, 0.08); }
.now-line { position: absolute; left: 0; right: 0; z-index: 1; height: 0; border-top: 1.5px solid #ef4444; pointer-events: none; }
.now-dot { position: absolute; left: -3px; top: -4px; width: 7px; height: 7px; border-radius: 50%; background: #ef4444; }
.event-card {
  position: absolute;
  z-index: 2;
  display: block;
  overflow: hidden;
  box-sizing: border-box;
  padding: 3px 6px;
  border: 1px solid;
  border-left-width: 3px;
  border-radius: 7px;
  text-align: left;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.35;
  cursor: pointer;
  transition: box-shadow 150ms ease, filter 150ms ease;
}
.event-card:hover { z-index: 3; box-shadow: 0 3px 10px rgba(40, 44, 90, 0.14); filter: saturate(1.08); }
.event-card.has-conflict { box-shadow: inset 0 0 0 1px rgba(217, 119, 6, 0.35); }
.event-title { display: block; overflow: hidden; font-size: 10.5px; font-weight: 600; line-height: 1.35; text-overflow: ellipsis; white-space: nowrap; }
.event-time { display: block; overflow: hidden; color: inherit; font-size: 9.5px; line-height: 1.35; opacity: 0.78; text-overflow: ellipsis; white-space: nowrap; }
.event-conflict {
  position: absolute;
  top: 3px;
  right: 3px;
  padding: 0 4px;
  border-radius: 4px;
  background: #b45309;
  color: #ffffff;
  font-size: 8.5px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: 0.02em;
}
.event-conflict-dot { position: absolute; top: 4px; right: 4px; width: 5px; height: 5px; border-radius: 50%; background: #b45309; }
.event-card.is-short { padding-top: 1px; padding-bottom: 1px; }
.event-card.is-short .event-title { line-height: 1.25; }
.event-card.is-overlap { padding: 3px 4px 3px 5px; border-left-width: 2px; border-radius: 6px; }
.event-card.is-overlap .event-title { display: -webkit-box; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 3; font-size: 10px; line-height: 1.25; white-space: normal; overflow-wrap: anywhere; }
.event-card.is-overlap .event-time { display: none; }
.event-card.is-overlap.has-conflict .event-title { padding-right: 8px; }
.event-card.is-overlap .event-conflict-dot { top: 3px; right: 3px; }

.month-wrap { padding: 0 10px 10px; }
.month-weekdays { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); border-bottom: 1px solid #eef0f6; }
.month-weekdays span { padding: 7px 4px; color: #7a7f96; font-size: 10.5px; font-weight: 500; text-align: center; }
.month-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); }
.month-cell {
  position: relative;
  display: flex;
  min-width: 0;
  min-height: clamp(74px, 11vh, 112px);
  flex-direction: column;
  gap: 3px;
  padding: 5px 5px 6px;
  border-right: 1px solid #eef0f6;
  border-bottom: 1px solid #eef0f6;
  background: #ffffff;
  cursor: pointer;
  overflow: hidden;
}
.month-cell:nth-child(7n) { border-right: 0; }
.month-cell:hover { background: #fafaff; }
.month-cell.is-outside { background: #fbfbfd; }
.month-cell.is-outside .month-daynum { color: #b3b7c9; }
.month-cell.is-today { background: #f6f7ff; box-shadow: inset 0 0 0 1.5px #6366f1; }
.month-cell-head { display: flex; align-items: center; justify-content: space-between; gap: 2px; min-height: 20px; }
.month-daynum { color: #5c6079; font-size: 11.5px; font-weight: 500; line-height: 1; }
.month-cell.is-today .month-daynum { display: inline-flex; min-width: 20px; height: 20px; align-items: center; justify-content: center; border-radius: 999px; background: #6366f1; color: #ffffff; font-weight: 600; }
.month-today-label { color: #565acc; font-size: 9px; font-weight: 600; white-space: nowrap; }
.month-chips { display: flex; min-width: 0; flex-direction: column; gap: 2px; }
.month-chip {
  display: flex;
  width: 100%;
  min-width: 0;
  align-items: center;
  gap: 4px;
  border: 1px solid transparent;
  border-radius: 4px;
  padding: 1px 4px;
  font-family: inherit;
  font-size: 9.5px;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
}
.month-chip.has-conflict { border-style: solid; }
.month-chip-time { flex: 0 0 auto; font-size: 9px; opacity: 0.72; }
.month-chip-title { min-width: 0; overflow: hidden; flex: 1; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.month-chip-flag { flex: 0 0 auto; width: 10px; height: 10px; border-radius: 50%; background: #b45309; color: #ffffff; font-size: 8px; font-weight: 700; line-height: 10px; text-align: center; }
.month-more { align-self: flex-start; border: 0; padding: 0 2px; background: transparent; color: #6366f1; font-family: inherit; font-size: 9.5px; }
.month-hint { margin: 6px 2px 0; color: #9296ac; font-size: 10px; line-height: 1.6; }

@media (max-width: 639px) {
  .cal-toolbar { padding: 10px 10px 8px; }
  .cal-range-label { font-size: 12.5px; }
  .cal-filters { padding: 0 10px 8px; gap: 5px 9px; }
  .filter-summary { margin-left: 0; flex-basis: 100%; }
  .month-wrap { padding: 0 4px 8px; }
  .month-cell { min-height: 70px; padding: 4px 3px; }
  .month-chip-time { display: none; }
  .month-today-label { display: none; }
  .week-scroll { max-height: calc(clamp(380px, 56vh, 520px) + var(--week-header-height)); }
}
</style>

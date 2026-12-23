<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import {
  ArrowRight,
  CalendarX2,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  LoaderCircle,
  RefreshCw,
} from 'lucide-vue-next'
import {
  SCHEDULE_KIND_META,
  SCHEDULE_KIND_ORDER,
  WEEKDAY_SHORT,
  formatInstantTime,
  monthGridDays,
  shiftMonthFocusKey,
  toDateKeyInZone,
  weekdayOfKey,
} from '@/lib/schedule'
import type { DashboardSchedule, DashboardScheduleItem } from '@/types/dashboard'
import type { ScheduleKind } from '@/types/schedule'

const props = defineProps<{
  month: string
  timezone: string
  todayKey: string
  schedule: DashboardSchedule | null
  loading: boolean
  error: string
}>()

const emit = defineEmits<{
  (event: 'change-month', month: string): void
  (event: 'retry'): void
}>()

interface RangedItem {
  item: DashboardScheduleItem
  startKey: string
  endKey: string
  startMs: number
  startTime: string
  endTime: string
}

const selectedDate = ref(props.todayKey)

watch(
  () => props.month,
  (month) => {
    selectedDate.value = props.todayKey.startsWith(`${month}-`) ? props.todayKey : `${month}-01`
  },
)

watch(
  () => props.todayKey,
  (nextKey, previousKey) => {
    if (previousKey && selectedDate.value === previousKey) selectedDate.value = nextKey
  },
)

function parseInstant(value: string): Date | null {
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? date : null
}

const rangedItems = computed<RangedItem[]>(() => {
  const items: RangedItem[] = []
  for (const item of props.schedule?.items ?? []) {
    const start = parseInstant(item.start)
    const end = parseInstant(item.end)
    if (!start || !end || end.getTime() <= start.getTime()) continue
    items.push({
      item,
      startKey: toDateKeyInZone(item.start, props.timezone),
      // 左闭右开：恰好在次日 00:00 结束的日程不应标记到次日。
      endKey: toDateKeyInZone(new Date(end.getTime() - 1), props.timezone),
      startMs: start.getTime(),
      startTime: formatInstantTime(item.start, props.timezone),
      endTime: formatInstantTime(item.end, props.timezone),
    })
  }
  return items
})

const days = computed(() => {
  return monthGridDays(`${props.month}-01`).map((key) => {
    const items = rangedItems.value
      .filter((entry) => key >= entry.startKey && key <= entry.endKey)
      .sort((first, second) => first.startMs - second.startMs || first.item.item_id.localeCompare(second.item.item_id))
    const kinds = SCHEDULE_KIND_ORDER.filter((kind) => items.some((entry) => entry.item.kind === kind))
    return {
      key,
      day: Number(key.slice(8, 10)),
      month: Number(key.slice(5, 7)),
      weekdayIndex: weekdayOfKey(key) - 1,
      isToday: key === props.todayKey,
      isCurrentMonth: key.startsWith(`${props.month}-`),
      items,
      kinds,
    }
  })
})

const selectedItems = computed(
  () => days.value.find((day) => day.key === selectedDate.value)?.items ?? [],
)

const selectedLabel = computed(() => {
  const parts = selectedDate.value.split('-').map(Number)
  const weekday = WEEKDAY_SHORT[(weekdayOfKey(selectedDate.value) - 1 + 7) % 7]
  return `${parts[1]}月${parts[2]}日 · 周${weekday}`
})

const monthLabel = computed(() => `${Number(props.month.slice(0, 4))}年${Number(props.month.slice(5, 7))}月`)

function kindMeta(kind: ScheduleKind) {
  return SCHEDULE_KIND_META[kind]
}

function shortDate(dateKey: string): string {
  const [, month, day] = dateKey.split('-').map(Number)
  return `${month}月${day}日`
}

function eventTiming(entry: RangedItem): string {
  if (entry.startKey === entry.endKey) return `${entry.startTime}–${entry.endTime}`
  return `${shortDate(entry.startKey)} ${entry.startTime} → ${shortDate(entry.endKey)} ${entry.endTime}（跨天）`
}

function dayAriaLabel(day: (typeof days.value)[number]): string {
  const todayText = day.isToday ? '，今天' : ''
  const eventText = day.items.length > 0 ? `${day.items.length} 项日程` : '暂无日程'
  return `${day.month}月${day.day}日，周${WEEKDAY_SHORT[day.weekdayIndex]}${todayText}，${eventText}`
}

function selectDay(key: string) {
  selectedDate.value = key
}

function shiftMonth(delta: number) {
  emit('change-month', shiftMonthFocusKey(`${props.month}-01`, delta).slice(0, 7))
}

function goToday() {
  selectedDate.value = props.todayKey
  const todayMonth = props.todayKey.slice(0, 7)
  if (todayMonth !== props.month) emit('change-month', todayMonth)
}
</script>

<template>
  <section class="surface-card calendar-card" aria-labelledby="dashboard-calendar-title">
    <div class="calendar-header">
      <h2 id="dashboard-calendar-title" class="section-title">日程日历</h2>
      <div class="calendar-header__actions">
        <LoaderCircle v-if="loading" :size="13" class="animate-spin text-[#7A7EA0]" aria-hidden="true" />
        <RouterLink to="/schedule" class="section-link">
          智能日程
          <ArrowRight :size="12" :stroke-width="1.8" aria-hidden="true" />
        </RouterLink>
      </div>
    </div>

    <div class="calendar-toolbar">
      <button type="button" class="calendar-nav" aria-label="上个月" @click="shiftMonth(-1)">
        <ChevronLeft :size="15" :stroke-width="1.9" aria-hidden="true" />
      </button>
      <span class="calendar-month" aria-live="polite">{{ monthLabel }}</span>
      <button type="button" class="calendar-nav" aria-label="下个月" @click="shiftMonth(1)">
        <ChevronRight :size="15" :stroke-width="1.9" aria-hidden="true" />
      </button>
      <button type="button" class="calendar-today" :class="{ 'is-current': month === todayKey.slice(0, 7) }" @click="goToday">
        今天
      </button>
    </div>

    <div class="calendar-week" role="row" aria-hidden="true">
      <span v-for="label in WEEKDAY_SHORT" :key="label">{{ label }}</span>
    </div>

    <div class="calendar-grid" role="group" :aria-label="`${monthLabel}日程日历`">
      <button
        v-for="day in days"
        :key="day.key"
        type="button"
        class="calendar-day"
        :class="{
          'is-outside': !day.isCurrentMonth,
          'is-today': day.isToday,
          'is-selected': selectedDate === day.key,
        }"
        :aria-label="dayAriaLabel(day)"
        :aria-pressed="selectedDate === day.key"
        :aria-current="day.isToday ? 'date' : undefined"
        @click="selectDay(day.key)"
      >
        <span class="calendar-day__number">{{ day.day }}</span>
        <span v-if="day.kinds.length > 0" class="calendar-day__dots" aria-hidden="true">
          <span
            v-for="kind in day.kinds"
            :key="kind"
            class="calendar-day__dot"
            :style="{ backgroundColor: kindMeta(kind).accent }"
          />
        </span>
      </button>
    </div>

    <div class="calendar-caption">
      <span>{{ selectedLabel }}</span>
      <span v-if="selectedItems.length" class="calendar-caption__count">{{ selectedItems.length }} 项安排</span>
    </div>

    <p v-if="schedule?.truncated && schedule.available" class="calendar-limit" role="status">
      <CircleAlert :size="13" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ schedule.message || '本月日程超过读取上限，标记与列表可能不完整。' }}</span>
    </p>

    <div v-if="loading && !schedule" class="calendar-loading" role="status">
      <LoaderCircle :size="16" class="animate-spin" aria-hidden="true" />
      <span>正在读取本月日程…</span>
    </div>

    <div v-else-if="error || (schedule && !schedule.available)" class="calendar-error" role="alert">
      <CircleAlert :size="16" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ error || schedule?.message || '日程暂不可用，请稍后重试。' }}</span>
      <button type="button" class="calendar-retry" @click="emit('retry')">
        <RefreshCw :size="12" :stroke-width="1.9" aria-hidden="true" />重试
      </button>
    </div>

    <template v-else>
      <ul v-if="selectedItems.length" class="calendar-events" aria-label="选中日期的日程">
        <li v-for="entry in selectedItems" :key="entry.item.item_id" class="schedule-event">
          <RouterLink
            :to="{ path: '/schedule', query: { item_id: entry.item.item_id, date: selectedDate } }"
            class="schedule-event__link"
          >
            <span class="schedule-event__bar" :style="{ backgroundColor: kindMeta(entry.item.kind).accent }" aria-hidden="true" />
            <span class="schedule-event__copy">
              <span class="schedule-event__title">{{ entry.item.title }}</span>
              <span class="schedule-event__meta">
                <span class="schedule-event__type" :style="{ color: kindMeta(entry.item.kind).text }">
                  {{ kindMeta(entry.item.kind).label }}
                </span>
                <span aria-hidden="true">·</span>
                <span>{{ eventTiming(entry) }}</span>
                <template v-if="entry.item.location">
                  <span aria-hidden="true">·</span>
                  <span>{{ entry.item.location }}</span>
                </template>
              </span>
            </span>
          </RouterLink>
        </li>
      </ul>

      <div v-else-if="schedule" class="calendar-empty" role="status">
        <CalendarX2 :size="17" :stroke-width="1.7" aria-hidden="true" />
        <span>这一天暂无安排</span>
      </div>
    </template>
  </section>
</template>

<style scoped>
.calendar-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 15px 18px 14px;
}

.calendar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.calendar-header__actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.calendar-toolbar {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 7px;
}

.calendar-nav,
.calendar-today {
  display: inline-flex;
  height: 25px;
  align-items: center;
  justify-content: center;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #686c83;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease, border-color 150ms ease;
}

.calendar-nav {
  width: 25px;
}

.calendar-nav:hover,
.calendar-today:hover {
  background: #f3f4fb;
  color: #4f54c8;
}

.calendar-nav:focus-visible,
.calendar-today:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.calendar-month {
  min-width: 78px;
  color: #2b2d45;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.3;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.calendar-today {
  height: 23px;
  margin-left: auto;
  padding: 0 8px;
  border-color: #e3e5f3;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1;
}

.calendar-today.is-current {
  color: #969ab0;
}

.calendar-week {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  margin-top: 3px;
  color: #8a8fa5;
  font-size: 10px;
  font-weight: 500;
  line-height: 1.3;
  text-align: center;
}

.calendar-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 2px;
  margin-top: 3px;
}

.calendar-day {
  position: relative;
  display: flex;
  min-width: 0;
  height: 32px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: #5b5f77;
  font-family: inherit;
  outline: none;
  transition: background-color 150ms ease, border-color 150ms ease, box-shadow 150ms ease;
}

.calendar-day:hover {
  background: #f5f6fb;
}

.calendar-day.is-outside {
  color: #b0b4c4;
}

.calendar-day.is-today:not(.is-selected) {
  border-color: #c7ccff;
  background: #eef0ff;
  color: #4f54c8;
}

.calendar-day.is-selected {
  border-color: #575bd8;
  background: #575bd8;
  color: #ffffff;
  box-shadow: 0 3px 8px rgba(87, 91, 216, 0.24);
}

.calendar-day:focus-visible {
  box-shadow: 0 0 0 2px #ffffff, 0 0 0 4px rgba(99, 102, 241, 0.45);
}

.calendar-day__number {
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
}

.calendar-day__dots {
  display: flex;
  height: 4px;
  align-items: center;
  justify-content: center;
  gap: 2px;
}

.calendar-day__dot {
  width: 3px;
  height: 3px;
  flex-shrink: 0;
  border-radius: 50%;
}

.calendar-caption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 6px;
  color: #686c83;
  font-size: 10.5px;
  line-height: 1.3;
}

.calendar-caption__count {
  color: #565acc;
  font-weight: 500;
}

.calendar-limit {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 6px 0 0;
  color: #8a5a15;
  font-size: 10.5px;
  line-height: 1.45;
}

.calendar-limit svg {
  margin-top: 1px;
  flex-shrink: 0;
}

.calendar-events {
  display: flex;
  min-height: 76px;
  max-height: 138px;
  flex-direction: column;
  gap: 8px;
  margin: 7px 0 0;
  padding: 0 2px 0 0;
  overflow-y: auto;
  list-style: none;
  scrollbar-width: thin;
}

.schedule-event {
  min-width: 0;
}

.schedule-event__link {
  display: flex;
  min-width: 0;
  gap: 8px;
  padding: 4px 6px 4px 4px;
  border-radius: 8px;
  text-decoration: none;
  outline: none;
  transition: background-color 150ms ease;
}

.schedule-event__link:hover {
  background: #fafaff;
}

.schedule-event__link:focus-visible {
  background: #fafaff;
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.schedule-event__bar {
  width: 3px;
  flex-shrink: 0;
  border-radius: 999px;
}

.schedule-event__copy {
  min-width: 0;
  flex: 1;
}

.schedule-event__title {
  display: block;
  margin: 0;
  overflow-wrap: anywhere;
  color: #2b2d45;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.005em;
}

.schedule-event__meta {
  display: flex;
  flex-wrap: wrap;
  column-gap: 4px;
  row-gap: 1px;
  margin: 1px 0 0;
  color: #686c83;
  font-size: 11px;
  line-height: 1.4;
}

.schedule-event__type {
  font-weight: 600;
}

.calendar-loading,
.calendar-empty,
.calendar-error {
  display: flex;
  min-height: 76px;
  align-items: center;
  justify-content: center;
  gap: 7px;
  margin-top: 7px;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.5;
}

.calendar-error {
  align-items: flex-start;
  justify-content: flex-start;
  padding: 9px 10px;
  border: 1px solid #f2d4d8;
  border-radius: 9px;
  background: #fff7f8;
  color: #8f4452;
}

.calendar-error svg {
  margin-top: 1px;
  flex-shrink: 0;
}

.calendar-error span {
  min-width: 0;
  flex: 1;
  overflow-wrap: anywhere;
}

.calendar-retry {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 3px;
  padding: 2px 5px;
  border: 1px solid #e9bfc6;
  border-radius: 6px;
  background: #ffffff;
  color: #8f4452;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.3;
  outline: none;
}

.calendar-retry:hover {
  background: #fff0f2;
}

.calendar-retry:focus-visible {
  box-shadow: 0 0 0 2px rgba(215, 102, 118, 0.3);
}

@media (max-width: 639px) {
  .calendar-card {
    padding-right: 16px;
    padding-left: 16px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .calendar-nav,
  .calendar-today,
  .calendar-day,
  .schedule-event__link {
    transition: none;
  }
}
</style>

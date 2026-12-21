<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowRight, CalendarX2 } from 'lucide-vue-next'
import {
  addDays,
  formatEventTiming,
  formatMonthDayWithWeekday,
  getWeekdayLong,
  getWeekdayShort,
  startOfWeek,
  toDateKey,
} from '@/lib/date'
import type { ScheduleEvent } from '@/types/dashboard'

const props = defineProps<{
  now: Date
  events: ScheduleEvent[]
}>()

const selectedDate = ref<string | null>(null)
const todayKey = computed(() => toDateKey(props.now))
const weekStart = computed(() => startOfWeek(props.now))
const weekStartKey = computed(() => toDateKey(weekStart.value))

const weekDays = computed(() => {
  const eventCounts = new Map<string, number>()
  for (const event of props.events) {
    eventCounts.set(event.dateKey, (eventCounts.get(event.dateKey) ?? 0) + 1)
  }

  return Array.from({ length: 7 }, (_, index) => {
    const date = addDays(weekStart.value, index)
    const dateKey = toDateKey(date)
    return {
      dateKey,
      day: date.getDate(),
      month: date.getMonth() + 1,
      weekdayShort: getWeekdayShort(date),
      weekdayLabel: getWeekdayLong(date),
      isToday: dateKey === todayKey.value,
      eventCount: eventCounts.get(dateKey) ?? 0,
    }
  })
})

const sortedEvents = computed(() =>
  [...props.events].sort((first, second) => {
    if (first.dateKey !== second.dateKey) return first.dateKey.localeCompare(second.dateKey)
    return first.startTime.localeCompare(second.startTime)
  }),
)

const visibleEvents = computed(() => {
  if (!selectedDate.value) return sortedEvents.value
  return sortedEvents.value.filter((event) => event.dateKey === selectedDate.value)
})

watch(weekStartKey, () => {
  selectedDate.value = null
})

function toggleDate(dateKey: string) {
  selectedDate.value = selectedDate.value === dateKey ? null : dateKey
}

function dayAriaLabel(day: (typeof weekDays.value)[number]): string {
  const todayText = day.isToday ? '，今天' : ''
  const eventText = day.eventCount > 0 ? `${day.eventCount} 项日程` : '暂无日程'
  return `${day.month}月${day.day}日，${day.weekdayLabel}${todayText}，${eventText}`
}
</script>

<template>
  <section class="surface-card calendar-card" aria-labelledby="recent-schedule-title">
    <div class="calendar-header">
      <h2 id="recent-schedule-title" class="section-title">近期日程</h2>
      <RouterLink to="/schedule" class="section-link">
        日历
        <ArrowRight :size="12" :stroke-width="1.8" aria-hidden="true" />
      </RouterLink>
    </div>

    <div class="calendar-week" role="group" aria-label="当前周的日期">
      <button
        v-for="day in weekDays"
        :key="day.dateKey"
        type="button"
        class="calendar-day"
        :class="{ 'is-today': day.isToday, 'is-selected': selectedDate === day.dateKey }"
        :aria-label="dayAriaLabel(day)"
        :aria-pressed="selectedDate === day.dateKey"
        @click="toggleDate(day.dateKey)"
      >
        <span class="calendar-day__weekday" aria-hidden="true">{{ day.weekdayShort }}</span>
        <span class="calendar-day__number" aria-hidden="true">{{ day.day }}</span>
        <span v-if="day.eventCount > 0" class="calendar-day__dot" aria-hidden="true" />
      </button>
    </div>

    <div v-if="selectedDate" class="calendar-caption" aria-live="polite">
      <span>{{ formatMonthDayWithWeekday(selectedDate) }}</span>
      <button type="button" class="calendar-caption__reset" @click="selectedDate = null">显示全部</button>
    </div>

    <ul v-if="visibleEvents.length > 0" class="calendar-events" aria-label="日程列表">
      <li
        v-for="event in visibleEvents"
        :key="event.id"
        class="schedule-event"
        :class="`schedule-event--${event.type}`"
      >
        <div class="min-w-0">
          <p class="schedule-event__title">{{ event.title }}</p>
          <p class="schedule-event__meta">
            <span class="schedule-event__type">{{ event.typeLabel }}</span>
            <span aria-hidden="true">·</span>
            <span>{{ formatEventTiming(event.dateKey, now, event.startTime, event.endTime) }}</span>
          </p>
        </div>
      </li>
    </ul>

    <div v-else class="calendar-empty" role="status">
      <CalendarX2 :size="17" :stroke-width="1.7" aria-hidden="true" />
      <span>这一天暂无安排</span>
    </div>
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

.calendar-week {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 4px;
  margin-top: 9px;
}

.calendar-day {
  position: relative;
  display: flex;
  height: 46px;
  min-width: 0;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 10px;
  background: transparent;
  color: #5b5f77;
  outline: none;
  transition: background-color 150ms ease, border-color 150ms ease, box-shadow 150ms ease;
}

.calendar-day:hover {
  background: #f5f6fb;
}

.calendar-day:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.36);
}

.calendar-day.is-selected:not(.is-today) {
  border-color: #d4d8ff;
  background: #eef0ff;
  color: #5b60df;
}

.calendar-day.is-today {
  background: #6366f1;
  color: #ffffff;
  box-shadow: 0 4px 10px rgba(99, 102, 241, 0.22);
}

.calendar-day.is-today.is-selected {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32), 0 4px 10px rgba(99, 102, 241, 0.22);
}

.calendar-day.is-today:hover {
  background: #5b5ee8;
}

.calendar-day__weekday {
  color: #9a9eb2;
  font-size: 9.5px;
  font-weight: 500;
  line-height: 1;
}

.calendar-day__number {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
}

.calendar-day__dot {
  position: absolute;
  bottom: 4px;
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: #696dea;
}

.calendar-day.is-today .calendar-day__weekday {
  color: rgba(255, 255, 255, 0.82);
}

.calendar-day.is-today .calendar-day__dot {
  background: #ffffff;
}

.calendar-caption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 9px;
  color: #85899f;
  font-size: 10.5px;
  line-height: 1.3;
}

.calendar-caption__reset {
  padding: 0;
  background: transparent;
  color: #6366f1;
  font-family: inherit;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.3;
  outline: none;
}

.calendar-caption__reset:hover {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.calendar-caption__reset:focus-visible {
  border-radius: 4px;
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.calendar-events {
  display: flex;
  min-height: 82px;
  flex-direction: column;
  gap: 9px;
  margin: 9px 0 0;
  padding: 0;
  list-style: none;
}

.schedule-event {
  --accent: #6366f1;
  position: relative;
  min-width: 0;
  padding-left: 11px;
}

.schedule-event--assessment {
  --accent: #15a489;
}

.schedule-event::before {
  position: absolute;
  top: 3px;
  bottom: 3px;
  left: 0;
  width: 2px;
  border-radius: 999px;
  background: var(--accent);
  content: "";
}

.schedule-event__title {
  margin: 0;
  color: #2b2d45;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.005em;
}

.schedule-event__meta {
  display: flex;
  flex-wrap: wrap;
  column-gap: 4px;
  margin: 2px 0 0;
  color: #9296aa;
  font-size: 11px;
  line-height: 1.45;
}

.schedule-event__type {
  color: var(--accent);
  font-weight: 600;
}

.calendar-empty {
  display: flex;
  min-height: 82px;
  align-items: center;
  justify-content: center;
  gap: 7px;
  margin-top: 9px;
  color: #989caf;
  font-size: 11.5px;
}

@media (max-width: 639px) {
  .calendar-card {
    padding-right: 16px;
    padding-left: 16px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .calendar-day {
    transition: none;
  }
}
</style>

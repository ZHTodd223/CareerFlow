<script setup lang="ts">
import { Plus, Trash2 } from 'lucide-vue-next'
import {
  createEmptyCourseEntry,
  parseWeeksText,
  timeInputValue,
  WEEKDAY_SHORT,
  WEEK_PATTERN_LABELS,
} from '@/lib/schedule'
import type { CourseDraftForm, CoursePeriodForm, WeekPattern } from '@/types/schedule'

const form = defineModel<CourseDraftForm>({ required: true })

const weekdayOptions = [1, 2, 3, 4, 5, 6, 7]
const patternOptions = Object.keys(WEEK_PATTERN_LABELS) as WeekPattern[]

function addPeriod(): void {
  const used = new Set(form.value.period_times.map((item) => Number(item.period)).filter((value) => Number.isFinite(value)))
  let next = 1
  while (used.has(next)) next += 1
  const item: CoursePeriodForm = { period: String(next), start_time: '', end_time: '' }
  form.value.period_times.push(item)
}

function removePeriod(index: number): void {
  form.value.period_times.splice(index, 1)
}

function addEntry(): void {
  form.value.entries.push(createEmptyCourseEntry())
}

function removeEntry(index: number): void {
  form.value.entries.splice(index, 1)
}

function setClock(target: { start_time: string; end_time: string }, field: 'start_time' | 'end_time', event: Event): void {
  target[field] = (event.target as HTMLInputElement).value
}

function setSpecificWeeks(entry: { specific_weeks_text: string }, event: Event): void {
  const raw = (event.target as HTMLInputElement).value
  entry.specific_weeks_text = parseWeeksText(raw).join(', ')
}

</script>

<template>
  <div class="draft-fields" data-testid="draft-editor">
    <div class="meta-grid">
      <div class="sched-field">
        <label class="sched-label" for="course-term-name">学期名称</label>
        <input
          id="course-term-name"
          v-model="form.term_name"
          class="sched-input"
          maxlength="120"
          placeholder="例如：2026-2027 学年第一学期"
          data-testid="draft-term-input"
        />
      </div>
      <div class="sched-field">
        <label class="sched-label" for="course-first-week">第一教学周周一</label>
        <input
          id="course-first-week"
          v-model="form.first_week_start"
          type="date"
          class="sched-input"
          data-testid="draft-first-week-input"
        />
      </div>
      <div class="sched-field">
        <label class="sched-label" for="course-timezone">时区</label>
        <input
          id="course-timezone"
          v-model="form.timezone"
          class="sched-input"
          maxlength="64"
          placeholder="Asia/Shanghai"
          data-testid="draft-timezone-input"
        />
      </div>
    </div>

    <section class="draft-section" aria-label="节次时间映射">
      <div class="section-head">
        <div>
          <h4 class="section-heading">节次时间映射<span class="section-count">{{ form.period_times.length }} 项</span></h4>
          <p class="sched-hint">只有课程行未填写起止时间时才会使用节次映射；未配置时请为每行填写上课起止时间。</p>
        </div>
        <button type="button" class="add-row-btn" data-testid="draft-add-period" @click="addPeriod">
          <Plus :size="12" /> 添加节次
        </button>
      </div>
      <div v-if="form.period_times.length" class="period-list">
        <div v-for="(period, index) in form.period_times" :key="`period-${index}`" class="period-row">
          <span class="period-seq">第</span>
          <input
            v-model="period.period"
            type="number"
            min="1"
            max="20"
            class="sched-input period-number"
            aria-label="节次序号"
            :data-testid="`draft-period-${index}-number`"
          />
          <span class="period-seq">节</span>
          <input
            type="time"
            class="sched-input period-time"
            :value="timeInputValue(period.start_time)"
            :aria-label="`第 ${period.period} 节开始时间`"
            :data-testid="`draft-period-${index}-start`"
            @input="setClock(period, 'start_time', $event)"
          />
          <span class="period-seq">–</span>
          <input
            type="time"
            class="sched-input period-time"
            :value="timeInputValue(period.end_time)"
            :aria-label="`第 ${period.period} 节结束时间`"
            :data-testid="`draft-period-${index}-end`"
            @input="setClock(period, 'end_time', $event)"
          />
          <button type="button" class="icon-btn" :aria-label="`删除第 ${index + 1} 项节次`" @click="removePeriod(index)">
            <Trash2 :size="13" />
          </button>
        </div>
      </div>
      <p v-else class="sched-hint empty-hint">尚未配置节次时间映射。</p>
    </section>

    <section class="draft-section" aria-label="课程行">
      <div class="section-head">
        <div>
          <h4 class="section-heading">课程行<span class="section-count">{{ form.entries.length }} 门</span></h4>
          <p class="sched-hint">可修改、删除或新增课程行；时间使用 HH:MM，星期 1=周一…7=周日。保存时会携带 expected_revision。</p>
        </div>
        <button type="button" class="add-row-btn" data-testid="draft-add-entry" @click="addEntry">
          <Plus :size="12" /> 添加课程行
        </button>
      </div>

      <p v-if="!form.entries.length" class="sched-hint empty-hint">还没有课程行。点击「添加课程行」开始录入。</p>

      <div v-for="(entry, index) in form.entries" :key="entry.entry_id" class="entry-card" :data-testid="`draft-entry-${index}`">
        <div class="entry-card-head">
          <span class="entry-index">第 {{ index + 1 }} 行</span>
          <button
            type="button"
            class="remove-entry-btn"
            :aria-label="`删除第 ${index + 1} 行`"
            :data-testid="`draft-remove-entry-${index}`"
            @click="removeEntry(index)"
          >
            <Trash2 :size="12" /> 删除此行
          </button>
        </div>
        <div class="entry-grid">
          <div class="sched-field entry-name">
            <label class="sched-label">课程名称</label>
            <input
              v-model="entry.course_name"
              class="sched-input"
              maxlength="120"
              placeholder="课程名称"
              :aria-label="`第 ${index + 1} 行课程名称`"
              :data-testid="`draft-entry-${index}-name`"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label">星期</label>
            <select
              v-model="entry.weekday"
              class="sched-input"
              :aria-label="`第 ${index + 1} 行星期`"
              :data-testid="`draft-entry-${index}-weekday`"
            >
              <option value="">未选择</option>
              <option v-for="day in weekdayOptions" :key="day" :value="String(day)">周{{ WEEKDAY_SHORT[day - 1] }}</option>
            </select>
          </div>
          <div class="sched-field entry-location">
            <label class="sched-label">上课地点</label>
            <input
              v-model="entry.location"
              class="sched-input"
              maxlength="200"
              placeholder="教学楼 A101 / 线上"
              :aria-label="`第 ${index + 1} 行上课地点`"
              :data-testid="`draft-entry-${index}-location`"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label">开始时间</label>
            <input
              type="time"
              class="sched-input"
              :value="timeInputValue(entry.start_time)"
              :aria-label="`第 ${index + 1} 行开始时间`"
              :data-testid="`draft-entry-${index}-start`"
              @input="setClock(entry, 'start_time', $event)"
            />
            <span v-if="entry.start_time && !timeInputValue(entry.start_time)" class="raw-clock">原值：{{ entry.start_time }}</span>
          </div>
          <div class="sched-field">
            <label class="sched-label">结束时间</label>
            <input
              type="time"
              class="sched-input"
              :value="timeInputValue(entry.end_time)"
              :aria-label="`第 ${index + 1} 行结束时间`"
              :data-testid="`draft-entry-${index}-end`"
              @input="setClock(entry, 'end_time', $event)"
            />
            <span v-if="entry.end_time && !timeInputValue(entry.end_time)" class="raw-clock">原值：{{ entry.end_time }}</span>
          </div>
          <div class="sched-field">
            <label class="sched-label">起始周</label>
            <input
              v-model="entry.start_week"
              type="number"
              min="1"
              max="60"
              class="sched-input"
              :aria-label="`第 ${index + 1} 行起始周`"
              :data-testid="`draft-entry-${index}-start-week`"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label">结束周</label>
            <input
              v-model="entry.end_week"
              type="number"
              min="1"
              max="60"
              class="sched-input"
              :aria-label="`第 ${index + 1} 行结束周`"
              :data-testid="`draft-entry-${index}-end-week`"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label">周次模式</label>
            <select
              v-model="entry.week_pattern"
              class="sched-input"
              :aria-label="`第 ${index + 1} 行周次模式`"
              :data-testid="`draft-entry-${index}-pattern`"
            >
              <option v-for="pattern in patternOptions" :key="pattern" :value="pattern">{{ WEEK_PATTERN_LABELS[pattern] }}</option>
            </select>
          </div>
          <div class="sched-field">
            <label class="sched-label">指定周次</label>
            <input
              :value="entry.specific_weeks_text"
              class="sched-input"
              placeholder="如 1, 3, 5, 9"
              :disabled="entry.week_pattern !== 'specific'"
              :aria-label="`第 ${index + 1} 行指定周次`"
              :data-testid="`draft-entry-${index}-weeks`"
              @change="setSpecificWeeks(entry, $event)"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label">开始节次（可选）</label>
            <input
              v-model="entry.start_period"
              type="number"
              min="1"
              max="20"
              class="sched-input"
              placeholder="未填时间时使用"
              :aria-label="`第 ${index + 1} 行开始节次`"
              :data-testid="`draft-entry-${index}-start-period`"
            />
          </div>
          <div class="sched-field">
            <label class="sched-label">结束节次（可选）</label>
            <input
              v-model="entry.end_period"
              type="number"
              min="1"
              max="20"
              class="sched-input"
              placeholder="未填时间时使用"
              :aria-label="`第 ${index + 1} 行结束节次`"
              :data-testid="`draft-entry-${index}-end-period`"
            />
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.draft-fields { display: grid; gap: 13px; min-width: 0; }
.meta-grid { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) minmax(0, 1fr); gap: 9px; }
.draft-section { display: grid; gap: 8px; padding: 11px 12px; border: 1px solid #e9ebf4; border-radius: 11px; background: #fcfcfe; }
.section-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 7px; }
.section-heading { display: flex; align-items: center; gap: 6px; margin: 0; color: #30324c; font-size: 12px; font-weight: 600; }
.section-count { padding: 1px 6px; border-radius: 999px; background: #eef0ff; color: #565acc; font-size: 9.5px; font-weight: 500; }
.add-row-btn { display: inline-flex; height: 26px; align-items: center; gap: 4px; border: 1px solid #d9dcf3; border-radius: 8px; background: #ffffff; padding: 0 8px; color: #4f54c8; font-family: inherit; font-size: 10.5px; font-weight: 500; white-space: nowrap; }
.add-row-btn:hover { border-color: #bfc4f3; background: #f6f7ff; }
.period-list { display: grid; gap: 5px; }
.period-row { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.period-seq { color: #7a7f96; font-size: 10.5px; }
.period-number { width: 56px; height: 30px; padding: 0 5px; text-align: center; }
.period-time { width: 108px; height: 30px; padding: 0 6px; }
.icon-btn { display: inline-flex; width: 28px; height: 28px; align-items: center; justify-content: center; border: 0; border-radius: 7px; background: transparent; color: #9a9eb3; }
.icon-btn:hover { background: #fff1f1; color: #b44545; }
.empty-hint { padding: 4px 0; }
.entry-card { display: grid; gap: 7px; padding: 9px 10px 10px; border: 1px solid #e8eaf3; border-radius: 10px; background: #ffffff; }
.entry-card-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.entry-index { color: #4f536e; font-size: 11px; font-weight: 600; }
.remove-entry-btn { display: inline-flex; align-items: center; gap: 3px; border: 0; border-radius: 6px; padding: 2px 5px; background: transparent; color: #8f93a8; font-family: inherit; font-size: 10px; }
.remove-entry-btn:hover { background: #fff1f1; color: #b44545; }
.entry-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 7px 8px; align-items: start; }
.entry-name { grid-column: span 2; }
.entry-location { grid-column: span 2; }
.raw-clock { color: #a0661c; font-size: 9.5px; line-height: 1.4; overflow-wrap: anywhere; }
@media (max-width: 640px) {
  .meta-grid { grid-template-columns: 1fr; }
  .entry-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .period-time { width: 98px; }
}
</style>

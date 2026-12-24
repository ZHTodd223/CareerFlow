<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  GraduationCap,
  ListTodo,
  Mail,
  Search,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import {
  conflictKindLabel,
  describeConflictDetail,
  formatInstant,
  formatInstantDate,
  formatInstantTime,
  formatUpdatedAt,
  MAIL_EVENT_LABELS,
  MAIL_EVENT_STATUS_LABELS,
  MAIL_FETCH_STATUS_LABELS,
  MAIL_STATUS_LABELS,
  PLANNING_STAGE_LABELS,
  SCHEDULE_KIND_META,
  WAITING_TYPE_LABELS,
} from '@/lib/schedule'
import type {
  ConflictResult,
  JobMailEvent,
  MailEventDispositionView,
  MailMessageView,
  MailSyncResult,
  PlanningTaskView,
  ScheduleItem,
  ScheduleWorkspaceView,
} from '@/types/schedule'

const props = defineProps<{
  workspace: ScheduleWorkspaceView
  isMock: boolean
  timezone: string
  busyAction: string | null
  lastSyncResult: MailSyncResult | null
}>()

const emit = defineEmits<{
  'manage-course': []
  'sync-mail': []
  'request-extract': [message: MailMessageView]
  'event-click': [event: JobMailEvent]
  'planning-create': [event: JobMailEvent]
  'conflict-click': [itemId: string]
  'planning-click': [task: PlanningTaskView]
  'item-click': [item: ScheduleItem]
  'open-free-slots': []
  'generate-prep-plan': []
}>()

const busy = computed(() => Boolean(props.busyAction))
const showAllEvents = ref(false)
const showAllConflicts = ref(false)
const showFinishedPlanning = ref(false)
const showAllMessages = ref(false)

const table = computed(() => props.workspace.course_table)
const itemById = computed(() => {
  const map = new Map<string, ScheduleItem>()
  for (const item of props.workspace.items) map.set(item.item_id, item)
  return map
})

function titleOf(itemId: string): string {
  return itemById.value.get(itemId)?.title ?? `日程 ${itemId.slice(0, 8)}`
}

const linkedTaskByEventId = computed(() => {
  const map = new Map<string, PlanningTaskView>()
  for (const task of props.workspace.planning) {
    if (task.link) map.set(task.link.event_id, task)
  }
  return map
})

const eventStateById = computed(() => {
  const map = new Map<string, MailEventDispositionView>()
  for (const state of props.workspace.event_states) map.set(state.event_id, state)
  return map
})

const eventCategoryCounts = computed(() => {
  const counts: Record<string, number> = {}
  for (const state of props.workspace.event_states) {
    counts[state.category] = (counts[state.category] ?? 0) + 1
  }
  return counts
})

const EVENT_CATEGORY_PRIORITY: Record<string, number> = {
  needs_review: 0,
  unavailable: 1,
  ready_to_plan: 2,
  waiting_confirmation: 3,
  expired: 4,
  completed: 5,
  informational: 6,
}

function eventPriority(event: JobMailEvent): number {
  const state = eventStateById.value.get(event.event_id)
  return state ? (EVENT_CATEGORY_PRIORITY[state.category] ?? 7) : 7
}

const sortedEvents = computed(() => {
  return [...props.workspace.mail.events].sort((left, right) => {
    const score = eventPriority(left) - eventPriority(right)
    if (score !== 0) return score
    const leftTime = left.event_time ? new Date(left.event_time).getTime() : Number.MAX_SAFE_INTEGER
    const rightTime = right.event_time ? new Date(right.event_time).getTime() : Number.MAX_SAFE_INTEGER
    return leftTime - rightTime || left.event_id.localeCompare(right.event_id)
  })
})
const attentionEventCount = computed(() => props.workspace.summary.pending_mail_count)
const visibleEvents = computed(() => (showAllEvents.value ? sortedEvents.value : sortedEvents.value.slice(0, 5)))

const messages = computed(() => props.workspace.mail.messages)
const visibleMessages = computed(() => (showAllMessages.value ? messages.value : messages.value.slice(0, 6)))
const mailStatus = computed(() => props.workspace.mail.status)
const mailStatusLabel = computed(() => MAIL_STATUS_LABELS[mailStatus.value.status] ?? mailStatus.value.status)
const mailStatusClass = computed(() => {
  const value = mailStatus.value.status
  if (value === 'failed') return 'is-failed'
  if (value === 'partial') return 'is-partial'
  if (value === 'ok') return 'is-ok'
  if (value === 'unconfigured') return 'is-unconfigured'
  return 'is-ready'
})

const conflictRows = computed(() => {
  return props.workspace.conflicts.map((conflict: ConflictResult) => ({
    conflict,
    firstTitle: titleOf(conflict.first_item_id),
    secondTitle: titleOf(conflict.second_item_id),
  }))
})
const visibleConflicts = computed(() => (showAllConflicts.value ? conflictRows.value : conflictRows.value.slice(0, 3)))

function isPendingTask(task: PlanningTaskView): boolean {
  return Boolean(task.error) || !task.run || (task.run.stage !== 'finished' && !task.run.outcome)
}
const pendingPlanning = computed(() => props.workspace.planning.filter(isPendingTask))
const finishedPlanning = computed(() => props.workspace.planning.filter((task) => !isPendingTask(task)))
const hasReminders = computed(
  () =>
    conflictRows.value.length > 0 ||
    attentionEventCount.value > 0 ||
    pendingPlanning.value.length > 0 ||
    props.workspace.upcoming.length > 0,
)

function planningStateLabel(task: PlanningTaskView): string {
  if (task.error) return '状态不可用'
  if (task.run?.stage === 'not_started' || !task.run) return PLANNING_STAGE_LABELS.not_started
  if (task.run.waiting_type) return WAITING_TYPE_LABELS[task.run.waiting_type] ?? task.run.waiting_type
  if (task.run.stage === 'interrupted') return PLANNING_STAGE_LABELS.interrupted
  if (task.run.outcome) return `已结束：${task.run.outcome === 'registered' ? '已登记' : task.run.outcome === 'manual_review' ? '需人工核对' : task.run.outcome === 'rejected' ? '已拒绝' : '无效'}`
  return PLANNING_STAGE_LABELS[task.run.stage] ?? task.run.stage
}

function eventTypeClass(eventType: string): string {
  if (eventType === 'interview') return 'type-interview'
  if (eventType === 'written_test') return 'type-exam'
  if (eventType === 'reschedule') return 'type-reschedule'
  return 'type-neutral'
}

function eventDispositionLabel(event: JobMailEvent): string {
  return eventStateById.value.get(event.event_id)?.label ?? MAIL_EVENT_STATUS_LABELS[event.status] ?? '待核对'
}

function eventStateClass(event: JobMailEvent): string {
  const category = eventStateById.value.get(event.event_id)?.category
  if (category === 'completed') return 'status-linked'
  if (category === 'needs_review' || category === 'unavailable') return 'status-review'
  if (category === 'expired' || category === 'informational') return 'status-muted'
  if (category === 'ready_to_plan') return 'status-extracted'
  return 'status-waiting'
}

function eventStateReason(event: JobMailEvent): string {
  return eventStateById.value.get(event.event_id)?.reason ?? ''
}

function eventCompanyLine(event: JobMailEvent): string {
  const parts = [event.company || '未识别公司', event.position].filter(Boolean)
  return parts.join(' · ')
}

function canPlanEvent(event: JobMailEvent): boolean {
  return eventStateById.value.get(event.event_id)?.can_plan === true
}

function syncResultClass(status: string): string {
  if (status === 'failed' || status === 'unavailable') return 'is-failed'
  if (status === 'partial') return 'is-partial'
  if (status === 'empty') return 'is-empty'
  return 'is-ok'
}

function syncResultLabel(status: string): string {
  return MAIL_FETCH_STATUS_LABELS[status] ?? status
}

function statusLabel(task: PlanningTaskView): string {
  return planningStateLabel(task)
}

function upcomingRows() {
  return props.workspace.upcoming
}
void statusLabel
void upcomingRows
void formatInstantDate
</script>

<template>
  <aside class="center-card surface-card" data-testid="transaction-center" aria-label="事务中心">
    <div class="center-head">
      <div>
        <h2 class="center-title">事务中心</h2>
        <p class="center-sub">课程、邮件与规划任务</p>
      </div>
      <span v-if="isMock" class="center-mode">演示数据</span>
    </div>

    <!-- (a) 我的课程表 -->
    <section class="tc-section" aria-labelledby="tc-course-title">
      <div class="tc-head">
        <h3 id="tc-course-title" class="tc-title"><GraduationCap :size="14" /> 我的课程表</h3>
        <span v-if="table" class="tc-count">{{ table.schedule_item_count }} 个日程</span>
      </div>
      <template v-if="table">
        <div class="course-card" data-testid="course-table-summary">
          <strong class="course-term">{{ table.term_name }}</strong>
          <p class="course-meta">修订 {{ table.revision }} · {{ table.entries.length }} 条课程行 · 第一教学周 {{ table.first_week_start }}</p>
          <p class="course-meta">时区 {{ table.timezone }} · 更新于 {{ formatUpdatedAt(table.updated_at, timezone) }}</p>
        </div>
        <Button
          variant="outline"
          size="sm"
          class="!h-8 w-full !text-[11px]"
          data-testid="course-manage-button"
          :disabled="busy"
          @click="emit('manage-course')"
        >
          <GraduationCap :size="13" /> 管理课程表
        </Button>
      </template>
      <div v-else class="tc-empty">
        <p>还没有生效的课程表。</p>
        <Button
          variant="secondary"
          size="sm"
          class="!h-8 !text-[11px]"
          data-testid="course-import-empty-button"
          :disabled="busy"
          @click="emit('manage-course')"
        >
          导入课程表
        </Button>
      </div>
    </section>

    <!-- 招聘邮箱：状态、消息与待确认事件 -->
    <section class="tc-section" aria-labelledby="tc-mail-title">
      <div class="tc-head">
        <h3 id="tc-mail-title" class="tc-title"><Mail :size="14" /> 招聘邮件</h3>
        <span v-if="attentionEventCount > 0" class="tc-count is-attention">{{ attentionEventCount }} 项待确认</span>
      </div>

      <div class="mail-status" :class="mailStatusClass" data-testid="mail-status-panel">
        <div class="mail-status-head">
          <strong>{{ mailStatusLabel }}</strong>
          <span v-if="mailStatus.configured" class="mail-account">{{ mailStatus.account_id }} / {{ mailStatus.mailbox }}</span>
          <span v-else class="mail-account">未配置</span>
        </div>
        <p v-if="mailStatus.message">{{ mailStatus.message }}</p>
        <p class="mail-status-meta">
          已同步 {{ mailStatus.message_count }} 封
          <template v-if="mailStatus.last_sync_at"> · 上次同步 {{ formatInstant(mailStatus.last_sync_at, timezone) }}</template>
        </p>
      </div>

      <div v-if="lastSyncResult" class="sync-result" :class="syncResultClass(lastSyncResult.status)" data-testid="mail-sync-result">
        <div class="sync-result-head">
          <strong>{{ syncResultLabel(lastSyncResult.status) }}</strong>
          <span>拉取 {{ lastSyncResult.fetched }} · 新增 {{ lastSyncResult.new_messages }} · 重复 {{ lastSyncResult.duplicates }} · 解析失败 {{ lastSyncResult.parse_failed }}</span>
        </div>
        <p v-if="lastSyncResult.message">{{ lastSyncResult.message }}</p>
      </div>
      <p v-if="lastSyncResult && (lastSyncResult.status === 'failed' || lastSyncResult.status === 'unavailable')" class="sched-error" role="alert">
        <TriangleAlert :size="13" class="mt-0.5 shrink-0" /><span>邮件同步失败，请稍后重试。</span>
      </p>
      <p v-else-if="lastSyncResult && lastSyncResult.status === 'partial'" class="sched-warning" role="alert" data-testid="mail-sync-partial-alert">
        <TriangleAlert :size="13" class="mt-0.5 shrink-0" /><span>本次同步部分成功：部分邮件解析失败或待重试，失败记录已保留。</span>
      </p>
      <p v-if="!mailStatus.configured" class="sched-hint">配置只读邮箱后即可同步招聘邮件；识别事件前需先配置并同步。</p>

      <template v-if="messages.length">
        <div class="sub-head">
          <h4>已同步邮件（{{ messages.length }}）</h4>
          <span class="sub-hint">只读同步，不标已读、不发送</span>
        </div>
        <ul class="msg-list">
          <li v-for="(message, index) in visibleMessages" :key="message.message_id" class="msg-row" :data-testid="`mail-message-${index}`">
            <div class="msg-main">
              <strong class="msg-subject">{{ message.subject || '（无主题）' }}</strong>
              <p class="msg-meta">{{ message.sender || '未知发件人' }} · {{ formatInstant(message.received_at, timezone) }}</p>
              <p class="msg-meta">
                <span class="sched-chip" :class="message.event_count > 0 ? 'status-extracted' : 'status-none'">
                  {{ message.event_count > 0 ? `已识别 ${message.event_count} 个事件` : '尚未识别事件' }}
                </span>
                <span v-if="message.has_attachments" class="attach-note">含附件（未下载）</span>
              </p>
            </div>
            <button
              v-if="message.event_count === 0"
              type="button"
              class="mail-extract-btn"
              :disabled="busy || !mailStatus.configured"
              :title="!mailStatus.configured ? '请先配置只读邮箱' : undefined"
              :data-testid="`mail-extract-${index}`"
              @click="emit('request-extract', message)"
            >
              <ShieldCheck :size="12" /> 授权并识别事件
            </button>
          </li>
        </ul>
        <button v-if="messages.length > 6" type="button" class="tc-more" @click="showAllMessages = !showAllMessages">
          {{ showAllMessages ? '收起邮件' : `显示全部 ${messages.length} 封邮件` }}
          <ChevronUp v-if="showAllMessages" :size="12" /><ChevronDown v-else :size="12" />
        </button>
      </template>

      <template v-if="sortedEvents.length">
        <div class="sub-head events-sub-head">
          <h4>招聘事件（{{ workspace.mail.events.length }}）</h4>
          <span class="sub-hint">点击查看原文证据</span>
        </div>
        <p v-if="attentionEventCount > 0" class="tc-attention" role="status">
          <TriangleAlert :size="13" /><strong>{{ attentionEventCount }} 个招聘事件待你确认</strong>
        </p>
        <p class="sched-hint" data-testid="mail-event-breakdown">
          待核对 {{ eventCategoryCounts.needs_review ?? 0 }} · 待规划 {{ eventCategoryCounts.ready_to_plan ?? 0 }} · 等待人工确认 {{ eventCategoryCounts.waiting_confirmation ?? 0 }} · 已完成 {{ eventCategoryCounts.completed ?? 0 }}
          <template v-if="(eventCategoryCounts.expired ?? 0) > 0"> · 已过期 {{ eventCategoryCounts.expired }}</template>
          <template v-if="(eventCategoryCounts.unavailable ?? 0) > 0"> · 状态不可用 {{ eventCategoryCounts.unavailable }}</template>
        </p>
        <div class="event-list">
          <div v-for="event in visibleEvents" :key="event.event_id" class="event-row" :data-testid="`mail-event-${event.event_id}`">
            <button type="button" class="event-main" @click="emit('event-click', event)">
              <div class="event-top">
                <span class="sched-chip" :class="eventTypeClass(event.event_type)">{{ MAIL_EVENT_LABELS[event.event_type] ?? event.event_type }}</span>
                <span class="sched-chip" :class="eventStateClass(event)" :title="eventStateReason(event)" data-testid="mail-event-state">{{ eventDispositionLabel(event) }}</span>
                <span v-if="linkedTaskByEventId.has(event.event_id)" class="sched-chip status-linked">已进入规划</span>
                <span v-if="event.warnings.length" class="warn-flag"><TriangleAlert :size="11" /> {{ event.warnings.length }} 条警告</span>
              </div>
              <strong class="event-company">{{ eventCompanyLine(event) }}</strong>
              <p class="event-meta">
                {{ event.event_time ? formatInstant(event.event_time, timezone) : '未识别到明确时间' }}
                <template v-if="event.location"> · {{ event.location }}</template>
              </p>
            </button>
            <button
              v-if="canPlanEvent(event)"
              type="button"
              class="event-plan-btn"
              :disabled="busy"
              :data-testid="`mail-event-plan-${event.event_id}`"
              @click="emit('planning-create', event)"
            >
              <ListTodo :size="12" /> 创建规划任务
            </button>
          </div>
        </div>
        <button v-if="sortedEvents.length > 5" type="button" class="tc-more" @click="showAllEvents = !showAllEvents">
          {{ showAllEvents ? '收起事件' : `显示全部 ${sortedEvents.length} 个事件` }}
          <ChevronUp v-if="showAllEvents" :size="12" /><ChevronDown v-else :size="12" />
        </button>
      </template>
    </section>

    <div v-if="!hasReminders" class="tc-all-clear" role="status" data-testid="transaction-center-empty">
      <CheckCircle2 :size="16" />
      <span>暂无需要处理的事项</span>
    </div>

    <!-- (c) 时间冲突 -->
    <section v-if="conflictRows.length" class="tc-section" aria-labelledby="tc-conflict-title">
      <div class="tc-head">
        <h3 id="tc-conflict-title" class="tc-title"><TriangleAlert :size="14" /> 时间冲突</h3>
        <span class="tc-count">{{ conflictRows.length }} 处</span>
      </div>
      <div class="conflict-list">
        <div v-for="(row, index) in visibleConflicts" :key="`${row.conflict.first_item_id}-${row.conflict.second_item_id}-${row.conflict.kind}`" class="conflict-card" :data-testid="`conflict-card-${index}`">
          <div class="conflict-head">
            <span class="conflict-kind">{{ conflictKindLabel(row.conflict) }}</span>
            <span>{{ describeConflictDetail(row.conflict) }}</span>
          </div>
          <div class="conflict-titles">
            <button type="button" class="conflict-title-btn" :disabled="busy" @click="emit('conflict-click', row.conflict.first_item_id)">{{ row.firstTitle }}</button>
            <span class="conflict-x">↔</span>
            <button type="button" class="conflict-title-btn" :disabled="busy" @click="emit('conflict-click', row.conflict.second_item_id)">{{ row.secondTitle }}</button>
          </div>
        </div>
      </div>
      <button v-if="conflictRows.length > 3" type="button" class="tc-more" @click="showAllConflicts = !showAllConflicts">
        {{ showAllConflicts ? '收起冲突' : `显示全部 ${conflictRows.length} 处冲突` }}
        <ChevronUp v-if="showAllConflicts" :size="12" /><ChevronDown v-else :size="12" />
      </button>
    </section>

    <!-- (d) 待处理规划任务 -->
    <section v-if="pendingPlanning.length" class="tc-section" aria-labelledby="tc-planning-title">
      <div class="tc-head">
        <h3 id="tc-planning-title" class="tc-title"><ListTodo :size="14" /> 待处理规划任务</h3>
        <span class="tc-count">{{ pendingPlanning.length }} 项</span>
      </div>
      <div class="planning-list">
        <button
          v-for="(task, index) in pendingPlanning"
          :key="task.task_id"
          type="button"
          class="planning-row"
          :data-testid="`planning-task-${index}`"
          @click="emit('planning-click', task)"
        >
          <strong>{{ task.target.title }}</strong>
          <span class="planning-state" :class="{ 'is-error': Boolean(task.error) }">{{ statusLabel(task) }} · 方案 v{{ task.run?.plan_version ?? 0 }}</span>
          <span class="planning-meta">更新于 {{ formatUpdatedAt(task.updated_at, timezone) }}</span>
        </button>
      </div>
      <button v-if="finishedPlanning.length" type="button" class="tc-more" @click="showFinishedPlanning = !showFinishedPlanning">
        {{ showFinishedPlanning ? '收起已结束任务' : `查看已结束任务（${finishedPlanning.length}）` }}
        <ChevronUp v-if="showFinishedPlanning" :size="12" /><ChevronDown v-else :size="12" />
      </button>
      <div v-if="showFinishedPlanning" class="planning-list finished-list">
        <button
          v-for="(task, index) in finishedPlanning"
          :key="task.task_id"
          type="button"
          class="planning-row is-finished"
          :data-testid="`planning-finished-${index}`"
          @click="emit('planning-click', task)"
        >
          <strong>{{ task.target.title }}</strong>
          <span class="planning-state">{{ statusLabel(task) }}</span>
          <span class="planning-meta">更新于 {{ formatUpdatedAt(task.updated_at, timezone) }}</span>
        </button>
      </div>
    </section>

    <!-- (e) 即将到来的面试和笔试 -->
    <section v-if="workspace.upcoming.length" class="tc-section" aria-labelledby="tc-upcoming-title">
      <div class="tc-head">
        <h3 id="tc-upcoming-title" class="tc-title"><CalendarClock :size="14" /> 即将到来的面试和笔试</h3>
        <span class="tc-count">{{ workspace.upcoming.length }} 项</span>
      </div>
      <div class="upcoming-list">
        <button
          v-for="(item, index) in workspace.upcoming"
          :key="item.item_id"
          type="button"
          class="upcoming-row"
          :data-testid="`upcoming-item-${index}`"
          @click="emit('item-click', item)"
        >
          <span class="upcoming-date">
            <strong>{{ formatInstantDate(item.time_range.start, timezone) }}</strong>
            <span>{{ formatInstantTime(item.time_range.start, timezone) }}–{{ formatInstantTime(item.time_range.end, timezone) }}</span>
          </span>
          <span class="upcoming-main">
            <strong>{{ item.title }}</strong>
            <span class="upcoming-kind" :style="{ background: SCHEDULE_KIND_META[item.kind].bg, color: SCHEDULE_KIND_META[item.kind].text }">{{ SCHEDULE_KIND_META[item.kind].label }}</span>
            <span v-if="item.location" class="upcoming-loc">{{ item.location }}</span>
          </span>
        </button>
      </div>
    </section>

    <!-- (f) AI 日程助手 -->
    <section class="tc-section" aria-labelledby="tc-ai-title">
      <div class="tc-head">
        <h3 id="tc-ai-title" class="tc-title"><Sparkles :size="14" /> AI 日程助手</h3>
      </div>
      <p class="tc-desc">查找空闲时间，或为即将到来的面试、笔试生成不冲突的准备任务建议。</p>
      <div class="ai-actions">
        <Button variant="outline" size="sm" class="!h-8 !text-[11px]" data-testid="assistant-find-free" :disabled="busy" @click="emit('open-free-slots')">
          <Search :size="13" /> 查找空闲时间
        </Button>
        <Button size="sm" class="!h-8 !text-[11px]" data-testid="assistant-prep-plan" :disabled="busy" @click="emit('generate-prep-plan')">
          <Sparkles :size="13" /> 生成准备计划
        </Button>
      </div>
      <p class="sched-hint">生成建议后需你确认才会写入日程；交给 AI 助手也需手动发送。</p>
    </section>
  </aside>
</template>

<style scoped>
.center-card { display: flex; min-width: 0; flex-direction: column; overflow: hidden; }
.center-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; padding: 13px 14px 11px; border-bottom: 1px solid #eef0f6; }
.center-title { margin: 0; color: #242438; font-size: 14px; font-weight: 600; line-height: 1.4; letter-spacing: -0.01em; }
.center-sub { margin: 2px 0 0; color: #8a8ea4; font-size: 10px; line-height: 1.5; }
.center-mode { flex: 0 0 auto; padding: 2px 7px; border-radius: 999px; background: #f1f2f8; color: #6b7088; font-size: 9.5px; font-weight: 500; white-space: nowrap; }
.tc-section { display: grid; gap: 8px; padding: 12px 14px 13px; border-top: 1px solid #eef0f6; }
.tc-section:first-of-type { border-top: 0; }
.tc-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.tc-title { display: flex; align-items: center; gap: 5px; margin: 0; color: #2f314b; font-size: 12px; font-weight: 600; line-height: 1.45; }
.tc-title svg { color: #6366f1; flex: 0 0 auto; }
.tc-count { flex: 0 0 auto; padding: 1px 6px; border-radius: 999px; background: #f1f2f8; color: #6b7088; font-size: 9.5px; line-height: 1.6; white-space: nowrap; }
.tc-count.is-attention { background: #fff1df; color: #8a5a12; font-weight: 600; }
.tc-attention { display: flex; align-items: flex-start; gap: 5px; margin: 0; padding: 6px 8px; border: 1px solid #f0d6a8; border-radius: 8px; background: #fff8ec; color: #8a5a15; font-size: 10.5px; line-height: 1.55; }
.tc-attention svg { flex: 0 0 auto; margin-top: 1px; }
.tc-all-clear { display: flex; align-items: center; gap: 7px; margin: 10px 14px 4px; padding: 10px 12px; border: 1px dashed #d9dceb; border-radius: 9px; background: #fbfbfe; color: #555a76; font-size: 11.5px; line-height: 1.6; }
.tc-all-clear svg { flex: 0 0 auto; color: #3f9a73; }
.tc-desc { margin: 0; color: #6b6f89; font-size: 10.5px; line-height: 1.65; }
.course-card { padding: 8px 10px; border: 1px solid #dfe3fb; border-radius: 9px; background: #f7f8ff; }
.course-term { display: block; color: #373c69; font-size: 11.5px; font-weight: 600; line-height: 1.55; overflow-wrap: anywhere; }
.course-meta { margin: 2px 0 0; color: #777ca0; font-size: 10px; line-height: 1.6; overflow-wrap: anywhere; }
.tc-empty { display: grid; gap: 5px; justify-items: start; padding: 9px 10px; border: 1px dashed #d9dceb; border-radius: 9px; background: #fbfbfe; }
.tc-empty p { margin: 0; color: #555a76; font-size: 11px; line-height: 1.6; }
.tc-empty-line { margin: 0; color: #8a8ea4; font-size: 10.5px; line-height: 1.65; }
.tc-more { display: inline-flex; align-items: center; justify-content: center; gap: 3px; justify-self: start; border: 0; border-radius: 6px; padding: 2px 3px; background: transparent; color: #5a5fd0; font-family: inherit; font-size: 10px; line-height: 1.6; }
.tc-more:hover { text-decoration: underline; }

.mail-status { display: grid; gap: 3px; padding: 8px 10px; border: 1px solid #e3e6f2; border-radius: 9px; background: #fbfbfe; }
.mail-status.is-failed { border-color: #f0cdcb; background: #fff6f5; }
.mail-status.is-partial { border-color: #efdfc0; background: #fffaf0; }
.mail-status.is-ok { border-color: #cae8d8; background: #f4fbf7; }
.mail-status.is-unconfigured { border-color: #efdfc0; background: #fffaf0; }
.mail-status-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 5px; }
.mail-status-head strong { color: #353850; font-size: 11.5px; font-weight: 600; }
.mail-status.is-failed .mail-status-head strong { color: #a1443d; }
.mail-status.is-partial .mail-status-head strong { color: #8a5a12; }
.mail-status.is-ok .mail-status-head strong { color: #22754c; }
.mail-status.is-unconfigured .mail-status-head strong { color: #8a5a12; }
.mail-account { color: #8a8ea4; font-size: 9.5px; overflow-wrap: anywhere; }
.mail-status p { margin: 0; color: #6c7088; font-size: 10.5px; line-height: 1.6; overflow-wrap: anywhere; }
.mail-status .mail-status-meta { color: #8a8ea4; font-size: 9.5px; }
.sync-result { display: grid; gap: 2px; padding: 7px 9px; border: 1px solid #cae8d8; border-radius: 8px; background: #f5fcf8; }
.sync-result.is-failed { border-color: #f0cdcb; background: #fff6f5; }
.sync-result.is-partial { border-color: #efdfc0; background: #fffaf0; }
.sync-result.is-empty { border-color: #e3e6f2; background: #fbfbfe; }
.sync-result-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px; }
.sync-result-head strong { color: #22754c; font-size: 10.5px; font-weight: 600; }
.sync-result.is-failed .sync-result-head strong { color: #a1443d; }
.sync-result.is-partial .sync-result-head strong { color: #8a5a12; }
.sync-result.is-empty .sync-result-head strong { color: #5c6079; }
.sync-result-head span { color: #7d8198; font-size: 9.5px; line-height: 1.5; }
.sync-result p { margin: 0; color: #626781; font-size: 10px; line-height: 1.6; overflow-wrap: anywhere; }
.sync-result .sync-result-meta { color: #8a8ea4; font-size: 9.5px; }
.sched-warning { display: flex; align-items: flex-start; gap: 5px; margin: 0; color: #8a5a12; font-size: 10px; line-height: 1.6; }
.sub-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px; margin-top: 2px; }
.sub-head h4 { margin: 0; color: #50546f; font-size: 10.5px; font-weight: 600; }
.sub-hint { color: #9a9eb3; font-size: 9.5px; }
.events-sub-head { margin-top: 6px; padding-top: 8px; border-top: 1px dashed #e7e9f2; }
.msg-list { display: grid; gap: 5px; max-height: 250px; margin: 0; padding: 0; overflow-y: auto; list-style: none; scrollbar-width: thin; }
.msg-row { display: grid; gap: 5px; padding: 7px 8px; border: 1px solid #e9ebf4; border-radius: 8px; background: #ffffff; }
.msg-subject { display: block; overflow: hidden; color: #353850; font-size: 11px; font-weight: 600; line-height: 1.5; text-overflow: ellipsis; white-space: nowrap; }
.msg-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin: 2px 0 0; color: #8589a0; font-size: 9.5px; line-height: 1.5; overflow-wrap: anywhere; }
.attach-note { color: #999db2; font-size: 9px; }
.sched-chip.status-none { background: #f1f2f8; color: #777b92; }
.mail-extract-btn { display: inline-flex; align-items: center; justify-content: center; gap: 4px; width: fit-content; height: 25px; border: 1px solid #d9dcf3; border-radius: 7px; background: #ffffff; padding: 0 8px; color: #4f54c8; font-family: inherit; font-size: 9.5px; font-weight: 500; white-space: nowrap; }
.mail-extract-btn:hover { border-color: #bfc4f3; background: #f6f7ff; }
.mail-extract-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.event-list { display: grid; gap: 5px; }
.event-row { display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; padding: 7px 8px; border: 1px solid #e9ebf4; border-radius: 8px; background: #ffffff; }
.event-main { display: grid; gap: 3px; width: 100%; border: 0; padding: 0; background: transparent; font-family: inherit; text-align: left; }
.event-main:hover .event-company { color: #4f54c8; }
.event-top { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.event-top .sched-chip { border: 1px solid transparent; }
.type-interview { background: #eef0ff; color: #454bb5; }
.type-exam { background: #fff1df; color: #8f5714; }
.type-reschedule { background: #f3ecff; color: #6a4aa3; }
.type-neutral { background: #f1f2f7; color: #5f637a; }
.status-review { background: #fff1df; color: #8a5a12; }
.status-linked { background: #e8f8ee; color: #226f47; }
.status-extracted { background: #eef0ff; color: #454bb5; }
.status-muted { background: #f1f2f7; color: #5f637a; }
.status-waiting { background: #fff1df; color: #8a5a12; }
.warn-flag { display: inline-flex; align-items: center; gap: 2px; color: #9a6a1f; font-size: 9px; line-height: 1.5; white-space: nowrap; }
.event-company { color: #353850; font-size: 11px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.event-meta { margin: 0; color: #8589a0; font-size: 9.5px; line-height: 1.55; overflow-wrap: anywhere; }
.event-plan-btn { display: inline-flex; align-items: center; justify-content: center; gap: 4px; width: fit-content; height: 25px; border: 1px solid #d9dcf3; border-radius: 7px; background: #f8f9ff; padding: 0 8px; color: #4f54c8; font-family: inherit; font-size: 9.5px; font-weight: 500; white-space: nowrap; }
.event-plan-btn:hover { border-color: #bfc4f3; background: #eef0ff; }

.conflict-list { display: grid; gap: 5px; }
.conflict-card { display: grid; gap: 4px; padding: 7px 8px; border: 1px solid #f0e0c4; border-radius: 8px; background: #fffaef; }
.conflict-head { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; color: #87663c; font-size: 9.5px; line-height: 1.5; }
.conflict-kind { padding: 1px 6px; border-radius: 999px; background: #f7e4c2; color: #7c5216; font-size: 9px; font-weight: 600; white-space: nowrap; }
.conflict-titles { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.conflict-title-btn { border: 0; border-radius: 5px; padding: 1px 2px; background: transparent; color: #4d3a1e; font-family: inherit; font-size: 11px; font-weight: 600; line-height: 1.5; text-align: left; text-decoration: underline; text-decoration-color: rgba(124, 82, 22, 0.35); text-underline-offset: 3px; overflow-wrap: anywhere; }
.conflict-title-btn:hover { color: #34250f; text-decoration-color: currentColor; }
.conflict-x { color: #b08a50; font-size: 10px; }
.conflict-hint { margin: 0; color: #9b8057; font-size: 9.5px; line-height: 1.5; }

.planning-list { display: grid; gap: 5px; }
.planning-row { display: grid; gap: 2px; width: 100%; padding: 7px 9px; border: 1px solid #e6e0fb; border-radius: 8px; background: #faf9ff; font-family: inherit; text-align: left; }
.planning-row:hover { border-color: #c9c2f5; background: #f5f3ff; }
.planning-row.is-finished { border-color: #e9ebf4; background: #fbfbfe; }
.planning-row strong { color: #34364f; font-size: 11px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.planning-state { color: #565acc; font-size: 10px; font-weight: 500; line-height: 1.5; }
.planning-state.is-error { color: #a1443d; }
.planning-row.is-finished .planning-state { color: #6d7188; }
.planning-meta { color: #8a8ea4; font-size: 9.5px; line-height: 1.5; }
.finished-list { margin-top: 2px; }

.upcoming-list { display: grid; gap: 5px; }
.upcoming-row { display: flex; align-items: flex-start; gap: 8px; width: 100%; padding: 7px 8px; border: 1px solid #e9ebf4; border-radius: 8px; background: #ffffff; font-family: inherit; text-align: left; }
.upcoming-row:hover { border-color: #cfd3ee; background: #fafbff; }
.upcoming-date { display: grid; width: 77px; flex: 0 0 auto; gap: 1px; padding-top: 1px; }
.upcoming-date strong { color: #454963; font-size: 9.5px; font-weight: 600; line-height: 1.45; }
.upcoming-date span { color: #8a8ea4; font-size: 9.5px; line-height: 1.45; }
.upcoming-main { display: flex; min-width: 0; flex: 1; flex-wrap: wrap; align-items: center; gap: 4px 5px; }
.upcoming-main strong { flex-basis: 100%; color: #353850; font-size: 11px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.upcoming-kind { padding: 1px 5px; border-radius: 4px; font-size: 9px; font-weight: 500; line-height: 1.5; }
.upcoming-loc { color: #8a8ea4; font-size: 9.5px; line-height: 1.5; overflow-wrap: anywhere; }

.ai-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.ai-actions :deep(button) { flex: 1 1 auto; }

@media (max-width: 639px) {
  .tc-section { padding: 11px 12px 12px; }
  .center-head { padding: 12px 12px 10px; }
}
</style>

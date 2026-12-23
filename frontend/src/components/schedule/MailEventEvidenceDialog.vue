<script setup lang="ts">
import { computed } from 'vue'
import {
  CalendarClock,
  CircleAlert,
  FileSearch,
  Info,
  ListTodo,
  LoaderCircle,
  MapPin,
  TriangleAlert,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  EVIDENCE_FIELD_LABELS,
  formatInstant,
  MAIL_EVENT_LABELS,
  MAIL_EVENT_STATUS_LABELS,
} from '@/lib/schedule'
import type { JobMailEvent, MailEventDispositionView, PlanningTaskView } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  event: JobMailEvent
  eventState: MailEventDispositionView | null
  linkedTask: PlanningTaskView | null
  timezone: string
  busy: boolean
  error: string
}>()

const emit = defineEmits<{
  close: []
  'create-planning': [event: JobMailEvent]
  'open-task': [task: PlanningTaskView]
}>()

const evidenceRows = computed(() =>
  Object.entries(props.event.evidence).map(([key, value]) => ({
    key,
    label: EVIDENCE_FIELD_LABELS[key] ?? key,
    value,
  })),
)
const canPlan = computed(() => props.eventState?.can_plan === true)

function requestClose(): void {
  if (!props.busy) emit('close')
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[640px]" data-testid="mail-event-evidence-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><FileSearch :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">招聘邮件事件证据</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            仅展示识别结果与邮件正文逐字原文片段；系统不会自动接受邀请、改期或发送任何邮件。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="event-head">
          <div class="min-w-0">
            <h3 class="event-title">{{ event.company || '未识别公司' }}<template v-if="event.position"> · {{ event.position }}</template></h3>
            <p class="event-sub">事件 #{{ event.event_index + 1 }} · 提取于 {{ formatInstant(event.extracted_at, timezone) }}</p>
          </div>
          <div class="event-badges">
            <span class="sched-chip" :class="`type-${event.event_type}`">{{ MAIL_EVENT_LABELS[event.event_type] ?? event.event_type }}</span>
            <span class="sched-chip" :class="event.status === 'needs_review' ? 'status-review' : event.status === 'linked' ? 'status-linked' : 'status-extracted'">
              {{ eventState?.label ?? MAIL_EVENT_STATUS_LABELS[event.status] ?? event.status }}
            </span>
          </div>
        </div>

        <div class="fact-grid">
          <div class="fact">
            <span class="fact-label"><CalendarClock :size="12" /> 活动时间</span>
            <strong>{{ event.event_time ? formatInstant(event.event_time, timezone) : '未识别到明确时间' }}</strong>
          </div>
          <div class="fact">
            <span class="fact-label">截止时间</span>
            <strong>{{ event.deadline ? formatInstant(event.deadline, timezone) : '未提供' }}</strong>
          </div>
          <div class="fact">
            <span class="fact-label"><MapPin :size="12" /> 地点</span>
            <strong>{{ event.location || '未提供' }}</strong>
          </div>
          <div class="fact">
            <span class="fact-label"><Info :size="12" /> 来源邮件</span>
            <strong class="break-any">{{ event.source_message_id }}</strong>
          </div>
        </div>

        <section v-if="event.warnings.length" class="warning-panel" aria-label="事件警告" data-testid="mail-event-warnings">
          <h4><TriangleAlert :size="14" /> 需要留意的警告（{{ event.warnings.length }}）</h4>
          <ul>
            <li v-for="(warning, index) in event.warnings" :key="`warn-${index}`">{{ warning }}</li>
          </ul>
        </section>

        <section class="evidence-section" aria-label="邮件原文证据" data-testid="mail-event-evidence">
          <h4><FileSearch :size="14" /> 原文证据（逐字片段）</h4>
          <p v-if="!evidenceRows.length" class="sched-hint">该事件没有提供原文证据片段，请谨慎判断，不要仅凭摘要操作。</p>
          <div v-for="row in evidenceRows" :key="row.key" class="evidence-row" :data-testid="`evidence-${row.key}`">
            <span class="evidence-key">{{ row.label }} <code>{{ row.key }}</code></span>
            <blockquote>{{ row.value }}</blockquote>
          </div>
        </section>

        <p v-if="eventState" class="sched-info" data-testid="mail-event-disposition-reason">
          {{ eventState.reason }}
        </p>
        <p class="sched-info">
          事件时间来自模型识别；如有警告或缺少证据，请以原始邮件为准。创建规划任务前，你仍需要人工核对并填写目标时间与候选窗口。
        </p>

        <p v-if="error" class="sched-error" role="alert"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ error }}</span></p>
      </div>

      <div class="sched-dialog-foot">
        <Button variant="outline" :disabled="busy" @click="requestClose">关闭</Button>
        <Button
          v-if="linkedTask"
          variant="outline"
          :disabled="busy"
          data-testid="evidence-open-task"
          @click="emit('open-task', linkedTask)"
        >
          <ListTodo :size="13" /> 查看规划任务
        </Button>
        <Button
          v-if="canPlan"
          :disabled="busy"
          data-testid="evidence-create-planning"
          @click="emit('create-planning', event)"
        >
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          创建规划任务
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.event-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 8px; }
.event-title { margin: 0; color: #242438; font-size: 16px; font-weight: 600; line-height: 1.45; letter-spacing: -0.01em; overflow-wrap: anywhere; }
.event-sub { margin: 3px 0 0; color: #8a8ea4; font-size: 10.5px; line-height: 1.5; }
.event-badges { display: flex; flex-wrap: wrap; gap: 4px; }
.event-badges .sched-chip { border: 1px solid transparent; }
.type-interview { background: #eef0ff; color: #454bb5; }
.type-written_test { background: #fff1df; color: #8f5714; }
.type-reschedule { background: #f3ecff; color: #6a4aa3; }
.type-unknown, .type-deadline, .type-cancellation { background: #f1f2f7; color: #5f637a; }
.status-review { background: #fff1df; color: #8a5a12; }
.status-linked { background: #e8f8ee; color: #226f47; }
.status-extracted { background: #eef0ff; color: #454bb5; }
.fact-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.fact { padding: 8px 10px; border: 1px solid #e9ebf4; border-radius: 9px; background: #fbfbfe; }
.fact-label { display: flex; align-items: center; gap: 4px; color: #8a8ea4; font-size: 10px; line-height: 1.5; }
.fact strong { display: block; margin-top: 2px; color: #3b3e59; font-size: 11.5px; font-weight: 500; line-height: 1.55; overflow-wrap: anywhere; }
.break-any { overflow-wrap: anywhere; word-break: break-all; }
.warning-panel { padding: 9px 11px; border: 1px solid #efdfc0; border-radius: 9px; background: #fff9ec; }
.warning-panel h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #7b5c2e; font-size: 11.5px; font-weight: 600; }
.warning-panel ul { margin: 5px 0 0; padding-left: 17px; color: #7b5c2e; font-size: 11px; line-height: 1.7; }
.evidence-section { display: grid; gap: 7px; }
.evidence-section h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #3e4160; font-size: 11.5px; font-weight: 600; }
.evidence-row { display: grid; gap: 4px; }
.evidence-key { color: #6b7088; font-size: 10.5px; font-weight: 500; }
.evidence-key code { margin-left: 4px; padding: 1px 4px; border-radius: 4px; background: #f1f2f8; color: #8a8ea4; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 9.5px; }
.evidence-row blockquote { margin: 0; padding: 8px 10px; border: 1px solid #e8eaf3; border-left: 3px solid #b9bdf2; border-radius: 0 8px 8px 0; background: #fbfbff; color: #333652; font-size: 11.5px; line-height: 1.75; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 520px) {
  .fact-grid { grid-template-columns: 1fr; }
}
</style>

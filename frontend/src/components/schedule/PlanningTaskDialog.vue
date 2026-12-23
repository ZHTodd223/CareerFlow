<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ArrowRight,
  CalendarCheck,
  CheckCircle2,
  CircleAlert,
  CircleCheck,
  Clock,
  ListTodo,
  LoaderCircle,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TriangleAlert,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import {
  formatDurationMinutes,
  formatInstant,
  formatInstantDate,
  formatInstantTime,
  formatTimeRange,
  PLANNING_OUTCOME_LABELS,
  PLANNING_STAGE_LABELS,
  REPLY_TYPE_LABELS,
  SCHEDULE_KIND_META,
  WAITING_TYPE_LABELS,
  zonedInputToIso,
} from '@/lib/schedule'
import type {
  ConfirmationDecision,
  PlanningChooseRequest,
  PlanningDecisionRequest,
  PlanningReplyRequest,
  PlanningTaskView,
  RecruiterReplyType,
  ScheduleItem,
  TimeRange,
} from '@/types/schedule'

const props = defineProps<{
  open: boolean
  task: PlanningTaskView
  timezone: string
  busy: boolean
  error: string
  registeredItem: ScheduleItem | null
}>()

const emit = defineEmits<{
  close: []
  refresh: []
  start: []
  choose: [payload: PlanningChooseRequest]
  communication: [payload: PlanningDecisionRequest]
  registration: [payload: PlanningDecisionRequest]
  reply: [payload: PlanningReplyRequest]
  resume: []
  handoff: []
  'open-item': [itemId: string]
}>()

const run = computed(() => props.task.run)
const stage = computed(() => run.value?.stage ?? 'not_started')
const waitingType = computed(() => run.value?.waiting_type ?? null)
const currentTarget = computed(() => run.value?.target ?? props.task.target)
const targetMeta = computed(() => SCHEDULE_KIND_META[currentTarget.value.kind])

const selectedCandidateId = ref('')
const candidateConfirmed = ref(false)
const commAck = ref(false)
const registrationAck = ref(false)
const replyType = ref<RecruiterReplyType>('accept')
const replyStart = ref('')
const replyEnd = ref('')
const replyConfirmed = ref(false)
const resumeAck = ref(false)
const startAck = ref(false)
const localError = ref('')

const replyTypes: RecruiterReplyType[] = ['accept', 'reject', 'propose_new_time']

watch(
  () => [
    props.task.task_id,
    run.value?.stage,
    run.value?.waiting_type,
    run.value?.plan_version,
    run.value?.outcome,
  ] as const,
  () => {
    selectedCandidateId.value = ''
    candidateConfirmed.value = false
    commAck.value = false
    registrationAck.value = false
    replyType.value = 'accept'
    replyStart.value = ''
    replyEnd.value = ''
    replyConfirmed.value = false
    resumeAck.value = false
    startAck.value = false
    localError.value = ''
  },
)

const selectedCandidate = computed(() => {
  return run.value?.candidates.find((candidate) => candidate.candidate_id === selectedCandidateId.value) ?? null
})

const communicationCandidate = computed(() => {
  const request = run.value?.request
  if (request && (request.kind === 'communication_confirmation' || request.kind === 'recruiter_reply')) {
    return request.candidate
  }
  return run.value?.simulated_communication?.candidate ?? null
})

const registrationInfo = computed(() => {
  const request = run.value?.request
  if (request && request.kind === 'registration_confirmation') {
    return {
      title: request.title,
      start: request.start,
      end: request.end,
      duration: request.duration_minutes,
      source: request.source,
      message: request.message,
    }
  }
  const slot = run.value?.registration_slot
  if (!slot) return null
  return {
    title: props.task.target.title,
    start: slot.start,
    end: slot.end,
    duration: slot.duration_minutes,
    source: run.value?.registration_source || 'no_conflict',
    message: '',
  }
})

const hasFinishedOutcome = computed(() => stage.value === 'finished' || Boolean(run.value?.outcome))

function registrationSourceLabel(source: string): string {
  if (source === 'recruiter_accepted') return '招聘方（模拟）已接受'
  if (source === 'no_conflict') return '无冲突直接登记'
  return source || '未标注'
}

function waitingLabel(value: string | null): string {
  if (!value) return ''
  return WAITING_TYPE_LABELS[value as keyof typeof WAITING_TYPE_LABELS] ?? value
}

function stageLabel(value: string): string {
  return PLANNING_STAGE_LABELS[value as keyof typeof PLANNING_STAGE_LABELS] ?? value
}

function outcomeLabel(value: string | null): string {
  if (!value) return ''
  return PLANNING_OUTCOME_LABELS[value as keyof typeof PLANNING_OUTCOME_LABELS] ?? value
}

function requestClose(): void {
  if (!props.busy) emit('close')
}

function candidateTime(candidate: { start: string; end: string; duration_minutes: number }): string {
  const startKey = formatInstantDate(candidate.start, props.timezone)
  const endKey = formatInstantDate(candidate.end, props.timezone)
  const startTime = formatInstantTime(candidate.start, props.timezone)
  const endTime = formatInstantTime(candidate.end, props.timezone)
  const range = startKey === endKey ? `${startTime}–${endTime}` : `${startTime} – ${endTime}`
  return `${startKey} ${range} · ${formatDurationMinutes(candidate.duration_minutes)}`
}

function chooseCandidate(): void {
  localError.value = ''
  if (!run.value) return
  if (!selectedCandidateId.value || !candidateConfirmed.value) {
    localError.value = '请先选择一个候选时段并勾选确认。'
    return
  }
  emit('choose', { plan_version: run.value.plan_version, candidate_id: selectedCandidateId.value, confirmed: true })
}

function decideCommunication(decision: ConfirmationDecision): void {
  localError.value = ''
  if (!run.value) return
  if (!commAck.value) {
    localError.value = '请先勾选确认你已知悉这是模拟沟通。'
    return
  }
  emit('communication', { plan_version: run.value.plan_version, decision, acknowledged: true })
}

function decideRegistration(decision: ConfirmationDecision): void {
  localError.value = ''
  if (!run.value) return
  if (!registrationAck.value) {
    localError.value = '请先勾选确认你的登记决定。'
    return
  }
  emit('registration', { plan_version: run.value.plan_version, decision, acknowledged: true })
}

function submitReply(): void {
  localError.value = ''
  if (!run.value) return
  if (!replyConfirmed.value) {
    localError.value = '请先勾选确认：这是模拟回复，系统不会发送真实邮件。'
    return
  }
  const communicationId =
    run.value.simulated_communication?.communication_id ??
    (run.value.request?.kind === 'recruiter_reply' ? run.value.request.communication_id : '')
  if (!communicationId) {
    localError.value = '当前页面缺少正在确认的模拟沟通记录，请刷新任务后重新核对。'
    return
  }
  let proposed: TimeRange | null = null
  if (replyType.value === 'propose_new_time') {
    if (!replyStart.value || !replyEnd.value) {
      localError.value = '提出新时段时必须填写开始与结束时间。'
      return
    }
    try {
      const startIso = zonedInputToIso(replyStart.value, props.timezone)
      const endIso = zonedInputToIso(replyEnd.value, props.timezone)
      if (new Date(endIso).getTime() <= new Date(startIso).getTime()) {
        localError.value = '新时段的结束时间必须晚于开始时间。'
        return
      }
      proposed = { start: startIso, end: endIso }
    } catch {
      localError.value = '新时段格式无效，请重新选择。'
      return
    }
  }
  emit('reply', {
    plan_version: run.value.plan_version,
    communication_id: communicationId,
    reply_type: replyType.value,
    proposed_time: proposed,
    confirmed: true,
  })
}

function resumeTask(): void {
  localError.value = ''
  if (!resumeAck.value) {
    localError.value = '请先勾选确认恢复该规划任务。'
    return
  }
  emit('resume')
}

function startTask(): void {
  localError.value = ''
  if (!startAck.value) {
    localError.value = '请先勾选确认启动该规划任务。'
    return
  }
  emit('start')
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[780px]" data-testid="planning-task-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><ListTodo :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">规划任务详情</DialogTitle>
          <DialogDescription class="sched-dialog-desc">
            真实 LangGraph 规划工作流的当前等待点或终态。每一步都需要你的明确决定；所有沟通均为模拟，不会发送或接收真实邮件。
          </DialogDescription>
        </div>
      </div>

      <div class="sched-dialog-body">
        <div class="task-head">
          <div class="min-w-0 flex-1">
            <h3 class="task-title" data-testid="planning-task-title">{{ task.target.title }}</h3>
            <p class="task-id">真实规划工作流任务 · 每一步由你确认</p>
          </div>
          <div class="task-badges">
            <span class="sched-chip" :class="`stage-${stage}`" data-testid="planning-task-stage">{{ stageLabel(stage) }}</span>
            <span v-if="waitingType" class="sched-chip waiting-chip">{{ waitingLabel(waitingType) }}</span>
            <span v-if="run" class="sched-chip neutral">方案 v{{ run.plan_version }}</span>
            <span v-if="run && run.replan_count > 0" class="sched-chip neutral">重规划 {{ run.replan_count }} 次</span>
          </div>
        </div>

        <p v-if="task.error" class="sched-error" role="alert"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ task.error }}</span></p>
        <p v-if="run && run.invalid_reason" class="sched-warning"><TriangleAlert :size="13" class="mr-1 inline align-[-2px]" />方案无效原因：{{ run.invalid_reason }}</p>
        <p v-if="run && run.checkpoint_error" class="sched-warning"><TriangleAlert :size="13" class="mr-1 inline align-[-2px]" />{{ run.checkpoint_error }}</p>

        <div class="summary-grid">
          <div class="summary-item">
            <span class="summary-label">当前目标时间（{{ timezone }}）</span>
            <strong>{{ formatTimeRange(currentTarget.time_range, timezone) }}</strong>
            <span class="sched-chip kind-chip" :style="{ background: targetMeta.bg, color: targetMeta.text, border: `1px solid ${targetMeta.border}` }">{{ targetMeta.label }}</span>
          </div>
          <div class="summary-item">
            <span class="summary-label">用户给定的候选窗口（{{ task.candidate_windows.length }}）</span>
            <ul class="window-list">
              <li v-for="(window, index) in task.candidate_windows" :key="`tw-${index}`">{{ formatTimeRange(window, timezone) }}</li>
            </ul>
          </div>
        </div>

        <div v-if="run && run.target" class="sched-hint">
          原始邀请：{{ task.target.title }} · {{ formatTimeRange(task.target.time_range, timezone) }}；当前目标可能已因模拟回复而更新。
        </div>

        <section v-if="run && run.conflict_details.length" class="note-panel is-amber" aria-label="冲突说明" data-testid="planning-conflict-details">
          <h4><TriangleAlert :size="14" /> 冲突说明</h4>
          <ul><li v-for="(detail, index) in run.conflict_details" :key="`cd-${index}`">{{ detail }}</li></ul>
        </section>

        <section v-if="run && run.manual_reasons.length" class="note-panel is-amber" aria-label="转人工原因" data-testid="planning-manual-reasons">
          <h4><ShieldAlert :size="14" /> 转人工原因</h4>
          <ul><li v-for="(reason, index) in run.manual_reasons" :key="`mr-${index}`">{{ reason }}</li></ul>
        </section>

        <section v-if="run && run.candidates.length" class="candidate-section" aria-label="当前方案候选时段">
          <h4 class="section-title"><Clock :size="14" /> 当前方案候选（{{ run.candidates.length }}）</h4>
          <div v-if="waitingType === 'candidate_selection'" class="candidate-list" role="radiogroup" aria-label="选择候选时段">
            <label
              v-for="candidate in run.candidates"
              :key="candidate.candidate_id"
              class="candidate-row"
              :class="{ 'is-selected': selectedCandidateId === candidate.candidate_id, 'is-chosen': run.selected_candidate_id === candidate.candidate_id }"
              :data-testid="`planning-candidate-${candidate.rank}`"
            >
              <input v-model="selectedCandidateId" type="radio" name="planning-candidate" :value="candidate.candidate_id" :disabled="busy" />
              <span class="candidate-rank">#{{ candidate.rank }}</span>
              <span class="candidate-time">{{ candidateTime(candidate) }}</span>
              <span v-if="run.selected_candidate_id === candidate.candidate_id" class="sched-chip selected-chip">已选</span>
            </label>
          </div>
          <ul v-else class="candidate-static">
            <li v-for="candidate in run.candidates" :key="candidate.candidate_id" :class="{ 'is-chosen': run.selected_candidate_id === candidate.candidate_id }">
              #{{ candidate.rank }} · {{ candidateTime(candidate) }}
              <span v-if="run.selected_candidate_id === candidate.candidate_id" class="sched-chip selected-chip">已选</span>
            </li>
          </ul>
          <template v-if="waitingType === 'candidate_selection'">
            <label class="sched-check">
              <input v-model="candidateConfirmed" type="checkbox" data-testid="planning-candidate-ack" :disabled="busy || !selectedCandidateId" />
              <span>我确认选择上方选中的候选时段作为新的规划目标，并提交给工作流继续检查。{{ selectedCandidate ? `（${candidateTime(selectedCandidate)}）` : '' }}</span>
            </label>
            <div class="action-row">
              <Button :disabled="busy || !selectedCandidateId || !candidateConfirmed" data-testid="planning-choose-candidate-submit" @click="chooseCandidate">
                <LoaderCircle v-if="busy" :size="14" class="sched-spin" /> 确认选择候选时段
              </Button>
            </div>
          </template>
        </section>

        <section v-if="stage === 'interrupted'" class="action-panel" data-testid="planning-interrupted-panel">
          <h4><ShieldAlert :size="14" /> 工作流执行中断</h4>
          <p>恢复只会继续已有有效批准的执行，不会重新规划或扩大授权范围。请核对当前等待点状态后再恢复。</p>
          <label class="sched-check">
            <input v-model="resumeAck" type="checkbox" data-testid="planning-resume-ack" :disabled="busy" />
            <span>我确认恢复该执行中断的规划任务。</span>
          </label>
          <div class="action-row">
            <Button :disabled="busy || !resumeAck" data-testid="planning-resume-submit" @click="resumeTask">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" /> 恢复执行
            </Button>
          </div>
        </section>

        <section v-else-if="stage === 'awaiting_input' && waitingType === 'communication_confirmation'" class="action-panel" data-testid="planning-communication-panel">
          <h4><MessageSquare :size="14" /> 确认模拟改期沟通</h4>
          <p v-if="run?.request?.message">{{ run.request.message }}</p>
          <p class="simulated-banner">模拟沟通 · 不会发送真实邮件，也不会联系招聘方。</p>
          <div v-if="communicationCandidate" class="pick-card">
            <span>拟沟通时段</span>
            <strong>{{ candidateTime(communicationCandidate) }}</strong>
            <p class="sched-hint">招聘方接受后，工作流仍会要求你再次确认登记；当前没有写入任何日程。</p>
          </div>
          <label class="sched-check">
            <input v-model="commAck" type="checkbox" data-testid="planning-comm-ack" :disabled="busy" />
            <span>我已知悉这只是模拟改期沟通，系统不会发送真实邮件；我确认提交本次决定。</span>
          </label>
          <div class="action-row">
            <Button :disabled="busy || !commAck" data-testid="planning-comm-approve" @click="decideCommunication('approved')">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" /> 确认并记录模拟沟通
            </Button>
            <Button variant="outline" :disabled="busy || !commAck" data-testid="planning-comm-reject" @click="decideCommunication('rejected')">
              拒绝改期沟通
            </Button>
          </div>
        </section>

        <section v-else-if="stage === 'awaiting_input' && waitingType === 'recruiter_reply'" class="action-panel" data-testid="planning-reply-panel">
          <h4><MessageSquare :size="14" /> 模拟招聘方回复</h4>
          <p class="simulated-banner">仅用于推演：请手工选择招聘方的模拟回复。系统不会读取真实邮件，也不会发送或回复邮件。</p>
          <p v-if="run?.request?.message">{{ run.request.message }}</p>
          <p v-if="run?.simulated_communication" class="comm-content">{{ run.simulated_communication.content }}</p>
          <div v-if="communicationCandidate" class="pick-card">
            <span>已沟通时段</span>
            <strong>{{ candidateTime(communicationCandidate) }}</strong>
          </div>
          <fieldset class="reply-fieldset">
            <legend>模拟回复类型</legend>
            <label v-for="option in replyTypes" :key="option" class="reply-option">
              <input v-model="replyType" type="radio" name="planning-reply-type" :value="option" :disabled="busy" />
              <span>{{ REPLY_TYPE_LABELS[option] }}</span>
            </label>
          </fieldset>
          <div v-if="replyType === 'propose_new_time'" class="form-grid two">
            <div class="sched-field">
              <label class="sched-label" for="planning-reply-start">新时段开始（{{ timezone }}）</label>
              <input id="planning-reply-start" v-model="replyStart" type="datetime-local" class="sched-input" data-testid="planning-reply-start" :disabled="busy" />
            </div>
            <div class="sched-field">
              <label class="sched-label" for="planning-reply-end">新时段结束（{{ timezone }}）</label>
              <input id="planning-reply-end" v-model="replyEnd" type="datetime-local" class="sched-input" data-testid="planning-reply-end" :disabled="busy" />
            </div>
          </div>
          <label class="sched-check">
            <input v-model="replyConfirmed" type="checkbox" data-testid="planning-reply-confirm" :disabled="busy" />
            <span>我确认记录这条模拟的招聘方回复；它不会发送给任何人，也不代表真实邮件内容。</span>
          </label>
          <div class="action-row">
            <Button :disabled="busy || !replyConfirmed" data-testid="planning-reply-submit" @click="submitReply">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" /> 提交模拟回复
            </Button>
          </div>
        </section>

        <section v-else-if="stage === 'awaiting_input' && waitingType === 'registration_confirmation' && registrationInfo" class="action-panel" data-testid="planning-registration-panel">
          <h4><CalendarCheck :size="14" /> 确认登记真实日程</h4>
          <p v-if="registrationInfo.message">{{ registrationInfo.message }}</p>
          <div class="pick-card">
            <span>待登记日程</span>
            <strong>{{ registrationInfo.title }}</strong>
            <p>{{ formatInstant(registrationInfo.start, timezone) }} – {{ formatInstantTime(registrationInfo.end, timezone) }} · {{ formatDurationMinutes(registrationInfo.duration) }}</p>
            <p class="sched-hint">来源：{{ registrationSourceLabel(registrationInfo.source) }}；批准后才会登记为真实日程。</p>
          </div>
          <label class="sched-check">
            <input v-model="registrationAck" type="checkbox" data-testid="planning-registration-ack" :disabled="busy" />
            <span>我已核对上述时段与来源，确认提交本次登记决定（批准将登记为真实日程，拒绝则不写入）。</span>
          </label>
          <div class="action-row">
            <Button :disabled="busy || !registrationAck" data-testid="planning-registration-approve" @click="decideRegistration('approved')">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" /> 确认登记
            </Button>
            <Button variant="outline" :disabled="busy || !registrationAck" data-testid="planning-registration-reject" @click="decideRegistration('rejected')">
              拒绝登记
            </Button>
          </div>
        </section>

        <section v-else-if="stage === 'not_started'" class="action-panel" data-testid="planning-not-started-panel">
          <h4><ListTodo :size="14" /> 任务尚未开始</h4>
          <p>该规划任务还没有开始执行。启动后由工作流分析真实日程并停在第一个需要你决定的等待点。</p>
          <label class="sched-check">
            <input v-model="startAck" type="checkbox" data-testid="planning-start-ack" :disabled="busy" />
            <span>我明确确认启动该规划任务。</span>
          </label>
          <div class="action-row">
            <Button :disabled="busy || !startAck" data-testid="planning-start-submit" @click="startTask">
              <LoaderCircle v-if="busy" :size="14" class="sched-spin" /> 启动规划任务
            </Button>
          </div>
        </section>

        <section v-else-if="hasFinishedOutcome" class="outcome-panel" :class="`outcome-${run?.outcome ?? 'unknown'}`" data-testid="planning-outcome-panel">
          <h4>
            <CheckCircle2 v-if="run?.outcome === 'registered'" :size="15" />
            <CircleCheck v-else-if="run?.outcome === 'rejected'" :size="15" />
            <ShieldAlert v-else :size="15" />
            规划结果：{{ outcomeLabel(run?.outcome ?? null) || '已结束' }}
          </h4>
          <template v-if="run?.outcome === 'registered'">
            <p>工作流已完成登记。{{ run.schedule_written ? '目标时段已写入真实日程库。' : '业务登记记录已存在，但对应日程当前不在仓储中，可能已被手动移除。' }}</p>
            <p class="sched-hint">登记时间：{{ run.registered_at ? formatInstant(run.registered_at, timezone) : '未返回' }} · 已写入日程仓储：{{ run.schedule_written ? '是' : '否' }} · 已记录登记：{{ run.registration_recorded ? '是' : '否' }}</p>
            <div v-if="registeredItem" class="action-row">
              <Button variant="outline" size="sm" data-testid="planning-open-registered-item" :disabled="busy" @click="emit('open-item', registeredItem.item_id)">
                查看已登记日程 <ArrowRight :size="13" />
              </Button>
            </div>
            <p v-else-if="run.registered_item_id" class="sched-hint">已登记日程不在当前显示范围，切换到对应周即可查看。</p>
          </template>
          <p v-else-if="run?.outcome === 'manual_review'">该方案已转人工核对，请结合上方“转人工原因”和冲突说明处理；不会自动修改任何日程。</p>
          <p v-else-if="run?.outcome === 'rejected'">你已拒绝该方案，当前没有写入任何日程。</p>
          <p v-else-if="run?.outcome === 'invalid'">方案无效：{{ run.invalid_reason || '未提供原因' }}</p>
          <p v-if="run?.note" class="outcome-note">{{ run.note }}</p>
        </section>

        <p v-else-if="stage === 'awaiting_input'" class="sched-info">当前等待类型尚未在本页提供操作，请刷新任务查看最新状态。</p>

        <p v-if="localError || error" class="sched-error" role="alert" data-testid="planning-task-error">
          <CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ localError || error }}</span>
        </p>
      </div>

      <div class="sched-dialog-foot planning-foot">
        <Button
          variant="outline"
          size="sm"
          class="!text-[10.5px]"
          data-testid="planning-handoff"
          :disabled="busy"
          @click="emit('handoff')"
        >
          <Sparkles :size="12" /> 交给 AI 助手
        </Button>
        <span class="foot-spacer" />
        <Button variant="outline" size="sm" class="!text-[10.5px]" data-testid="planning-refresh" :disabled="busy" @click="emit('refresh')">
          <RefreshCw :size="12" :class="{ 'sched-spin': busy }" /> 刷新任务
        </Button>
        <Button variant="outline" :disabled="busy" @click="requestClose">关闭</Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.task-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 8px; }
.task-title { margin: 0; color: #242438; font-size: 16px; font-weight: 600; line-height: 1.45; letter-spacing: -0.012em; overflow-wrap: anywhere; }
.task-id { margin: 3px 0 0; color: #969ab0; font-size: 10px; overflow-wrap: anywhere; }
.task-badges { display: flex; flex-wrap: wrap; gap: 4px; }
.sched-chip { border: 1px solid transparent; }
.stage-awaiting_input { background: #fff1df; color: #8a5a12; }
.stage-interrupted { background: #fff1ef; color: #a1443d; }
.stage-finished { background: #e8f8ee; color: #226f47; }
.stage-not_started { background: #f1f2f7; color: #5f637a; }
.waiting-chip { background: #eef0ff; color: #454bb5; }
.neutral { background: #f3f4f9; color: #666b84; }
.kind-chip { margin-top: 4px; }
.summary-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 8px; }
.summary-item { min-width: 0; padding: 9px 11px; border: 1px solid #e9ebf4; border-radius: 10px; background: #fbfbfe; }
.summary-label { display: block; color: #8a8ea4; font-size: 10px; line-height: 1.5; }
.summary-item strong { display: block; margin-top: 2px; color: #353850; font-size: 11.5px; font-weight: 500; line-height: 1.6; }
.window-list { margin: 4px 0 0; padding-left: 15px; color: #555a76; font-size: 10.5px; line-height: 1.7; }
.note-panel { padding: 9px 11px; border: 1px solid #efdfc0; border-radius: 9px; background: #fff9ec; }
.note-panel h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #7b5c2e; font-size: 11.5px; font-weight: 600; }
.note-panel ul { margin: 5px 0 0; padding-left: 17px; color: #7b5c2e; font-size: 11px; line-height: 1.7; }
.candidate-section { display: grid; gap: 7px; padding: 10px 11px; border: 1px solid #e7e9f3; border-radius: 11px; background: #fcfcfe; }
.section-title { display: flex; align-items: center; gap: 5px; margin: 0; color: #34364f; font-size: 12px; font-weight: 600; }
.candidate-list { display: grid; gap: 5px; }
.candidate-row { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; padding: 7px 9px; border: 1px solid #e9ebf4; border-radius: 9px; background: #ffffff; color: #404460; font-size: 11.5px; line-height: 1.55; cursor: pointer; }
.candidate-row.is-selected { border-color: #aeb3f7; background: #f6f7ff; }
.candidate-row.is-chosen { box-shadow: inset 3px 0 0 #6366f1; }
.candidate-row input { width: 14px; height: 14px; margin: 0; accent-color: #6366f1; }
.candidate-rank { flex: 0 0 auto; color: #6a6f8a; font-size: 10.5px; font-weight: 600; }
.candidate-time { min-width: 0; flex: 1; overflow-wrap: anywhere; }
.selected-chip { background: #e8f8ee; color: #226f47; }
.candidate-static { display: grid; gap: 4px; margin: 0; padding-left: 17px; color: #555a76; font-size: 11px; line-height: 1.65; }
.candidate-static li.is-chosen { color: #3f4499; font-weight: 500; }
.action-panel { display: grid; gap: 8px; padding: 11px 12px; border: 1px solid #dfe3fb; border-radius: 11px; background: #f8f9ff; }
.action-panel h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #3a3e69; font-size: 12px; font-weight: 600; }
.action-panel > p { margin: 0; color: #606486; font-size: 11.5px; line-height: 1.7; }
.simulated-banner { padding: 6px 8px; border: 1px dashed #d7b879; border-radius: 7px; background: #fffbf1; color: #7b5c2e !important; font-size: 10.5px !important; line-height: 1.65 !important; }
.pick-card { display: grid; gap: 2px; padding: 8px 10px; border: 1px solid #e3e6f5; border-radius: 9px; background: #ffffff; }
.pick-card > span { color: #8a8ea4; font-size: 10px; line-height: 1.5; }
.pick-card strong { color: #34374f; font-size: 12px; font-weight: 600; line-height: 1.55; overflow-wrap: anywhere; }
.pick-card p { margin: 0; color: #565a78; font-size: 11px; line-height: 1.6; overflow-wrap: anywhere; }
.comm-content { padding: 8px 10px; border-left: 3px solid #b9bdf2; border-radius: 0 8px 8px 0; background: #ffffff; color: #4e537b; font-size: 11px; line-height: 1.7; white-space: pre-wrap; }
.reply-fieldset { display: flex; flex-wrap: wrap; gap: 5px 12px; margin: 0; padding: 0; border: 0; }
.reply-fieldset legend { margin-bottom: 4px; color: #5a5e78; font-size: 11px; font-weight: 500; }
.reply-option { display: inline-flex; align-items: center; gap: 5px; color: #414562; font-size: 11.5px; cursor: pointer; }
.reply-option input { width: 14px; height: 14px; margin: 0; accent-color: #6366f1; }
.form-grid { display: grid; gap: 9px; }
.form-grid.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.action-row { display: flex; flex-wrap: wrap; gap: 7px; }
.outcome-panel { display: grid; gap: 6px; padding: 11px 12px; border: 1px solid #cfe6d8; border-radius: 11px; background: #f4fbf6; }
.outcome-panel h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #276a49; font-size: 12.5px; font-weight: 600; }
.outcome-panel p { margin: 0; color: #3e5a4b; font-size: 11.5px; line-height: 1.7; overflow-wrap: anywhere; }
.outcome-panel code { padding: 1px 4px; border-radius: 4px; background: #ffffff; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10px; }
.outcome-panel.outcome-manual_review, .outcome-panel.outcome-invalid { border-color: #efdfc0; background: #fff9ec; }
.outcome-panel.outcome-manual_review h4, .outcome-panel.outcome-invalid h4 { color: #7b5c2e; }
.outcome-panel.outcome-rejected { border-color: #f0d5d2; background: #fff7f6; }
.outcome-panel.outcome-rejected h4 { color: #93463d; }
.outcome-note { padding-top: 4px; border-top: 1px solid rgba(39, 106, 73, 0.12); color: #5f7c6c !important; font-size: 10.5px !important; }
.planning-foot { align-items: center; }
.foot-spacer { flex: 1 1 auto; }
@media (max-width: 620px) {
  .summary-grid, .form-grid.two { grid-template-columns: 1fr; }
  .foot-spacer { display: none; }
}
</style>

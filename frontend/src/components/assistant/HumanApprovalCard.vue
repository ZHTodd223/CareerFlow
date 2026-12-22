<script setup lang="ts">
import { computed } from 'vue'
import { CheckCircle2, CircleAlert, ClipboardCheck, ShieldCheck, XCircle } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { formatClockTime } from '@/services/assistant'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { ApprovalBlock } from '@/types/assistant'

const props = withDefaults(defineProps<{
  block: ApprovalBlock
  collapseTechnical?: boolean
}>(), {
  collapseTechnical: false,
})

const emit = defineEmits<{
  decide: [decision: 'approved' | 'rejected']
  resume: []
}>()

const isExecuted = computed(
  () =>
    props.block.executionStatus === 'executed'
    && props.block.receiptValid === true
    && props.block.receiptChannel === 'simulated',
)

const isStateProblem = computed(() =>
  ['invalid', 'unknown', 'unavailable', 'missing'].includes(props.block.executionStatus ?? ''),
)

const statusMeta = computed(() => {
  if (props.block.executionStatus === 'invalid') return { label: '已失效', variant: 'rose' as const }
  if (isStateProblem.value) return { label: '状态待核实', variant: 'amber' as const }
  if (isExecuted.value) {
    return { label: IS_MOCK_ASSISTANT ? '已确认（演示）' : '已执行（模拟）', variant: 'teal' as const }
  }
  if (props.block.executionStatus === 'resumable' || props.block.executionStatus === 'approved_not_executed') {
    return { label: '已批准 · 未执行', variant: 'amber' as const }
  }
  if (props.block.status === 'pending') return { label: '待审批', variant: 'amber' as const }
  if (props.block.status === 'approved') {
    if (!props.block.executionStatus) {
      return { label: IS_MOCK_ASSISTANT ? '已确认（演示）' : '已批准', variant: 'teal' as const }
    }
    return { label: '已批准', variant: 'teal' as const }
  }
  return { label: '已拒绝', variant: 'rose' as const }
})

const resultTitle = computed(() => {
  switch (props.block.executionStatus) {
    case 'executed':
      return '模拟投递已执行（仅本地记录）'
    case 'rejected':
      return '已拒绝，未执行投递'
    case 'resumable':
      return '已批准，执行中断，可恢复'
    case 'approved_not_executed':
      return '已批准，但尚未执行'
    case 'awaiting_decision':
      return '等待审批决定'
    case 'invalid':
      return '审批已失效，未执行'
    case 'unknown':
      return '审批状态异常，无法确认执行结果'
    case 'unavailable':
      return '审批状态无法确认，请稍后刷新'
    case 'missing':
      return '审批任务不存在或不可用'
    default:
      break
  }
  if (props.block.status === 'approved') {
    return IS_MOCK_ASSISTANT ? '审批结果：已确认（演示）' : '审批结果：已批准（尚未确认执行）'
  }
  if (props.block.status === 'rejected') return '审批结果：已拒绝'
  return '审批尚未完成'
})

const canDecide = computed(() =>
  props.block.status === 'pending'
  && (!props.block.taskStage || props.block.taskStage === 'awaiting_approval')
  && (!props.block.executionStatus || props.block.executionStatus === 'awaiting_decision')
  && !props.block.staleReason
  && !props.block.checkpointError,
)

const displayResultNote = computed(() => {
  if (props.collapseTechnical && isExecuted.value) {
    return '已记录本地模拟投递回执。该结果仅表示本地模拟提交，不代表真实投递成功。'
  }
  return props.block.resultNote
})
</script>

<template>
  <section class="approval-card" aria-label="模拟投递人工审批">
    <div class="approval-card__header">
      <span class="approval-card__icon" aria-hidden="true">
        <ClipboardCheck :size="17" :stroke-width="1.8" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="approval-card__eyebrow">人工审批 · {{ IS_MOCK_ASSISTANT ? '演示操作' : '本地模拟' }}</p>
        <h3 class="approval-card__title">模拟投递申请</h3>
      </div>
      <Badge :variant="statusMeta.variant" class="shrink-0">{{ statusMeta.label }}</Badge>
    </div>

    <dl class="approval-card__details">
      <div>
        <dt>模拟投递岗位</dt>
        <dd>{{ block.jobTitle }}</dd>
      </div>
      <div>
        <dt>企业</dt>
        <dd>{{ block.company }}</dd>
      </div>
      <div>
        <dt>地点</dt>
        <dd>{{ block.location }}</dd>
      </div>
      <div>
        <dt>材料版本</dt>
        <dd>{{ block.materialVersion }}</dd>
      </div>
      <div v-if="block.approvalKey && !collapseTechnical">
        <dt>审批任务 ID</dt>
        <dd class="break-all">{{ block.approvalKey }}</dd>
      </div>
    </dl>

    <div class="approval-card__notice">
      <ShieldCheck :size="15" :stroke-width="1.9" aria-hidden="true" />
      <span>此操作不会向企业发送真实简历或邮件，仅记录本地模拟投递审批结果。</span>
    </div>

    <details v-if="collapseTechnical" class="approval-card__technical">
      <summary>技术详情 / 审计信息</summary>
      <dl>
        <div v-if="block.approvalKey"><dt>审批任务 ID</dt><dd>{{ block.approvalKey }}</dd></div>
        <div v-if="block.applicationId"><dt>投递记录 ID</dt><dd>{{ block.applicationId }}</dd></div>
        <div v-if="block.materialId"><dt>材料 ID</dt><dd>{{ block.materialId }}</dd></div>
        <div v-if="isExecuted"><dt>回执渠道</dt><dd>{{ block.receiptChannel }}</dd></div>
        <div v-if="block.receiptSubmittedAt"><dt>回执时间</dt><dd>{{ block.receiptSubmittedAt }}</dd></div>
        <div v-if="block.receiptMessage || block.resultNote"><dt>原始回执说明</dt><dd>{{ block.receiptMessage || block.resultNote }}</dd></div>
      </dl>
    </details>

    <p v-if="block.staleReason" class="approval-card__warning" role="alert">{{ block.staleReason }}</p>
    <p v-if="block.checkpointError" class="approval-card__warning" role="alert">检查点异常：{{ block.checkpointError }}</p>

    <div v-if="canDecide" class="approval-card__actions">
      <Button class="h-9 rounded-[9px] px-4 text-[12.5px]" @click="emit('decide', 'approved')">
        确认模拟投递
      </Button>
      <Button
        variant="outline"
        class="h-9 rounded-[9px] border-[#DDE0EE] bg-white px-4 text-[12.5px] text-[#555A72]"
        @click="emit('decide', 'rejected')"
      >
        拒绝投递
      </Button>
    </div>

    <div
      v-else-if="block.status !== 'pending' || block.resultNote"
      class="approval-card__result"
      :class="{ 'is-rejected': block.status === 'rejected', 'is-unverified': isStateProblem }"
      role="status"
    >
      <CheckCircle2 v-if="isExecuted" :size="16" :stroke-width="1.9" aria-hidden="true" />
      <XCircle v-else-if="block.status === 'rejected'" :size="16" :stroke-width="1.9" aria-hidden="true" />
      <CircleAlert v-else-if="isStateProblem" :size="16" :stroke-width="1.9" aria-hidden="true" />
      <ShieldCheck v-else :size="16" :stroke-width="1.9" aria-hidden="true" />
      <div class="min-w-0">
        <p class="approval-card__result-title">{{ resultTitle }}</p>
        <p class="approval-card__result-text">{{ displayResultNote }}</p>
        <p v-if="block.decidedAt" class="approval-card__result-time">记录时间：{{ formatClockTime(block.decidedAt) }} · 已完成审批，不可重复操作</p>
        <p v-if="isExecuted && !collapseTechnical" class="approval-card__result-time">业务回执：{{ block.receiptChannel }}<span v-if="block.receiptSubmittedAt"> · {{ block.receiptSubmittedAt }}</span></p>
        <Button v-if="block.canResume" size="sm" class="mt-2 h-8 rounded-[8px] px-3 text-[11.5px]" @click="emit('resume')">恢复执行</Button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.approval-card {
  padding: 15px 16px 14px;
  border: 1px solid #e3e5f1;
  border-radius: 12px;
  background: #ffffff;
}

.approval-card__header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.approval-card__icon {
  display: flex;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  background: #fff4e0;
  color: #8a5a12;
}

.approval-card__eyebrow {
  margin: 0;
  color: #62668d;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.4;
}

.approval-card__title {
  margin: 1px 0 0;
  color: #2d2f4c;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.01em;
}

.approval-card__details {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 11px 20px;
  margin: 13px 0 0;
  padding: 12px 13px;
  border: 1px solid #e8eaf3;
  border-radius: 9px;
  background: #fbfcfe;
}

.approval-card__details dt {
  margin: 0;
  color: #62668d;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.4;
}

.approval-card__details dd {
  margin: 4px 0 0;
  color: #343750;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.5;
}

.approval-card__notice {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin-top: 11px;
  color: #795b28;
  font-size: 11.5px;
  line-height: 1.6;
}

.approval-card__notice > svg {
  flex-shrink: 0;
  margin-top: 2px;
}

.approval-card__technical {
  margin-top: 10px;
  border: 1px solid #e4e7f1;
  border-radius: 8px;
  background: #fafbff;
  padding: 8px 10px;
  color: #62668d;
  font-size: 10.5px;
  line-height: 1.55;
}

.approval-card__technical summary {
  cursor: pointer;
  color: #656bb0;
  font-weight: 500;
}

.approval-card__technical dl {
  display: grid;
  gap: 5px;
  margin: 8px 0 0;
}

.approval-card__technical dl > div {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: 6px;
}

.approval-card__technical dt {
  margin: 0;
  color: #8a8ea4;
}

.approval-card__technical dd {
  margin: 0;
  color: #555a72;
  overflow-wrap: anywhere;
}

.approval-card__warning {
  margin: 10px 0 0;
  padding: 8px 10px;
  border: 1px solid #f0d8dc;
  border-radius: 8px;
  background: #fff7f8;
  color: #8b444d;
  font-size: 11.5px;
  line-height: 1.55;
}

.approval-card__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 13px;
}

.approval-card__result {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  margin-top: 12px;
  padding: 11px 12px;
  border: 1px solid #cdece5;
  border-radius: 9px;
  background: #f0fbf8;
  color: #356b60;
}

.approval-card__result.is-rejected {
  border-color: #f0d8dc;
  background: #fff7f8;
  color: #8b444d;
}

.approval-card__result.is-unverified {
  border-color: #eadcb9;
  background: #fffaf0;
  color: #7a5a1a;
}

.approval-card__result > svg {
  flex-shrink: 0;
  margin-top: 2px;
}

.approval-card__result-title {
  margin: 0;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}

.approval-card__result-text {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.65;
}

.approval-card__result-time {
  margin: 5px 0 0;
  color: #686c83;
  font-size: 10.5px;
  line-height: 1.5;
}

@media (max-width: 639px) {
  .approval-card {
    padding: 13px 13px 12px;
  }

  .approval-card__details {
    grid-template-columns: 1fr;
  }
}
</style>

<script setup lang="ts">
import { CheckCircle2, Info, ShieldCheck, XCircle } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { DATA_SCOPE_META, DATA_SCOPE_ORDER } from '@/data/assistant'
import { dataScopeIconMap } from '@/lib/icons'
import { formatClockTime } from '@/services/assistant'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { ApprovalCandidate } from '@/services/assistantApi'
import type { AuthorizationState, AuthorizationsByScope, DataScope } from '@/types/assistant'

const props = withDefaults(defineProps<{
  conversationTitle: string
  messageCount: number
  authorizations: AuthorizationsByScope
  approvalCandidates?: ApprovalCandidate[]
  approvalLoading?: boolean
  approvalError?: string | null
}>(), {
  approvalCandidates: () => [],
  approvalLoading: false,
  approvalError: null,
})

const emit = defineEmits<{
  allow: [scope: DataScope]
  deny: [scope: DataScope]
  revoke: [scope: DataScope]
  createApproval: [applicationId: string, materialId: string]
}>()

function statusMeta(authorization: AuthorizationState) {
  if (authorization.status === 'pending') return { label: '待确认', variant: 'amber' as const }
  if (authorization.status === 'authorized') return { label: '已允许', variant: 'teal' as const }
  if (authorization.status === 'denied') return { label: '已拒绝', variant: 'rose' as const }
  return { label: '未授权', variant: 'secondary' as const }
}
</script>

<template>
  <div class="context-panel">
    <header class="context-header">
      <span class="context-header__icon" aria-hidden="true">
        <ShieldCheck :size="18" :stroke-width="1.8" />
      </span>
      <div class="min-w-0">
        <h2 class="context-header__title">上下文与授权</h2>
        <p class="context-header__subtitle">每项数据单独管理，只用于当前对话。</p>
      </div>
    </header>

    <section class="context-summary" aria-label="当前上下文">
      <p class="context-summary__label">当前对话</p>
      <p class="context-summary__title">{{ conversationTitle }}</p>
      <p class="context-summary__meta">{{ messageCount }} 条消息 · {{ IS_MOCK_ASSISTANT ? '演示模式' : '真实模式' }}</p>
    </section>

    <p class="context-rule">
      <Info :size="14" :stroke-width="1.8" aria-hidden="true" />
      <span>新建对话不会继承这里的授权；撤销只停止后续读取，不会删除已展示的历史结果。</span>
    </p>

    <div class="scope-list">
      <section
        v-for="scope in DATA_SCOPE_ORDER"
        :key="scope"
        class="scope-row"
        :class="`is-${authorizations[scope].status}`"
        :aria-label="`${DATA_SCOPE_META[scope].label}授权管理`"
      >
        <div class="scope-row__top">
          <span class="scope-row__icon" aria-hidden="true">
            <component :is="dataScopeIconMap[scope]" :size="16" :stroke-width="1.8" />
          </span>
          <div class="min-w-0 flex-1">
            <h3 class="scope-row__title">{{ DATA_SCOPE_META[scope].label }}</h3>
            <p class="scope-row__description">{{ DATA_SCOPE_META[scope].description }}</p>
          </div>
          <Badge :variant="statusMeta(authorizations[scope]).variant" class="shrink-0">
            {{ statusMeta(authorizations[scope]).label }}
          </Badge>
        </div>

        <p class="scope-row__detail"><span>用途</span>{{ authorizations[scope].purpose }}</p>
        <p class="scope-row__detail"><span>范围</span>{{ authorizations[scope].scopeNote }}</p>

        <div class="scope-row__actions">
          <template v-if="authorizations[scope].status === 'pending'">
            <Button size="sm" class="h-8 rounded-[8px] px-3.5 text-[11.5px]" @click="emit('allow', scope)">允许读取</Button>
            <Button variant="outline" size="sm" class="h-8 rounded-[8px] px-3.5 text-[11.5px]" @click="emit('deny', scope)">拒绝</Button>
          </template>

          <template v-else-if="authorizations[scope].status === 'authorized'">
            <span class="scope-status is-authorized">
              <CheckCircle2 :size="13" :stroke-width="1.9" aria-hidden="true" />
              <span>已于 {{ authorizations[scope].decidedAt ? formatClockTime(authorizations[scope].decidedAt!) : '刚才' }} 允许本次对话读取</span>
            </span>
            <Button variant="ghost" size="sm" class="h-8 rounded-[8px] px-2.5 text-[11.5px] text-[#686C83]" @click="emit('revoke', scope)">撤销后续授权</Button>
          </template>

          <template v-else-if="authorizations[scope].status === 'denied'">
            <span class="scope-status is-denied">
              <XCircle :size="13" :stroke-width="1.9" aria-hidden="true" />
              <span>已拒绝，不会读取对应数据</span>
            </span>
            <Button variant="outline" size="sm" class="h-8 rounded-[8px] px-3 text-[11.5px]" @click="emit('allow', scope)">重新允许</Button>
          </template>

          <template v-else>
            <span class="scope-status">尚未授权。仅在需要时申请，或在这里手动允许。</span>
            <Button variant="outline" size="sm" class="h-8 rounded-[8px] px-3 text-[11.5px]" @click="emit('allow', scope)">允许读取</Button>
          </template>
        </div>
      </section>
    </div>

    <section v-if="!IS_MOCK_ASSISTANT" class="approval-launcher" aria-label="模拟投递审批">
      <h3 class="approval-launcher__title">模拟投递审批</h3>
      <p class="approval-launcher__hint">Agent 不会自动创建或批准投递。只有你在这里明确点击后，后端才会绑定已确认材料版本并启动真实审批工作流；不会向企业发送真实简历或邮件。</p>
      <p v-if="approvalLoading" class="approval-launcher__state">正在读取草稿投递与已确认材料…</p>
      <p v-else-if="approvalError" class="approval-launcher__state is-error" role="alert">{{ approvalError }}</p>
      <p v-else-if="!approvalCandidates.length" class="approval-launcher__state">暂无同时具备草稿投递和已确认材料的记录。</p>
      <div v-else class="approval-launcher__list">
        <article v-for="candidate in approvalCandidates" :key="candidate.applicationId" class="approval-candidate">
          <p class="approval-candidate__title">{{ candidate.jobTitle }}</p>
          <p class="approval-candidate__meta">{{ candidate.company }}<span v-if="candidate.location"> · {{ candidate.location }}</span></p>
          <div class="approval-candidate__materials">
            <Button
              v-for="material in candidate.materials"
              :key="material.materialId"
              size="sm"
              class="h-8 rounded-[8px] px-3 text-[11.5px]"
              :disabled="approvalLoading"
              @click="emit('createApproval', candidate.applicationId, material.materialId)"
            >
              发起审批 · {{ material.materialTypeLabel }} v{{ material.version }}
            </Button>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.context-panel {
  height: 100%;
  padding: 20px 18px 20px;
  overflow-y: auto;
  background: #fbfcfe;
  scrollbar-width: thin;
  scrollbar-color: #dcdfec transparent;
}

.context-header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-right: 26px;
}

.context-header__icon {
  display: flex;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: #eef0ff;
  color: #565acc;
}

.context-header__title {
  margin: 0;
  color: #242438;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.015em;
}

.context-header__subtitle {
  margin: 2px 0 0;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.5;
}

.context-summary {
  margin-top: 14px;
  padding: 9px 11px;
  border: 1px solid #e5e8f2;
  border-radius: 10px;
  background: #ffffff;
}

.context-summary__label {
  margin: 0;
  color: #686c83;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.4;
}

.context-summary__title {
  margin: 4px 0 0;
  overflow-wrap: anywhere;
  color: #30324c;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.5;
}

.context-summary__meta {
  margin: 3px 0 0;
  color: #686c83;
  font-size: 11px;
  line-height: 1.45;
}

.context-rule {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 10px 0 0;
  color: #686c83;
  font-size: 11px;
  line-height: 1.55;
}

.context-rule > svg {
  flex-shrink: 0;
  margin-top: 2px;
}

.scope-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 10px;
}

.scope-row {
  padding: 10px 11px 9px;
  border: 1px solid #e5e7f1;
  border-radius: 11px;
  background: #ffffff;
}

.scope-row.is-pending {
  border-color: #efdfbe;
}

.scope-row.is-authorized {
  border-color: #d5ebe5;
}

.scope-row.is-denied {
  border-color: #efd9dc;
}

.scope-row__top {
  display: flex;
  align-items: center;
  gap: 9px;
}

.scope-row__icon {
  display: flex;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: #f0f2fb;
  color: #5c6190;
}

.scope-row__title {
  margin: 0;
  color: #30324c;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
}

.scope-row__description {
  margin: 2px 0 0;
  color: #686c83;
  font-size: 10.5px;
  line-height: 1.45;
}

.scope-row__detail {
  margin: 6px 0 0;
  color: #545873;
  font-size: 10.5px;
  line-height: 1.5;
}

.scope-row__detail > span {
  display: inline-block;
  min-width: 30px;
  margin-right: 5px;
  color: #62668d;
  font-weight: 500;
}

.scope-row__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  margin-top: 7px;
}

.scope-status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: 1;
  min-width: 120px;
  color: #686c83;
  font-size: 10.5px;
  line-height: 1.45;
}

.scope-status.is-authorized {
  color: #356b60;
}

.scope-status.is-denied {
  color: #8b444d;
}

.approval-launcher {
  margin-top: 14px;
  padding: 12px;
  border: 1px solid #e5e7f1;
  border-radius: 11px;
  background: #ffffff;
}
.approval-launcher__title { margin: 0; color: #30324c; font-size: 12.5px; font-weight: 600; }
.approval-launcher__hint { margin: 5px 0 0; color: #686c83; font-size: 10.5px; line-height: 1.6; }
.approval-launcher__state { margin: 8px 0 0; color: #62668d; font-size: 11px; line-height: 1.55; }
.approval-launcher__state.is-error { color: #8b444d; }
.approval-launcher__list { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }
.approval-candidate { padding: 9px 10px; border: 1px solid #e8eaf3; border-radius: 9px; background: #fbfcfe; }
.approval-candidate__title { margin: 0; color: #30324c; font-size: 12px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.approval-candidate__meta { margin: 2px 0 0; color: #686c83; font-size: 10.5px; line-height: 1.5; }
.approval-candidate__materials { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 7px; }
</style>

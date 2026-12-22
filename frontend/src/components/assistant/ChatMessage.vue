<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Check, CircleAlert, Copy, LoaderCircle, RotateCcw, Sparkles, Square } from 'lucide-vue-next'
import { copyText } from '@/lib/clipboard'
import { formatMessageAsText, formatClockTime } from '@/services/assistant'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { AuthorizationsByScope, ChatMessage, DataScope, TextBlock } from '@/types/assistant'
import AuthorizationCard from './AuthorizationCard.vue'
import HumanApprovalCard from './HumanApprovalCard.vue'
import GenericResultCard from './GenericResultCard.vue'
import JobMatchResultCard from './JobMatchResultCard.vue'
import MarkdownContent from './MarkdownContent.vue'
import MaterialDraftResultCard from './MaterialDraftResultCard.vue'
import ScheduleConflictResultCard from './ScheduleConflictResultCard.vue'
import ToolExecutionCard from './ToolExecutionCard.vue'

const props = defineProps<{
  message: ChatMessage
  authorizations: AuthorizationsByScope
}>()

const emit = defineEmits<{
  retry: [messageId: string]
  authorizationDecision: [scope: DataScope, decision: 'allow' | 'deny']
  approvalDecision: [messageId: string, blockId: string, decision: 'approved' | 'rejected']
  approvalResume: [messageId: string, blockId: string]
}>()

const copyState = ref<'idle' | 'copied' | 'failed'>('idle')
let copyTimer: number | undefined

const isAssistant = computed(() => props.message.role === 'assistant')
const clockTime = computed(() => formatClockTime(props.message.createdAt))
const userText = computed(() => props.message.blocks
  .filter((block): block is TextBlock => block.type === 'text')
  .map((block) => block.content)
  .join('\n'))

const canCopy = computed(() => !isAssistant.value || (props.message.status !== 'generating' && props.message.status !== 'failed'))

/** 等待用户授权时并没有在调用模型：不能显示“正在调用”。 */
const isAwaitingUserAuthorization = computed(() => {
  if (props.message.status !== 'generating') return false
  return props.message.blocks.some(
    (block) => block.type === 'authorization' && props.authorizations[block.scope]?.status === 'pending',
  )
})

async function copyMessage() {
  const text = isAssistant.value ? formatMessageAsText(props.message, props.authorizations) : userText.value
  if (!text) return
  const copied = await copyText(text)
  copyState.value = copied ? 'copied' : 'failed'
  if (copyTimer !== undefined) window.clearTimeout(copyTimer)
  copyTimer = window.setTimeout(() => {
    copyState.value = 'idle'
  }, 1800)
}

onBeforeUnmount(() => {
  if (copyTimer !== undefined) window.clearTimeout(copyTimer)
})
</script>

<template>
  <article v-if="!isAssistant" class="message message--user" aria-label="用户消息">
    <div class="user-bubble">{{ userText }}</div>
    <button type="button" class="message-action message-action--user" :aria-label="copyState === 'copied' ? '已复制消息' : '复制消息'" @click="copyMessage">
      <Check v-if="copyState === 'copied'" :size="12" :stroke-width="2" aria-hidden="true" />
      <Copy v-else :size="12" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ copyState === 'copied' ? '已复制' : copyState === 'failed' ? '复制失败' : '复制' }}</span>
    </button>
  </article>

  <article v-else class="message message--assistant" :aria-label="IS_MOCK_ASSISTANT ? 'OfferPilot 演示回复' : 'OfferPilot 真实 Agent 回复'" :aria-busy="message.status === 'generating'">
    <span class="assistant-avatar" aria-hidden="true">
      <Sparkles :size="14" :stroke-width="1.9" />
    </span>
    <div class="assistant-message__content">
      <header class="assistant-message__header">
        <span class="assistant-message__name">OfferPilot</span>
        <span class="assistant-message__tag">{{ IS_MOCK_ASSISTANT ? '演示回复' : '真实 Agent' }}</span>
        <time class="assistant-message__time" :datetime="message.createdAt">{{ clockTime }}</time>
      </header>

      <div class="assistant-blocks">
        <template v-for="block in message.blocks" :key="block.id">
          <MarkdownContent v-if="block.type === 'text'" :content="block.content" />
          <ToolExecutionCard
            v-else-if="block.type === 'tool'"
            :block="block"
            :authorization-status="block.status === 'denied' && block.scope ? authorizations[block.scope]?.status : block.authorizationState"
          />
          <AuthorizationCard v-else-if="block.type === 'authorization'" :authorization="authorizations[block.scope]" @decide="(decision) => emit('authorizationDecision', block.scope, decision)" />
          <HumanApprovalCard v-else-if="block.type === 'approval'" :block="block" @decide="(decision) => emit('approvalDecision', message.id, block.id, decision)" @resume="emit('approvalResume', message.id, block.id)" />
          <JobMatchResultCard v-else-if="block.type === 'job_matches'" :block="block" />
          <ScheduleConflictResultCard v-else-if="block.type === 'schedule_conflicts'" :block="block" />
          <MaterialDraftResultCard v-else-if="block.type === 'material_draft'" :block="block" />
          <GenericResultCard v-else-if="block.type === 'structured_result'" :block="block" />
        </template>
      </div>

      <div v-if="message.status === 'generating'" class="message-progress" role="status">
        <LoaderCircle :size="13" :stroke-width="2" class="animate-spin" aria-hidden="true" />
        <span>{{ isAwaitingUserAuthorization ? '等待你的授权后继续（当前未调用模型）' : IS_MOCK_ASSISTANT ? '正在生成演示回复…' : '正在调用真实模型与工具…' }}</span>
      </div>

      <div v-else-if="message.status === 'failed'" class="message-notice is-failed" role="alert">
        <CircleAlert :size="16" :stroke-width="1.9" aria-hidden="true" />
        <div class="min-w-0 flex-1">
          <p class="message-notice__title">生成失败</p>
          <p class="message-notice__text">{{ message.errorMessage || (IS_MOCK_ASSISTANT ? '演示回复生成失败，未产生业务结果。' : '真实 Agent 未返回完整回复，请重试。') }}</p>
        </div>
        <button type="button" class="message-retry" @click="emit('retry', message.id)">
          <RotateCcw :size="13" :stroke-width="1.9" aria-hidden="true" />
          <span>重试</span>
        </button>
      </div>

      <div v-else-if="message.status === 'cancelled'" class="message-notice" role="status">
        <Square :size="13" :stroke-width="1.9" aria-hidden="true" />
        <div class="min-w-0 flex-1">
          <p class="message-notice__title">已请求停止，本轮不再继续生成</p>
          <p class="message-notice__text">停止是协作式的：当前模型或工具调用可能稍后才返回。本轮不会继续产出新结果，已完成的业务操作也不会撤回；待上一轮完全退出后可重新生成或继续提问。</p>
        </div>
        <button type="button" class="message-retry" @click="emit('retry', message.id)">
          <RotateCcw :size="13" :stroke-width="1.9" aria-hidden="true" />
          <span>重新生成</span>
        </button>
      </div>

      <button
        v-if="canCopy"
        type="button"
        class="message-action"
        :aria-label="copyState === 'copied' ? '已复制回复' : '复制回复'"
        @click="copyMessage"
      >
        <Check v-if="copyState === 'copied'" :size="12" :stroke-width="2" aria-hidden="true" />
        <Copy v-else :size="12" :stroke-width="1.8" aria-hidden="true" />
        <span>{{ copyState === 'copied' ? '已复制' : copyState === 'failed' ? '复制失败' : '复制回复' }}</span>
      </button>
    </div>
  </article>
</template>

<style scoped>
.message {
  min-width: 0;
}

.message--user {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}

.user-bubble {
  max-width: min(78%, 620px);
  padding: 10px 14px;
  border: 1px solid #e1e4ff;
  border-radius: 14px 14px 4px 14px;
  background: #eef0ff;
  color: #2f314d;
  font-size: 13.5px;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.message--assistant {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.assistant-avatar {
  display: flex;
  width: 27px;
  height: 27px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  margin-top: 2px;
  border: 1px solid #e0e3fb;
  border-radius: 8px;
  background: #eef0ff;
  color: #5b60d3;
}

.assistant-message__content {
  min-width: 0;
  flex: 1;
}

.assistant-message__header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  margin-bottom: 8px;
  line-height: 1.2;
}

.assistant-message__name {
  color: #2f3149;
  font-size: 12.5px;
  font-weight: 600;
}

.assistant-message__tag {
  padding: 2px 5px;
  border-radius: 4px;
  background: #f1f2fa;
  color: #62668d;
  font-size: 10px;
  font-weight: 500;
  line-height: 1.2;
}

.assistant-message__time {
  color: #686c83;
  font-size: 10.5px;
  font-variant-numeric: tabular-nums;
}

.assistant-blocks {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.message-progress {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  color: #62668d;
  font-size: 11.5px;
  line-height: 1.5;
}

.message-notice {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 11px;
  padding: 10px 11px;
  border: 1px solid #e3e5f0;
  border-radius: 10px;
  background: #f8f9fc;
  color: #5c607b;
  font-size: 11.5px;
  line-height: 1.55;
}

.message-notice > svg {
  flex-shrink: 0;
  margin-top: 2px;
}

.message-notice.is-failed {
  border-color: #f0d7db;
  background: #fff7f8;
  color: #8b444d;
}

.message-notice__title {
  margin: 0;
  color: inherit;
  font-size: 12px;
  font-weight: 600;
}

.message-notice__text {
  margin: 2px 0 0;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.6;
}

.message-notice.is-failed .message-notice__text {
  color: #7b4b53;
}

.message-retry {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 5px;
  align-self: center;
  padding: 5px 8px;
  border: 1px solid #d9dcef;
  border-radius: 7px;
  background: #ffffff;
  color: #4f54c8;
  font-family: inherit;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.2;
  outline: none;
}

.message-retry:hover {
  border-color: #bbc0ee;
  background: #f9f9ff;
}

.message-retry:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.message-action {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 8px;
  padding: 3px 6px;
  border-radius: 6px;
  background: transparent;
  color: #686c83;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.4;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.message-action:hover {
  background: #f2f3fb;
  color: #4f54c8;
}

.message-action:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.message-action--user {
  margin-top: 0;
}

@media (hover: hover) and (pointer: fine) {
  .message-action--user {
    opacity: 0.56;
  }

  .message--user:hover .message-action--user,
  .message-action--user:focus-visible {
    opacity: 1;
  }
}

@media (max-width: 639px) {
  .user-bubble {
    max-width: 88%;
  }

  .message-notice {
    flex-wrap: wrap;
  }

  .message-retry {
    margin-left: 24px;
    align-self: flex-start;
  }
}

@media (prefers-reduced-motion: reduce) {
  .message-action {
    transition: none;
  }
}
</style>

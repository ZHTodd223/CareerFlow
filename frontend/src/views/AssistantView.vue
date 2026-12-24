<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { ArrowDown, CircleAlert, FlaskConical, LoaderCircle, PanelLeftOpen, RotateCcw, ShieldCheck } from 'lucide-vue-next'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { takePendingAssistantContext, takePendingAssistantPrompt } from '@/composables/useAssistantHandoff'
import { useAssistantSession } from '@/composables/useAssistantSession'
import { useClock } from '@/composables/useClock'
import { ASSISTANT_MODE_LABEL, IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import { DATA_SCOPE_ORDER } from '@/data/assistant'
import type { DataScope } from '@/types/assistant'
import ChatComposer from '@/components/assistant/ChatComposer.vue'
import ChatMessage from '@/components/assistant/ChatMessage.vue'
import ChatWelcome from '@/components/assistant/ChatWelcome.vue'
import ContextAuthorizationPanel from '@/components/assistant/ContextAuthorizationPanel.vue'
import HistoryPanel from '@/components/assistant/HistoryPanel.vue'

const HISTORY_COLLAPSED_KEY = 'offerpilot.assistant.historyCollapsed'

const { now } = useClock()
const {
  state,
  activeConversation,
  isGenerating,
  isAwaitingAuthorization,
  activeAuthorizedCount,
  isInitializing,
  isOpeningConversation,
  canRetryOpen,
  loadError,
  actionError,
  retryInitialization,
  approvalCandidates,
  approvalLoading,
  approvalError,
  loadApprovalCandidates,
  createApproval,
  selectConversation,
  openConversation,
  createNewConversation,
  renameConversation,
  deleteConversation,
  sendPrompt,
  retryMessage,
  cancelGeneration,
  setScopeAuthorization,
  revokeScope,
  resolveApproval,
  resumeApprovalTask,
} = useAssistantSession()
const scopeCount = DATA_SCOPE_ORDER.length

const handoffContext = takePendingAssistantContext()
const handoffPrompt = handoffContext?.prompt ?? takePendingAssistantPrompt()
const draft = ref('')
if (handoffPrompt) draft.value = handoffPrompt

// 一次性消费交接上下文：只打开交接指定的目标会话一次；Mock 模式仅填充提示词。
if (handoffContext?.sessionId && !IS_MOCK_ASSISTANT) {
  const failurePrefix = handoffContext.applicationId ? '无法打开投递绑定的会话' : '无法打开岗位分析会话'
  void openConversation(handoffContext.sessionId, failurePrefix)
}

const composerRef = ref<InstanceType<typeof ChatComposer> | null>(null)
const scrollRef = ref<HTMLDivElement | null>(null)
const autoFollow = ref(true)
const showScrollToBottom = ref(false)
const historyDrawerOpen = ref(false)
const contextOpen = ref(false)
const historyCollapsed = ref(false)

try {
  if (typeof window !== 'undefined') historyCollapsed.value = window.localStorage.getItem(HISTORY_COLLAPSED_KEY) === 'true'
} catch {
  historyCollapsed.value = false
}

function scrollToBottom(smooth = false) {
  const el = scrollRef.value
  if (!el) return
  if (smooth) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  else el.scrollTop = el.scrollHeight
  autoFollow.value = true
  showScrollToBottom.value = false
}

function updateScrollToBottomVisibility() {
  const el = scrollRef.value
  if (!el) return
  showScrollToBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight > 160
}

function handleScroll() {
  const el = scrollRef.value
  if (!el) return
  const distance = el.scrollHeight - el.scrollTop - el.clientHeight
  autoFollow.value = distance <= 72
  updateScrollToBottomVisibility()
}

function toggleHistoryCollapse() {
  historyCollapsed.value = !historyCollapsed.value
  try {
    window.localStorage.setItem(HISTORY_COLLAPSED_KEY, String(historyCollapsed.value))
  } catch {
    // UI preference only; chat content is never stored.
  }
}

function handleSelectConversation(id: string) {
  if (!selectConversation(id)) return
  draft.value = ''
  historyDrawerOpen.value = false
  autoFollow.value = true
  void nextTick(() => scrollToBottom(false))
}

function handleCreateConversation() {
  createNewConversation()
  draft.value = ''
  historyDrawerOpen.value = false
  autoFollow.value = true
  void nextTick(() => scrollToBottom(false))
}

function handleRenameConversation(id: string, title: string) {
  renameConversation(id, title)
}

function handleDeleteConversation(id: string) {
  deleteConversation(id)
  autoFollow.value = true
  void nextTick(() => scrollToBottom(false))
}

function handleSend(prompt: string) {
  if (!sendPrompt(prompt)) return
  draft.value = ''
  autoFollow.value = true
  void nextTick(() => scrollToBottom(false))
}

function handlePickQuickTask(prompt: string) {
  draft.value = prompt
  void nextTick(() => composerRef.value?.focus())
}

function handleStop() {
  cancelGeneration()
}

function handleRetry(messageId: string) {
  if (!retryMessage(messageId)) return
  autoFollow.value = true
  void nextTick(() => scrollToBottom(false))
}

function handleAuthorizationDecision(scope: DataScope, decision: 'allow' | 'deny') {
  autoFollow.value = true
  setScopeAuthorization(scope, decision)
  void nextTick(() => scrollToBottom(false))
}

function handleApprovalDecision(messageId: string, blockId: string, decision: 'approved' | 'rejected') {
  resolveApproval(messageId, blockId, decision)
}

function handleApprovalResume(messageId: string, blockId: string) {
  resumeApprovalTask(messageId, blockId)
}

function openContext() {
  contextOpen.value = true
  void loadApprovalCandidates()
}

async function handleCreateApproval(applicationId: string, materialId: string) {
  const created = await createApproval(applicationId, materialId)
  if (!created) return
  contextOpen.value = false
  autoFollow.value = true
  await nextTick()
  scrollToBottom(false)
}

function handleContextAllow(scope: DataScope) {
  autoFollow.value = true
  setScopeAuthorization(scope, 'allow')
  void nextTick(() => scrollToBottom(false))
}

function handleContextDeny(scope: DataScope) {
  autoFollow.value = true
  setScopeAuthorization(scope, 'deny')
  void nextTick(() => scrollToBottom(false))
}

function handleContextRevoke(scope: DataScope) {
  revokeScope(scope)
}

watch(
  () => state.activeConversationId,
  async (_, previousId) => {
    // 删除当前会话也可能自动选中下一条。首次打开或重试成功时保留交接草稿。
    if (previousId) draft.value = ''
    autoFollow.value = true
    await nextTick()
    scrollToBottom(false)
  },
)

watch(
  () => activeConversation.value?.messages,
  () => {
    if (autoFollow.value) {
      void nextTick(() => {
        if (autoFollow.value) scrollToBottom(false)
      })
    } else {
      void nextTick(updateScrollToBottomVisibility)
    }
  },
  { deep: true, flush: 'post' },
)

onMounted(async () => {
  await nextTick()
  scrollToBottom(false)
  if (handoffPrompt) composerRef.value?.focus()
})
</script>

<template>
  <div class="assistant-page">
    <aside class="history-column" :class="{ 'is-collapsed': historyCollapsed }" aria-label="历史对话栏">
      <HistoryPanel
        :conversations="state.conversations"
        :active-conversation-id="state.activeConversationId"
        :now="now"
        :collapsed="historyCollapsed"
        :loading="isInitializing"
        @select="handleSelectConversation"
        @create="handleCreateConversation"
        @rename="handleRenameConversation"
        @remove="handleDeleteConversation"
        @toggle-collapse="toggleHistoryCollapse"
      />
    </aside>

    <section class="assistant-stage" aria-label="AI 助手对话">
      <header class="chat-topbar">
        <div class="chat-topbar__inner">
          <div class="chat-topbar__left">
            <button type="button" class="chat-topbar__history" aria-label="打开历史对话" @click="historyDrawerOpen = true">
              <PanelLeftOpen :size="17" :stroke-width="1.8" aria-hidden="true" />
            </button>
            <h2 class="chat-topbar__title">{{ activeConversation?.title ?? '新对话' }}</h2>
          </div>
          <div class="chat-topbar__right">
            <span v-if="IS_MOCK_ASSISTANT" class="demo-badge">
              <FlaskConical :size="12" :stroke-width="1.8" aria-hidden="true" />
              <span>{{ ASSISTANT_MODE_LABEL }}</span>
            </span>
            <button
              type="button"
              class="chat-topbar__auth"
              :aria-label="`打开上下文与授权，已授权 ${activeAuthorizedCount} / ${scopeCount} 项`"
              @click="openContext"
            >
              <ShieldCheck :size="13" :stroke-width="1.8" aria-hidden="true" />
              <span>授权</span>
            </button>
          </div>
        </div>
      </header>

      <div class="chat-body">
        <div ref="scrollRef" class="chat-scroll" @scroll.passive="handleScroll">
          <div v-if="loadError" class="assistant-banner is-error" role="alert">
            <CircleAlert :size="15" :stroke-width="1.9" aria-hidden="true" />
            <div class="min-w-0 flex-1">
              <p class="assistant-banner__title">无法加载会话</p>
              <p class="assistant-banner__text">{{ loadError }}</p>
            </div>
            <button type="button" class="assistant-banner__action" @click="retryInitialization">
              <RotateCcw :size="12" :stroke-width="1.9" aria-hidden="true" />
              <span>重试</span>
            </button>
          </div>
          <div v-else-if="actionError || canRetryOpen" class="assistant-banner is-warning" role="alert">
            <CircleAlert :size="15" :stroke-width="1.9" aria-hidden="true" />
            <div class="min-w-0 flex-1">
              <p class="assistant-banner__title">请求未完成</p>
              <p class="assistant-banner__text">{{ actionError || '目标会话尚未打开，请重试。' }}</p>
            </div>
            <button v-if="canRetryOpen" type="button" class="assistant-banner__action" @click="retryInitialization">
              <RotateCcw :size="12" :stroke-width="1.9" aria-hidden="true" />
              <span>重试</span>
            </button>
          </div>
          <div v-if="(isInitializing || isOpeningConversation) && !activeConversation" class="assistant-loading" role="status">
            <LoaderCircle :size="18" :stroke-width="1.9" class="animate-spin" aria-hidden="true" />
            <span>{{ isOpeningConversation ? '正在打开目标会话…' : '正在加载历史会话…' }}</span>
          </div>
          <div v-else-if="!activeConversation && !loadError && !actionError && !canRetryOpen" class="assistant-loading" role="status">
            <span>暂无可用会话，请点击“新建对话”。</span>
          </div>
          <div v-else-if="activeConversation && activeConversation.messages.length === 0" class="chat-welcome-wrap">
            <ChatWelcome @pick="handlePickQuickTask" />
          </div>
          <div v-else-if="activeConversation" class="chat-messages" role="log" aria-label="对话消息">
            <ChatMessage
              v-for="message in activeConversation.messages"
              :key="message.id"
              :message="message"
              :authorizations="activeConversation.authorizations"
              @retry="handleRetry"
              @authorization-decision="handleAuthorizationDecision"
              @approval-decision="handleApprovalDecision"
              @approval-resume="handleApprovalResume"
            />
          </div>
        </div>

        <Transition name="scroll-button">
          <button
            v-if="showScrollToBottom"
            type="button"
            class="scroll-bottom"
            aria-label="回到底部"
            title="回到底部"
            @click="scrollToBottom(true)"
          >
            <ArrowDown :size="16" :stroke-width="1.9" aria-hidden="true" />
          </button>
        </Transition>
      </div>

      <ChatComposer
        ref="composerRef"
        v-model="draft"
        :send-disabled="!activeConversation || isOpeningConversation || canRetryOpen"
        :is-generating="isGenerating"
        :is-awaiting-authorization="isAwaitingAuthorization"
        :authorized-count="activeAuthorizedCount"
        @send="handleSend"
        @stop="handleStop"
        @open-context="openContext"
      />
    </section>

    <Sheet :open="historyDrawerOpen" @update:open="historyDrawerOpen = $event">
      <SheetContent side="left" close-label="关闭历史对话" class="history-sheet w-[324px] max-w-[90vw] border-r border-[#e7e9f2] bg-[#fafbfd] p-0">
        <SheetTitle class="sr-only">历史对话</SheetTitle>
        <SheetDescription class="sr-only">搜索、切换、重命名或删除历史对话。</SheetDescription>
        <HistoryPanel
          :conversations="state.conversations"
          :active-conversation-id="state.activeConversationId"
          :now="now"
          :mobile="true"
          :loading="isInitializing"
          @select="handleSelectConversation"
          @create="handleCreateConversation"
          @rename="handleRenameConversation"
          @remove="handleDeleteConversation"
        />
      </SheetContent>
    </Sheet>

    <Sheet :open="contextOpen" @update:open="contextOpen = $event">
      <SheetContent side="right" close-label="关闭上下文与授权" class="context-sheet w-[392px] max-w-[92vw] border-l border-[#e7e9f2] bg-[#fbfcfe] p-0">
        <SheetTitle class="sr-only">上下文与授权</SheetTitle>
        <SheetDescription class="sr-only">查看当前对话上下文，并分别管理每项数据的授权。</SheetDescription>
        <ContextAuthorizationPanel
          v-if="activeConversation"
          :conversation-title="activeConversation.title"
          :message-count="activeConversation.messages.length"
          :authorizations="activeConversation.authorizations"
          :approval-candidates="approvalCandidates"
          :approval-loading="approvalLoading"
          :approval-error="approvalError"
          @allow="handleContextAllow"
          @deny="handleContextDeny"
          @revoke="handleContextRevoke"
          @create-approval="handleCreateApproval"
        />
      </SheetContent>
    </Sheet>
  </div>
</template>

<style scoped>
.assistant-page {
  display: flex;
  width: 100%;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
  background: #ffffff;
}

.history-column {
  width: 252px;
  min-height: 0;
  flex: 0 0 auto;
  overflow: hidden;
  border-right: 1px solid #e7e9f2;
  background: #fafbfd;
  transition: width 200ms cubic-bezier(0.22, 0.8, 0.36, 1);
}

.history-column.is-collapsed {
  width: 56px;
}

.assistant-stage {
  position: relative;
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 0%;
  flex-direction: column;
  background: #ffffff;
}

.chat-topbar {
  flex-shrink: 0;
  border-bottom: 1px solid #eef0f5;
  background: #ffffff;
}

.chat-topbar__inner {
  display: flex;
  width: 100%;
  max-width: 880px;
  height: 46px;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 0 auto;
  padding: 0 28px;
}

.chat-topbar__left {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
}

.chat-topbar__history {
  display: none;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border: 1px solid #e0e3ef;
  border-radius: 8px;
  background: #ffffff;
  color: #5d617b;
  outline: none;
}

.chat-topbar__history:hover {
  background: #f7f8fc;
  color: #343752;
}

.chat-topbar__history:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.chat-topbar__title {
  margin: 0;
  overflow: hidden;
  color: #333652;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.01em;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chat-topbar__right {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 7px;
}

.demo-badge {
  display: inline-flex;
  height: 22px;
  align-items: center;
  gap: 4px;
  padding: 0 7px;
  border: 1px solid #e4e0f6;
  border-radius: 6px;
  background: #f5f4ff;
  color: #5b5e91;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
}

.demo-badge.is-real {
  border-color: #cdece5;
  background: #f0fbf8;
  color: #356b60;
}

.assistant-banner {
  display: flex;
  width: calc(100% - 56px);
  max-width: 824px;
  align-items: flex-start;
  gap: 8px;
  margin: 14px auto 0;
  padding: 10px 12px;
  border: 1px solid #e3e5f0;
  border-radius: 10px;
  background: #f8f9fc;
  color: #5c607b;
  font-size: 11.5px;
  line-height: 1.55;
}
.assistant-banner > svg { flex-shrink: 0; margin-top: 2px; }
.assistant-banner.is-error { border-color: #f0d7db; background: #fff7f8; color: #8b444d; }
.assistant-banner.is-warning { border-color: #f0e2c6; background: #fffaf1; color: #795b28; }
.assistant-banner__title { margin: 0; font-size: 12px; font-weight: 600; }
.assistant-banner__text { margin: 2px 0 0; overflow-wrap: anywhere; }
.assistant-banner__action { display: inline-flex; flex-shrink: 0; align-items: center; gap: 4px; align-self: center; padding: 5px 8px; border: 1px solid #d9dcef; border-radius: 7px; background: #ffffff; color: #4f54c8; font-family: inherit; font-size: 11px; }
.assistant-loading { display: flex; min-height: 180px; align-items: center; justify-content: center; gap: 8px; padding: 24px; color: #62668d; font-size: 12.5px; }

.chat-topbar__auth {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 6px;
  border-radius: 6px;
  background: transparent;
  color: #5d617f;
  font-family: inherit;
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.chat-topbar__auth:hover {
  background: #f2f3fb;
  color: #4f54c8;
}

.chat-topbar__auth:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.chat-body {
  position: relative;
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
}

.chat-scroll {
  width: 100%;
  min-width: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: #dcdfec transparent;
}

.chat-welcome-wrap {
  display: flex;
  min-height: 100%;
  align-items: center;
  justify-content: center;
  padding: 32px 28px 40px;
}

.chat-messages {
  display: flex;
  width: 100%;
  max-width: 880px;
  flex-direction: column;
  gap: 27px;
  margin: 0 auto;
  padding: 26px 28px 36px;
}

.scroll-bottom {
  position: absolute;
  right: 24px;
  bottom: 14px;
  z-index: 5;
  display: flex;
  width: 34px;
  height: 34px;
  align-items: center;
  justify-content: center;
  border: 1px solid #dfe2ef;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.96);
  color: #5c607c;
  box-shadow: 0 4px 14px rgba(36, 36, 56, 0.12);
  outline: none;
}

.scroll-bottom:hover {
  border-color: #c9cdee;
  color: #4f54c8;
}

.scroll-bottom:focus-visible {
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.26);
}

.scroll-button-enter-active,
.scroll-button-leave-active {
  transition: opacity 150ms ease, transform 150ms ease;
}

.scroll-button-enter-from,
.scroll-button-leave-to {
  opacity: 0;
  transform: translateY(5px);
}

@media (max-width: 1023px) {
  .history-column {
    display: none;
  }

  .chat-topbar__history {
    display: flex;
  }
  .chat-topbar__inner {
    padding: 0 24px;
  }

  .chat-messages {
    padding-right: 24px;
    padding-left: 24px;
  }

  .chat-welcome-wrap {
    padding-right: 24px;
    padding-left: 24px;
  }
  .assistant-banner { width: calc(100% - 32px); }
}

@media (max-width: 639px) {
  .chat-topbar__inner {
    height: 44px;
    gap: 8px;
    padding: 0 16px;
  }

  .chat-messages {
    gap: 23px;
    padding: 20px 16px 28px;
  }

  .chat-welcome-wrap {
    padding: 26px 16px 30px;
  }

  .scroll-bottom {
    right: 13px;
    bottom: 11px;
    width: 32px;
    height: 32px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .history-column,
  .scroll-bottom,
  .chat-topbar__auth,
  .scroll-button-enter-active,
  .scroll-button-leave-active {
    transition: none;
  }
}
</style>

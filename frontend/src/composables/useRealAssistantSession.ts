import { computed, reactive, ref } from 'vue'
import { assistantApi, AssistantApiError, createAssistantRequestId, type ApprovalCandidate, type AssistantEvent } from '@/services/assistantApi'
import type {
  ApprovalBlock,
  AssistantConversation,
  AssistantWorkspaceState,
  AuthorizationBlock,
  AuthorizationState,
  ChatMessage,
  DataScope,
  MessageBlock,
  PendingAuthorization,
  TextBlock,
  ToolRunBlock,
} from '@/types/assistant'

const state = reactive<AssistantWorkspaceState>({ conversations: [], activeConversationId: '' })
const runBySession = reactive<Record<string, string | undefined>>({})
const controllers = new Map<string, AbortController>()
const isInitializing = ref(false)
const isOpeningConversation = ref(false)
const pendingOpen = ref<{ sessionId: string; failurePrefix: string } | null>(null)
const loadError = ref<string | null>(null)
const actionError = ref<string | null>(null)
const approvalCandidates = ref<ApprovalCandidate[]>([])
const approvalLoading = ref(false)
const approvalError = ref<string | null>(null)
let initializeStarted = false
let initializePromise: Promise<void> | null = null
let creatingSession = false
// 会话导航令牌：用户主动切换/新建/删除或新的目标会话打开时递增，防止旧异步请求回写覆盖。
let navigationToken = 0

function errorText(error: unknown): string {
  if (error instanceof AssistantApiError) return error.message
  if (error instanceof Error && error.message) return error.message
  return '请求未完成，请稍后重试。'
}

function findConversation(id: string): AssistantConversation | undefined {
  return state.conversations.find((conversation) => conversation.id === id)
}

function findMessage(conversation: AssistantConversation, id: string): ChatMessage | undefined {
  return conversation.messages.find((message) => message.id === id)
}

/** 审批状态读取失败：旧卡片不能继续表现为可信的当前审批/执行结果。 */
function markApprovalStateUnavailable(conversation: AssistantConversation): void {
  for (const message of conversation.messages) {
    for (const block of message.blocks) {
      if (block.type !== 'approval') continue
      block.taskStage = 'unavailable'
      block.executionStatus = 'unavailable'
      block.receiptValid = false
      block.canResume = false
      block.resultNote = '审批状态刷新失败，无法确认当前审批与执行结果，请稍后重试。'
      delete block.receiptChannel
      delete block.receiptSubmittedAt
      delete block.receiptMessage
    }
  }
}

function replaceConversation(conversation: AssistantConversation, prepend = false) {
  const index = state.conversations.findIndex((item) => item.id === conversation.id)
  if (index >= 0) {
    state.conversations.splice(index, 1, conversation)
  } else if (prepend) {
    state.conversations.unshift(conversation)
  } else {
    state.conversations.push(conversation)
  }
}

function upsertMessage(conversation: AssistantConversation, message: ChatMessage) {
  const index = conversation.messages.findIndex((item) => item.id === message.id)
  if (index >= 0) conversation.messages.splice(index, 1, message)
  else conversation.messages.push(message)
}

function upsertBlock(message: ChatMessage, block: MessageBlock) {
  const index = message.blocks.findIndex((item) => item.id === block.id)
  if (index >= 0) message.blocks.splice(index, 1, block)
  else message.blocks.push(block)
}

function ensureAssistantMessage(conversation: AssistantConversation, messageId: string): ChatMessage {
  let message = findMessage(conversation, messageId)
  if (!message) {
    message = {
      id: messageId,
      role: 'assistant',
      createdAt: new Date().toISOString(),
      status: 'generating',
      blocks: [],
    }
    conversation.messages.push(message)
  }
  return message
}

function ensureTextBlock(message: ChatMessage): TextBlock {
  const existing = message.blocks.find((block): block is TextBlock => block.type === 'text')
  if (existing) return existing
  const block: TextBlock = { id: `text-${message.id}`, type: 'text', content: '' }
  message.blocks.push(block)
  return block
}

function applyEventToConversation(conversation: AssistantConversation, event: AssistantEvent) {
  const type = event.type
  if (type === 'message.started') {
    const userMessage = event.user_message as ChatMessage | null | undefined
    const assistantMessage = event.assistant_message as ChatMessage | undefined
    if (userMessage) upsertMessage(conversation, userMessage)
    if (assistantMessage) upsertMessage(conversation, assistantMessage)
    if (typeof event.title === 'string' && event.title) conversation.title = event.title
    conversation.pendingTurn = null
    conversation.updatedAt = event.createdAt
    return
  }
  const message = ensureAssistantMessage(conversation, event.message_id)
  if (type === 'assistant.delta') {
    message.status = 'generating'
    const textBlock = ensureTextBlock(message)
    textBlock.content += String(event.text ?? '')
  } else if (type === 'assistant.message') {
    const textBlock = ensureTextBlock(message)
    textBlock.content = String(event.text ?? '')
  } else if (type === 'tool.started' || type === 'tool.completed') {
    const block = event.block as ToolRunBlock | undefined
    if (block) upsertBlock(message, block)
  } else if (type === 'structured.result') {
    const block = event.block as MessageBlock | undefined
    if (block) upsertBlock(message, block)
  } else if (type === 'authorization.required') {
    const scope = event.scope as DataScope | undefined
    if (scope) {
      const authorization = event.authorization as AuthorizationState | undefined
      if (authorization) conversation.authorizations[scope] = authorization
      const block = event.block as AuthorizationBlock | undefined
      if (block) upsertBlock(message, block)
    }
    if (event.pendingTurn !== undefined) {
      conversation.pendingTurn = event.pendingTurn as PendingAuthorization | null
    }
  } else if (type === 'message.completed' || type === 'message.cancelled' || type === 'message.failed') {
    const finalMessage = event.message as ChatMessage | undefined
    if (finalMessage) upsertMessage(conversation, finalMessage)
    if (event.pendingTurn !== undefined) {
      conversation.pendingTurn = event.pendingTurn as PendingAuthorization | null
    }
    conversation.updatedAt = event.createdAt
  }
}

function initialize(): Promise<void> {
  if (initializePromise) return initializePromise
  const token = navigationToken
  isInitializing.value = true
  loadError.value = null
  initializePromise = (async () => {
    try {
      const sessions = await assistantApi.listSessions()
      state.conversations.splice(0, state.conversations.length, ...sessions)
      if (!pendingOpen.value && !state.conversations.length) {
        const created = await assistantApi.createSession()
        state.conversations.unshift(created)
      }
      if (!pendingOpen.value && token === navigationToken && !findConversation(state.activeConversationId)) {
        state.activeConversationId = state.conversations[0]?.id ?? ''
      }
    } catch (error) {
      loadError.value = errorText(error)
      for (const conversation of state.conversations) markApprovalStateUnavailable(conversation)
    } finally {
      isInitializing.value = false
      initializePromise = null
    }
  })()
  return initializePromise
}

async function refreshSession(sessionId: string, options: { silent?: boolean } = {}): Promise<void> {
  try {
    const session = await assistantApi.getSession(sessionId)
    replaceConversation(session)
  } catch (error) {
    const conversation = findConversation(sessionId)
    if (conversation) markApprovalStateUnavailable(conversation)
    if (!options.silent) actionError.value = errorText(error)
  }
}

const activeConversation = computed<AssistantConversation | null>(() => {
  // 严格按 activeConversationId 定位，避免目标会话打开失败时静默展示其他会话。
  return state.conversations.find((conversation) => conversation.id === state.activeConversationId) ?? null
})

const isGenerating = computed(() => {
  const conversation = activeConversation.value
  if (!conversation) return false
  return Boolean(runBySession[conversation.id]) || conversation.messages.some((message) => message.status === 'generating')
})

const isAwaitingAuthorization = computed(() => Boolean(activeConversation.value?.pendingTurn))

const activeAuthorizedCount = computed(() => {
  if (!activeConversation.value) return 0
  return Object.values(activeConversation.value.authorizations).filter((item) => item.status === 'authorized').length
})

function invalidateNavigation(): number {
  navigationToken += 1
  if (pendingOpen.value) {
    pendingOpen.value = null
    actionError.value = null
  }
  isOpeningConversation.value = false
  return navigationToken
}

function selectConversation(id: string): boolean {
  if (!findConversation(id)) return false
  invalidateNavigation()
  state.activeConversationId = id
  if (!runBySession[id]) void refreshSession(id, { silent: true })
  return true
}

function isReusableBlankConversation(conversation: AssistantConversation): boolean {
  if (conversation.messages.length !== 0) return false
  if (conversation.title !== '新对话') return false
  if (conversation.pendingTurn) return false
  if (conversation.events.length > 0) return false
  return Object.values(conversation.authorizations).every((authorization) =>
    authorization.status === 'none' && !authorization.requestedAt && !authorization.decidedAt,
  )
}

async function createNewConversation(): Promise<string | null> {
  if (creatingSession) return null
  const token = invalidateNavigation()
  const reusable = state.conversations.find((conversation) => isReusableBlankConversation(conversation))
  if (reusable) {
    state.activeConversationId = reusable.id
    return reusable.id
  }
  creatingSession = true
  actionError.value = null
  try {
    const created = await assistantApi.createSession()
    replaceConversation(created, true)
    if (token === navigationToken) state.activeConversationId = created.id
    return created.id
  } catch (error) {
    actionError.value = errorText(error)
    return null
  } finally {
    creatingSession = false
  }
}

/** 初次进入复用刚加载的会话，后续交接只读取指定会话。 */
async function openConversation(sessionId: string, failurePrefix = '无法打开目标会话'): Promise<boolean> {
  if (!sessionId) return false
  const token = invalidateNavigation()
  actionError.value = null
  // 目标会话尚未确认前不展示其他会话内容，避免旧岗位/历史会话短暂冒用。
  state.activeConversationId = ''
  pendingOpen.value = { sessionId, failurePrefix }
  isOpeningConversation.value = true
  try {
    if (initializePromise || loadError.value) {
      await initialize()
      if (token !== navigationToken || loadError.value) return false
      if (findConversation(sessionId)) {
        state.activeConversationId = sessionId
        pendingOpen.value = null
        return true
      }
    }
    const session = await assistantApi.getSession(sessionId)
    if (token !== navigationToken) return false
    if (session.id !== sessionId) throw new Error('返回的会话与目标不一致，请重试。')
    replaceConversation(session, true)
    state.activeConversationId = session.id
    pendingOpen.value = null
    return true
  } catch (error) {
    if (token !== navigationToken) return false
    actionError.value = `${failurePrefix}：${errorText(error)}`
    return false
  } finally {
    if (token === navigationToken) isOpeningConversation.value = false
  }
}

function retryInitialization(): void {
  if (isOpeningConversation.value) return
  const target = pendingOpen.value
  if (target) void openConversation(target.sessionId, target.failurePrefix)
  else void initialize()
}

async function renameConversation(id: string, title: string): Promise<boolean> {
  const nextTitle = title.trim().slice(0, 40)
  if (!nextTitle || !findConversation(id)) return false
  actionError.value = null
  try {
    const updated = await assistantApi.renameSession(id, nextTitle)
    replaceConversation(updated)
    return true
  } catch (error) {
    actionError.value = errorText(error)
    return false
  }
}

async function deleteConversation(id: string): Promise<boolean> {
  const conversation = findConversation(id)
  if (!conversation) return false
  actionError.value = null
  const controller = controllers.get(id)
  if (controller) controller.abort()
  controllers.delete(id)
  delete runBySession[id]
  try {
    await assistantApi.deleteSession(id)
  } catch (error) {
    actionError.value = errorText(error)
    return false
  }
  if (!pendingOpen.value || pendingOpen.value.sessionId === id) invalidateNavigation()
  const index = state.conversations.findIndex((item) => item.id === id)
  if (index >= 0) state.conversations.splice(index, 1)
  if (state.activeConversationId === id) {
    const next = state.conversations[Math.min(index, state.conversations.length - 1)]
    state.activeConversationId = next?.id ?? ''
    if (!next) await createNewConversation()
  }
  return true
}

async function consumeStream(
  sessionId: string,
  requestId: string,
  controller: AbortController,
  starter: (signal: AbortSignal, onEvent: (event: AssistantEvent) => void) => Promise<void>,
  fallbackMessageId?: string,
) {
  let currentMessageId = fallbackMessageId ?? ''
  let terminal = false
  try {
    await starter(controller.signal, (event) => {
      if (event.request_id && event.request_id !== requestId) return
      if (event.message_id) currentMessageId = event.message_id
      const conversation = findConversation(sessionId)
      if (!conversation) return
      applyEventToConversation(conversation, event)
      if (event.type === 'message.completed' || event.type === 'message.cancelled' || event.type === 'message.failed') {
        terminal = true
      }
    })
    if (!terminal && !controller.signal.aborted) {
      await refreshSession(sessionId, { silent: true })
      const conversation = findConversation(sessionId)
      const message = conversation && currentMessageId ? findMessage(conversation, currentMessageId) : undefined
      if (message && message.status === 'generating') {
        message.status = 'failed'
        message.errorMessage = '流式连接已结束但未收到完成事件，请重试。'
      }
    }
  } catch (error) {
    if (controller.signal.aborted) {
      const conversation = findConversation(sessionId)
      const message = conversation && currentMessageId ? findMessage(conversation, currentMessageId) : undefined
      if (message && message.status === 'generating') message.status = 'cancelled'
      return
    }
    const messageText = errorText(error)
    actionError.value = messageText
    const conversation = findConversation(sessionId)
    const message = conversation && currentMessageId ? findMessage(conversation, currentMessageId) : undefined
    if (message && message.status === 'generating') {
      message.status = 'failed'
      message.errorMessage = messageText
    } else {
      void refreshSession(sessionId, { silent: true })
    }
  } finally {
    if (controllers.get(sessionId) === controller) controllers.delete(sessionId)
    if (runBySession[sessionId] === requestId) delete runBySession[sessionId]
  }
}

function beginRun(
  sessionId: string,
  requestId: string,
  starter: (signal: AbortSignal, onEvent: (event: AssistantEvent) => void) => Promise<void>,
  fallbackMessageId?: string,
): boolean {
  if (runBySession[sessionId]) return false
  const controller = new AbortController()
  controllers.set(sessionId, controller)
  runBySession[sessionId] = requestId
  void consumeStream(sessionId, requestId, controller, starter, fallbackMessageId)
  return true
}

function sendPrompt(text: string): boolean {
  const conversation = activeConversation.value
  const cleaned = text.replace(/\r\n/g, '\n').trim()
  if (pendingOpen.value || !conversation || !cleaned || isGenerating.value || isAwaitingAuthorization.value) return false
  actionError.value = null
  const sessionId = conversation.id
  const requestId = createAssistantRequestId()
  return beginRun(sessionId, requestId, (signal, onEvent) =>
    assistantApi.sendMessageStream(sessionId, cleaned, requestId, signal, onEvent),
  )
}

function retryMessage(messageId: string): boolean {
  const conversation = activeConversation.value
  if (!conversation || isGenerating.value || isAwaitingAuthorization.value) return false
  const message = findMessage(conversation, messageId)
  if (!message || message.role !== 'assistant' || !['failed', 'cancelled'].includes(message.status)) return false
  const retryContext = message.retryContext
  if (!retryContext || retryContext.kind !== 'prompt' || !retryContext.prompt.trim()) return false
  actionError.value = null
  const sessionId = conversation.id
  const requestId = createAssistantRequestId()
  message.status = 'generating'
  message.blocks = []
  message.errorMessage = undefined
  return beginRun(
    sessionId,
    requestId,
    (signal, onEvent) => assistantApi.retryMessageStream(sessionId, messageId, retryContext.prompt, requestId, signal, onEvent),
    messageId,
  )
}

function cancelGeneration(): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const requestId = runBySession[conversation.id]
  if (!requestId) return false
  actionError.value = null
  void assistantApi.cancelRequest(conversation.id, requestId).catch((error) => {
    actionError.value = errorText(error)
  })
  return true
}

function setScopeAuthorization(scope: DataScope, decision: 'allow' | 'deny'): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const sessionId = conversation.id
  actionError.value = null
  void (async () => {
    try {
      const response = await assistantApi.updateAuthorization(sessionId, scope, decision === 'allow' ? 'allowed' : 'denied')
      const target = findConversation(sessionId)
      if (!target) return
      target.authorizations[scope] = response.authorization
      target.pendingTurn = response.pendingTurn
      if (decision === 'allow' && response.continuationAvailable) {
        const requestId = createAssistantRequestId()
        beginRun(
          sessionId,
          requestId,
          (signal, onEvent) => assistantApi.continueAfterAuthorization(sessionId, scope, requestId, signal, onEvent),
        )
      }
    } catch (error) {
      actionError.value = errorText(error)
    }
  })()
  return true
}

function revokeScope(scope: DataScope): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const sessionId = conversation.id
  actionError.value = null
  void (async () => {
    try {
      const response = await assistantApi.updateAuthorization(sessionId, scope, 'revoked')
      const target = findConversation(sessionId)
      if (!target) return
      target.authorizations[scope] = response.authorization
      target.pendingTurn = response.pendingTurn
    } catch (error) {
      actionError.value = errorText(error)
    }
  })()
  return true
}

function resolveApproval(messageId: string, blockId: string, decision: 'approved' | 'rejected'): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const message = findMessage(conversation, messageId)
  const block = message?.blocks.find((item): item is ApprovalBlock => item.type === 'approval' && item.id === blockId)
  if (!block || !block.approvalKey) return false
  const sessionId = conversation.id
  const taskId = block.approvalKey
  actionError.value = null
  void (async () => {
    try {
      const result = await assistantApi.decideApproval(taskId, decision)
      if (decision === 'approved' && result.canResume === true) {
        await assistantApi.resumeApproval(taskId)
      }
      await refreshSession(sessionId, { silent: true })
    } catch (error) {
      actionError.value = errorText(error)
      await refreshSession(sessionId, { silent: true })
    }
  })()
  return true
}

function resumeApprovalTask(messageId: string, blockId: string): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const message = findMessage(conversation, messageId)
  const block = message?.blocks.find((item): item is ApprovalBlock => item.type === 'approval' && item.id === blockId)
  if (!block || !block.approvalKey || !block.canResume) return false
  const sessionId = conversation.id
  actionError.value = null
  void (async () => {
    try {
      await assistantApi.resumeApproval(block.approvalKey)
      await refreshSession(sessionId, { silent: true })
    } catch (error) {
      actionError.value = errorText(error)
      await refreshSession(sessionId, { silent: true })
    }
  })()
  return true
}

async function loadApprovalCandidates(): Promise<void> {
  approvalLoading.value = true
  approvalError.value = null
  try {
    approvalCandidates.value = await assistantApi.approvalCandidates()
  } catch (error) {
    approvalError.value = errorText(error)
  } finally {
    approvalLoading.value = false
  }
}

async function createApproval(applicationId: string, materialId: string): Promise<boolean> {
  const conversation = activeConversation.value
  if (!conversation) return false
  approvalLoading.value = true
  approvalError.value = null
  try {
    const response = await assistantApi.createApproval(conversation.id, applicationId, materialId)
    replaceConversation(response.session)
    return true
  } catch (error) {
    approvalError.value = errorText(error)
    return false
  } finally {
    approvalLoading.value = false
  }
}

export function useRealAssistantSession() {
  if (!initializeStarted) {
    initializeStarted = true
    void initialize()
  }
  return {
    state,
    mode: 'real' as const,
    activeConversation,
    isGenerating,
    isAwaitingAuthorization,
    activeAuthorizedCount,
    isInitializing,
    isOpeningConversation,
    loadError,
    actionError,
    retryInitialization,
    canRetryOpen: computed(() => Boolean(pendingOpen.value) && !isOpeningConversation.value),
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
  }
}

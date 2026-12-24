import { computed, reactive } from 'vue'
import { DATA_SCOPE_META, DATA_SCOPE_ORDER } from '@/data/assistant'
import {
  createInitialAuthorizations,
  createMockAssistantWorkspace,
  MOCK_GENERIC_REPLY,
  SCENARIO_AUTH_PURPOSE,
} from '@/mocks/assistant'
import {
  APPROVAL_ALREADY_DECIDED_TEXT,
  APPROVAL_NOTICE_TEXT,
  applyApprovalDecision,
  applyRecordedApprovalDecision,
  createDecidedApprovalBlock,
  createJobMatchesBlock,
  createMaterialDraftBlock,
  createPendingApprovalBlock,
  createScheduleBlock,
  detectScenario,
  EMAIL_SUMMARY,
  findApprovalDecision,
  getAlreadyDeniedText,
  getAuthorizationChangedText,
  getAuthorizationRequiredAgainText,
  getAuthorizedScopeCount,
  getClosingText,
  getDeniedContinuationText,
  getGrantedContinuationIntro,
  getRevokedDuringTaskText,
  getScenarioIntro,
  getToolSpec,
  MOCK_APPROVAL_KEY,
  PROGRESS_SUMMARY_TEXT,
  RESUME_ANALYSIS_SUMMARY,
  SCENARIO_STEPS,
  type AuthorizationUiDecision,
  type BusinessScenarioId,
  type ToolStepKind,
} from '@/services/assistant'
import type {
  ApprovalBlock,
  ApprovalBusinessEvent,
  AssistantConversation,
  AssistantWorkspaceState,
  AuthorizationBlock,
  AuthorizationState,
  BusinessEvent,
  ChatMessage,
  DataScope,
  MessageBlock,
  PendingAuthorization,
  RetryContext,
  TextBlock,
  ToolRunBlock,
} from '@/types/assistant'

const state = reactive<AssistantWorkspaceState>(createMockAssistantWorkspace(new Date()))
const activeRuns = new Map<string, AbortController>()
let idCounter = 0

function createId(prefix: string): string {
  idCounter += 1
  return `${prefix}-${Date.now().toString(36)}-${idCounter}`
}

function nowIso(): string {
  return new Date().toISOString()
}

function touchConversation(conversation: AssistantConversation, time: string) {
  conversation.updatedAt = time
  const index = state.conversations.findIndex((item) => item.id === conversation.id)
  if (index > 0) {
    const [moved] = state.conversations.splice(index, 1)
    if (moved) state.conversations.unshift(moved)
  }
}

function findConversation(id: string): AssistantConversation | undefined {
  return state.conversations.find((conversation) => conversation.id === id)
}

function findMessage(conversation: AssistantConversation, id: string): ChatMessage | undefined {
  return conversation.messages.find((message) => message.id === id)
}

function appendEvent(conversation: AssistantConversation, event: BusinessEvent) {
  conversation.events.push(event)
}

function createAbortError(): DOMException {
  return new DOMException('Generation cancelled', 'AbortError')
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(createAbortError())
      return
    }

    let timer: number | undefined
    const handleAbort = () => {
      if (timer !== undefined) window.clearTimeout(timer)
      reject(createAbortError())
    }
    timer = window.setTimeout(() => {
      signal.removeEventListener('abort', handleAbort)
      resolve()
    }, ms)
    signal.addEventListener('abort', handleAbort, { once: true })
  })
}

function appendBlock<T extends MessageBlock>(assistant: ChatMessage, block: T): T {
  assistant.blocks.push(block)
  return assistant.blocks[assistant.blocks.length - 1] as T
}

function appendAssistantMessage(
  conversation: AssistantConversation,
  time: string,
  retryContext?: RetryContext,
): ChatMessage {
  const raw: ChatMessage = {
    id: createId('msg'),
    role: 'assistant',
    createdAt: time,
    status: 'generating',
    blocks: [],
    retryContext,
  }
  conversation.messages.push(raw)
  return conversation.messages[conversation.messages.length - 1] as ChatMessage
}

async function streamText(assistant: ChatMessage, text: string, signal: AbortSignal) {
  if (!text) return
  const block = appendBlock<TextBlock>(assistant, { id: createId('blk'), type: 'text', content: '' })
  const chunkSize = text.length > 260 ? 4 : 2
  for (let end = chunkSize; end < text.length; end += chunkSize) {
    block.content = text.slice(0, end)
    await wait(18, signal)
  }
  block.content = text
  await wait(35, signal)
}

async function runTool(assistant: ChatMessage, kind: ToolStepKind, signal: AbortSignal): Promise<ToolRunBlock> {
  const spec = getToolSpec(kind)
  const tool = appendBlock<ToolRunBlock>(assistant, {
    id: createId('blk'),
    type: 'tool',
    name: spec.name,
    icon: spec.icon,
    description: spec.description,
    status: 'running',
    summary: spec.runningSummary,
  })
  await wait(560, signal)
  tool.status = 'completed'
  tool.summary = spec.completedSummary
  await wait(180, signal)
  return tool
}

function markToolRevoked(tool: ToolRunBlock) {
  tool.status = 'failed'
  tool.summary = '授权已撤销，本次工具结果已作废。'
  tool.error = '你在本次工具执行期间撤销了对应数据的读取授权。'
}

function requestAuthorization(
  conversation: AssistantConversation,
  assistant: ChatMessage,
  scenario: BusinessScenarioId,
  scope: DataScope,
  sourcePrompt: string,
) {
  const meta = DATA_SCOPE_META[scope]
  const authorization = conversation.authorizations[scope]
  authorization.status = 'pending'
  authorization.purpose = SCENARIO_AUTH_PURPOSE[scenario] ?? meta.purpose
  authorization.scopeNote = meta.scopeNote
  authorization.requestedAt = nowIso()
  authorization.decidedAt = undefined
  authorization.revision += 1
  appendBlock<AuthorizationBlock>(assistant, { id: createId('blk'), type: 'authorization', scope })
  conversation.pendingTurn = {
    id: createId('pending'),
    assistantMessageId: assistant.id,
    scenario,
    scope,
    sourcePrompt,
    requestId: createId('authreq'),
  }
}

type ContinuationResult = 'completed' | 'revoked'

/** Chooses accurate copy when a run stops because the grant changed underneath it. */
function getStoppedContinuationText(conversation: AssistantConversation, scope: DataScope): string {
  return conversation.authorizations[scope].status === 'authorized'
    ? getAuthorizationChangedText(scope)
    : getRevokedDuringTaskText(scope)
}

/**
 * Creates a guard that is only satisfied while the scope keeps the exact
 * authorization revision that was active when the task started. Revoking or
 * re-granting the scope bumps the revision and stops the remaining steps.
 */
function createAuthorizationGuard(conversation: AssistantConversation, scope: DataScope) {
  const revision = conversation.authorizations[scope].revision
  return () => {
    const authorization = conversation.authorizations[scope]
    return authorization.status === 'authorized' && authorization.revision === revision
  }
}

async function runGrantedContinuation(
  conversation: AssistantConversation,
  assistant: ChatMessage,
  scenario: BusinessScenarioId,
  signal: AbortSignal,
): Promise<ContinuationResult> {
  const steps = SCENARIO_STEPS[scenario]
  const isStillAuthorized = createAuthorizationGuard(conversation, steps.scope)
  if (!isStillAuthorized()) return 'revoked'

  for (const kind of steps.postAuthTools) {
    const tool = await runTool(assistant, kind, signal)
    if (!isStillAuthorized()) {
      markToolRevoked(tool)
      return 'revoked'
    }
  }

  switch (scenario) {
    case 'job_search':
      if (!isStillAuthorized()) return 'revoked'
      appendBlock(assistant, createJobMatchesBlock(createId('blk')))
      await streamText(assistant, getClosingText(scenario), signal)
      break
    case 'schedule_conflict':
      if (!isStillAuthorized()) return 'revoked'
      appendBlock(assistant, createScheduleBlock(createId('blk')))
      await streamText(assistant, getClosingText(scenario), signal)
      break
    case 'application_approval': {
      await streamText(assistant, PROGRESS_SUMMARY_TEXT, signal)
      if (!isStillAuthorized()) return 'revoked'
      const decided = findApprovalDecision(conversation, MOCK_APPROVAL_KEY)
      if (decided) {
        await streamText(assistant, APPROVAL_ALREADY_DECIDED_TEXT, signal)
        appendBlock<ApprovalBlock>(assistant, createDecidedApprovalBlock(createId('blk'), MOCK_APPROVAL_KEY, decided.decision, decided.createdAt))
        break
      }
      await streamText(assistant, APPROVAL_NOTICE_TEXT, signal)
      if (!isStillAuthorized()) return 'revoked'
      appendBlock<ApprovalBlock>(assistant, createPendingApprovalBlock(createId('blk'), MOCK_APPROVAL_KEY))
      break
    }
    case 'resume_material':
      await streamText(assistant, RESUME_ANALYSIS_SUMMARY, signal)
      if (!isStillAuthorized()) return 'revoked'
      appendBlock(assistant, createMaterialDraftBlock(createId('blk')))
      await streamText(assistant, getClosingText(scenario), signal)
      break
    case 'email_check':
      await streamText(assistant, EMAIL_SUMMARY, signal)
      if (!isStillAuthorized()) return 'revoked'
      await streamText(assistant, getClosingText(scenario), signal)
      break
  }
  return 'completed'
}

async function runPromptTask(
  conversation: AssistantConversation,
  assistant: ChatMessage,
  prompt: string,
  signal: AbortSignal,
) {
  const scenario = detectScenario(prompt)
  if (scenario === 'general') {
    await streamText(assistant, MOCK_GENERIC_REPLY, signal)
    return
  }

  const steps = SCENARIO_STEPS[scenario]
  await streamText(assistant, getScenarioIntro(scenario), signal)

  for (const kind of steps.preAuthTools) {
    await runTool(assistant, kind, signal)
  }

  const authorization = conversation.authorizations[steps.scope]
  if (authorization.status === 'authorized') {
    const result = await runGrantedContinuation(conversation, assistant, scenario, signal)
    if (result === 'revoked') await streamText(assistant, getStoppedContinuationText(conversation, steps.scope), signal)
    return
  }
  if (authorization.status === 'denied') {
    await streamText(assistant, getAlreadyDeniedText(steps.scope), signal)
    return
  }

  requestAuthorization(conversation, assistant, scenario, steps.scope, prompt)
  assistant.status = 'complete'
}

async function runAuthorizationTask(
  conversation: AssistantConversation,
  assistant: ChatMessage,
  context: Extract<RetryContext, { kind: 'authorization' }>,
  signal: AbortSignal,
) {
  const scenario = context.scenario as BusinessScenarioId
  const steps = SCENARIO_STEPS[scenario]
  const scope = steps.scope
  const authorization = conversation.authorizations[scope]

  // Never trust the historical decision stored in the retry context: the
  // authorization may have been revoked after the original request.
  if (authorization.status === 'denied') {
    await streamText(assistant, context.deniedNow ? getDeniedContinuationText(scope) : getAlreadyDeniedText(scope), signal)
    return
  }
  if (authorization.status !== 'authorized') {
    await streamText(assistant, getAuthorizationRequiredAgainText(scope), signal)
    requestAuthorization(conversation, assistant, scenario, scope, context.sourcePrompt)
    assistant.status = 'complete'
    return
  }

  await streamText(assistant, getGrantedContinuationIntro(scenario, scope), signal)
  const result = await runGrantedContinuation(conversation, assistant, scenario, signal)
  if (result === 'revoked') await streamText(assistant, getStoppedContinuationText(conversation, scope), signal)
}

function interruptRunningTools(assistant: ChatMessage, cancelled: boolean) {
  for (const block of assistant.blocks) {
    if (block.type === 'tool' && block.status === 'running') {
      block.status = 'failed'
      block.summary = cancelled ? '生成已停止，本次工具执行已中止。' : '演示工具未能完成执行。'
      block.error = cancelled ? '你在工具执行期间停止了生成。' : '生成过程中出现异常，未产生工具结果。'
    }
  }
}

function startAssistantTask(
  conversation: AssistantConversation,
  assistant: ChatMessage,
  task: (signal: AbortSignal) => Promise<void>,
) {
  const previousController = activeRuns.get(conversation.id)
  if (previousController) previousController.abort()
  const controller = new AbortController()
  activeRuns.set(conversation.id, controller)

  void (async () => {
    try {
      await task(controller.signal)
      if (assistant.status === 'generating') assistant.status = 'complete'
    } catch (error) {
      const name = (error as { name?: string } | null)?.name
      const cancelled = name === 'AbortError' || controller.signal.aborted
      interruptRunningTools(assistant, cancelled)
      if (cancelled) {
        assistant.status = 'cancelled'
        assistant.errorMessage = undefined
      } else {
        assistant.status = 'failed'
        assistant.errorMessage = '演示回复生成失败，未产生业务结果。请点击重试。'
      }
    } finally {
      if (activeRuns.get(conversation.id) === controller) {
        activeRuns.delete(conversation.id)
      }
    }
  })()
}

function deriveConversationTitle(prompt: string): string {
  const singleLine = prompt.replace(/\s+/g, ' ').replace(/[。！？!?]+$/g, '').trim()
  return singleLine.length > 22 ? `${singleLine.slice(0, 21)}…` : singleLine
}

const activeConversation = computed<AssistantConversation | null>(() => {
  return state.conversations.find((conversation) => conversation.id === state.activeConversationId) ?? state.conversations[0] ?? null
})

const isGenerating = computed(() => {
  return activeConversation.value?.messages.some((message) => message.status === 'generating') ?? false
})

const isAwaitingAuthorization = computed(() => Boolean(activeConversation.value?.pendingTurn))

const activeAuthorizedCount = computed(() => {
  return activeConversation.value ? getAuthorizedScopeCount(activeConversation.value.authorizations) : 0
})

function selectConversation(id: string): boolean {
  if (!findConversation(id)) return false
  state.activeConversationId = id
  return true
}

/**
 * A blank conversation can only be reused when it never carried any
 * authorization, approval or business event. Otherwise a fresh conversation is
 * created so no scope state leaks into the new chat.
 */
function isReusableBlankConversation(conversation: AssistantConversation): boolean {
  if (conversation.messages.length !== 0) return false
  if (conversation.title !== '新对话') return false
  if (conversation.pendingTurn) return false
  if (conversation.events.length > 0) return false
  return DATA_SCOPE_ORDER.every((scope) => {
    const authorization = conversation.authorizations[scope]
    return authorization.status === 'none' && !authorization.requestedAt && !authorization.decidedAt
  })
}

function createNewConversation(): string {
  const reusable = state.conversations.find((conversation) => isReusableBlankConversation(conversation))
  if (reusable) {
    reusable.updatedAt = nowIso()
    state.activeConversationId = reusable.id
    touchConversation(reusable, reusable.updatedAt)
    return reusable.id
  }

  const time = nowIso()
  const conversation: AssistantConversation = {
    id: createId('conv'),
    title: '新对话',
    createdAt: time,
    updatedAt: time,
    messages: [],
    authorizations: createInitialAuthorizations(),
    events: [],
    pendingTurn: null,
  }
  state.conversations.unshift(conversation)
  state.activeConversationId = conversation.id
  return conversation.id
}

function renameConversation(id: string, title: string): boolean {
  const conversation = findConversation(id)
  const nextTitle = title.trim().slice(0, 40)
  if (!conversation || !nextTitle) return false
  conversation.title = nextTitle
  return true
}

function deleteConversation(id: string): boolean {
  const conversation = findConversation(id)
  if (!conversation) return false
  const running = activeRuns.get(id)
  if (running) running.abort()
  activeRuns.delete(id)
  const index = state.conversations.findIndex((item) => item.id === id)
  state.conversations.splice(index, 1)
  if (state.activeConversationId === id) {
    const next = state.conversations[Math.min(index, state.conversations.length - 1)]
    if (next) state.activeConversationId = next.id
    else createNewConversation()
  }
  return true
}

function sendPrompt(text: string): boolean {
  const conversation = activeConversation.value
  const cleaned = text.replace(/\r\n/g, '\n').trim()
  if (!conversation || !cleaned || isGenerating.value || isAwaitingAuthorization.value) return false
  const time = nowIso()

  if (conversation.messages.length === 0 && (conversation.title === '新对话' || !conversation.title.trim())) {
    conversation.title = deriveConversationTitle(cleaned)
  }

  conversation.messages.push({
    id: createId('msg'),
    role: 'user',
    createdAt: time,
    status: 'complete',
    blocks: [{ id: createId('blk'), type: 'text', content: cleaned }],
  })
  const assistant = appendAssistantMessage(conversation, time, { kind: 'prompt', prompt: cleaned })
  touchConversation(conversation, time)
  startAssistantTask(conversation, assistant, (signal) => runPromptTask(conversation, assistant, cleaned, signal))
  return true
}

function retryMessage(messageId: string): boolean {
  const conversation = activeConversation.value
  if (!conversation || isGenerating.value || isAwaitingAuthorization.value) return false
  const index = conversation.messages.findIndex((message) => message.id === messageId)
  if (index < 0) return false
  const previous = conversation.messages[index]
  if (!previous || previous.role !== 'assistant' || !previous.retryContext || !['failed', 'cancelled'].includes(previous.status)) return false
  const retryContext = previous.retryContext
  const time = nowIso()
  const raw: ChatMessage = {
    id: createId('msg'),
    role: 'assistant',
    createdAt: time,
    status: 'generating',
    blocks: [],
    retryContext,
  }
  conversation.messages.splice(index, 1, raw)
  const assistant = conversation.messages[index] as ChatMessage
  touchConversation(conversation, time)
  if (retryContext.kind === 'prompt') {
    startAssistantTask(conversation, assistant, (signal) => runPromptTask(conversation, assistant, retryContext.prompt, signal))
  } else {
    startAssistantTask(conversation, assistant, (signal) => runAuthorizationTask(conversation, assistant, retryContext, signal))
  }
  return true
}

function cancelGeneration(): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const controller = activeRuns.get(conversation.id)
  if (!controller) return false
  controller.abort()
  return true
}

function setScopeAuthorization(scope: DataScope, decision: AuthorizationUiDecision): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const authorization = conversation.authorizations[scope]
  const targetStatus = decision === 'allow' ? 'authorized' : 'denied'
  if (authorization.status === targetStatus) return false
  const wasPending = authorization.status === 'pending'
  const time = nowIso()
  authorization.status = targetStatus
  authorization.decidedAt = time
  authorization.revision += 1
  if (decision === 'allow' && !wasPending) authorization.requestedAt = authorization.requestedAt ?? time
  appendEvent(conversation, {
    id: createId('evt'),
    type: 'authorization',
    scope,
    decision: decision === 'allow' ? 'allowed' : 'denied',
    createdAt: time,
  })

  if (wasPending && conversation.pendingTurn?.scope === scope) {
    touchConversation(conversation, time)
    const pending: PendingAuthorization = conversation.pendingTurn
    conversation.pendingTurn = null
    const retryContext: RetryContext = {
      kind: 'authorization',
      scope,
      scenario: pending.scenario,
      sourcePrompt: pending.sourcePrompt,
      deniedNow: decision === 'deny',
    }
    const assistant = appendAssistantMessage(conversation, time, retryContext)
    startAssistantTask(conversation, assistant, (signal) => runAuthorizationTask(conversation, assistant, retryContext, signal))
  }
  return true
}

function revokeScope(scope: DataScope): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const authorization: AuthorizationState = conversation.authorizations[scope]
  if (authorization.status !== 'authorized') return false
  const time = nowIso()
  const meta = DATA_SCOPE_META[scope]
  authorization.status = 'none'
  authorization.requestedAt = undefined
  authorization.decidedAt = undefined
  authorization.purpose = meta.purpose
  authorization.scopeNote = meta.scopeNote
  // Bumping the revision stops any task that is still running on the old grant.
  authorization.revision += 1
  appendEvent(conversation, {
    id: createId('evt'),
    type: 'authorization',
    scope,
    decision: 'revoked',
    createdAt: time,
  })
  return true
}

function resolveApproval(messageId: string, blockId: string, decision: 'approved' | 'rejected'): boolean {
  const conversation = activeConversation.value
  if (!conversation) return false
  const message = findMessage(conversation, messageId)
  if (!message) return false
  const block = message.blocks.find((item): item is ApprovalBlock => item.type === 'approval' && item.id === blockId)
  if (!block) return false

  // The simulated business approval can only be decided once per conversation,
  // even when several cards reference the same approval.
  const recorded = findApprovalDecision(conversation, block.approvalKey)
  if (recorded) {
    applyRecordedApprovalDecision(block, recorded)
    return false
  }

  const event = applyApprovalDecision(block, decision, nowIso(), createId('evt'))
  if (!event) return false
  appendEvent(conversation, event)
  syncApprovalCards(conversation, event)
  return true
}

function syncApprovalCards(conversation: AssistantConversation, event: ApprovalBusinessEvent) {
  for (const message of conversation.messages) {
    for (const block of message.blocks) {
      if (block.type === 'approval' && block.approvalKey === event.approvalId) {
        applyRecordedApprovalDecision(block, event)
      }
    }
  }
}

export function useMockAssistantSession() {
  return {
    state,
    mode: 'mock' as const,
    activeConversation,
    isGenerating,
    isAwaitingAuthorization,
    activeAuthorizedCount,
    isInitializing: computed(() => false),
    isOpeningConversation: computed(() => false),
    canRetryOpen: computed(() => false),
    loadError: computed(() => null),
    actionError: computed(() => null),
    retryInitialization: () => {},
    approvalCandidates: computed(() => []),
    approvalLoading: computed(() => false),
    approvalError: computed(() => null),
    loadApprovalCandidates: async () => {},
    createApproval: async (_applicationId: string, _materialId: string) => false,
    DATA_SCOPE_ORDER,
    selectConversation,
    openConversation: async (_sessionId: string, _failurePrefix?: string) => false,
    createNewConversation,
    renameConversation,
    deleteConversation,
    sendPrompt,
    retryMessage,
    cancelGeneration,
    setScopeAuthorization,
    revokeScope,
    resolveApproval,
    resumeApprovalTask: (_messageId: string, _blockId: string) => false,
  }
}

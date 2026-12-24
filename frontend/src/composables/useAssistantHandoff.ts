/** In-memory handoff for the current browser session. Never written to the URL or storage. */
const MAX_PROMPT_LENGTH = 300
let pendingAssistantPrompt = ''
let pendingAssistantContext: AssistantHandoffContext | null = null

export interface AssistantHandoffContext {
  sessionId: string
  jobIdentity: string
  snapshotHash: string
  prompt: string
  title: string
  company: string
  applicationId?: string
}

export function setPendingAssistantPrompt(value: string) {
  pendingAssistantPrompt = value.trim().slice(0, MAX_PROMPT_LENGTH)
}

export function takePendingAssistantPrompt(): string {
  const value = pendingAssistantPrompt
  pendingAssistantPrompt = ''
  return value
}

export function setPendingAssistantContext(context: AssistantHandoffContext) {
  pendingAssistantContext = { ...context, prompt: context.prompt.trim().slice(0, MAX_PROMPT_LENGTH) }
}

export function takePendingAssistantContext(): AssistantHandoffContext | null {
  const value = pendingAssistantContext
  pendingAssistantContext = null
  return value
}
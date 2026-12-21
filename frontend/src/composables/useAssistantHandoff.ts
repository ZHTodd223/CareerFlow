/** In-memory handoff for the current browser session. Never written to the URL or storage. */
const MAX_PROMPT_LENGTH = 300
let pendingAssistantPrompt = ''

export function setPendingAssistantPrompt(value: string) {
  pendingAssistantPrompt = value.trim().slice(0, MAX_PROMPT_LENGTH)
}

export function takePendingAssistantPrompt(): string {
  const value = pendingAssistantPrompt
  pendingAssistantPrompt = ''
  return value
}

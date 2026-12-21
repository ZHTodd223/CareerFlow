import { ASSISTANT_MODE, IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import { useMockAssistantSession } from './useMockAssistantSession'
import { useRealAssistantSession } from './useRealAssistantSession'

/** 模式在构建时决定；真实模式不会在接口失败时回退到 Mock。 */
export function useAssistantSession() {
  return IS_MOCK_ASSISTANT ? useMockAssistantSession() : useRealAssistantSession()
}

export { ASSISTANT_MODE, IS_MOCK_ASSISTANT }
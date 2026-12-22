import { IS_MOCK_RESUME } from '@/config/resumeMode'
import { useMockResumeWorkspace } from './useMockResumeWorkspace'
import { useRealResumeWorkspace } from './useRealResumeWorkspace'

export function useResumeWorkspace() {
  return IS_MOCK_RESUME ? useMockResumeWorkspace() : useRealResumeWorkspace()
}

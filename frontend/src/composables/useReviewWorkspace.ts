/** 求职复盘模式选择：Real 与 Mock 严格隔离，真实接口失败不回退 Mock。 */
import { IS_MOCK_REVIEW } from '@/config/reviewMode'
import { useMockReviewWorkspace } from './useMockReviewWorkspace'
import { useRealReviewWorkspace } from './useRealReviewWorkspace'

export function useReviewWorkspace() {
  return IS_MOCK_REVIEW ? useMockReviewWorkspace() : useRealReviewWorkspace()
}

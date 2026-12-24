/** 求职复盘模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const REVIEW_MODE = resolvePageMode(
  import.meta.env.VITE_REVIEW_MODE,
  'VITE_REVIEW_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_REVIEW = REVIEW_MODE === 'mock'
export const REVIEW_MODE_LABEL = IS_MOCK_REVIEW ? '合成演示模式' : '真实业务模式'

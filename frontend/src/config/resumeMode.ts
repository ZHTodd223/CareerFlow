/** 简历模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const RESUME_MODE = resolvePageMode(
  import.meta.env.VITE_RESUME_MODE,
  'VITE_RESUME_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_RESUME = RESUME_MODE === 'mock'
export const RESUME_MODE_LABEL = IS_MOCK_RESUME ? '演示模式' : '真实模式'

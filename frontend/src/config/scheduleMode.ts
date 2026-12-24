/** 日程模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const SCHEDULE_MODE = resolvePageMode(
  import.meta.env.VITE_SCHEDULE_MODE,
  'VITE_SCHEDULE_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_SCHEDULE = SCHEDULE_MODE === 'mock'
export const SCHEDULE_MODE_LABEL = IS_MOCK_SCHEDULE ? '演示模式' : '真实模式'

/** 投递管理模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const APPLICATIONS_MODE = resolvePageMode(
  import.meta.env.VITE_APPLICATIONS_MODE,
  'VITE_APPLICATIONS_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_APPLICATIONS = APPLICATIONS_MODE === 'mock'
export const APPLICATIONS_MODE_LABEL = IS_MOCK_APPLICATIONS ? '合成演示模式' : '真实业务模式'

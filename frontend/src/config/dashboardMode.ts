/** 求职工作台模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const DASHBOARD_MODE = resolvePageMode(
  import.meta.env.VITE_DASHBOARD_MODE,
  'VITE_DASHBOARD_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_DASHBOARD = DASHBOARD_MODE === 'mock'
export const DASHBOARD_MODE_LABEL = IS_MOCK_DASHBOARD ? '合成演示模式' : '真实业务模式'

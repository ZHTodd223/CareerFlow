/** 系统设置模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const SETTINGS_MODE = resolvePageMode(
  import.meta.env.VITE_SETTINGS_MODE,
  'VITE_SETTINGS_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_SETTINGS = SETTINGS_MODE === 'mock'
export const SETTINGS_MODE_LABEL = IS_MOCK_SETTINGS ? '合成演示模式' : '真实配置模式'

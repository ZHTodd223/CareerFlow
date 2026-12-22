/** 编译期模式开关：默认跟随真实助手模式；.env.mock 显式切到演示。 */
const rawMode = (import.meta.env.VITE_RESUME_MODE ?? import.meta.env.VITE_ASSISTANT_MODE ?? 'real')
  .trim()
  .toLowerCase()

if (rawMode !== 'real' && rawMode !== 'mock') {
  throw new Error(`未知的 VITE_RESUME_MODE：${rawMode}（只支持 real 或 mock）`)
}

export const RESUME_MODE: 'real' | 'mock' = rawMode
export const IS_MOCK_RESUME = RESUME_MODE === 'mock'
export const RESUME_MODE_LABEL = IS_MOCK_RESUME ? '演示模式' : '真实模式'

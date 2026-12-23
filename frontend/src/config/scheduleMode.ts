/** 编译期模式开关：默认跟随真实助手模式，显式 VITE_SCHEDULE_MODE=mock 或 .env.mock 才启用演示。 */
const rawMode = (import.meta.env.VITE_SCHEDULE_MODE ?? import.meta.env.VITE_ASSISTANT_MODE ?? 'real')
  .trim()
  .toLowerCase()

if (rawMode !== 'real' && rawMode !== 'mock') {
  throw new Error(`未知的日程模式：${rawMode}（只支持 real 或 mock）`)
}

export const SCHEDULE_MODE: 'real' | 'mock' = rawMode
export const IS_MOCK_SCHEDULE = SCHEDULE_MODE === 'mock'
export const SCHEDULE_MODE_LABEL = IS_MOCK_SCHEDULE ? '演示模式' : '真实模式'

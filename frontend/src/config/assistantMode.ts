/** 编译期模式开关：正常运行默认 real；只有显式 VITE_ASSISTANT_MODE=mock 才启用演示。 */
const rawMode = (import.meta.env.VITE_ASSISTANT_MODE ?? 'real').trim().toLowerCase()

if (rawMode !== 'real' && rawMode !== 'mock') {
  throw new Error(`未知的 VITE_ASSISTANT_MODE：${rawMode}（只支持 real 或 mock）`)
}

export const ASSISTANT_MODE = rawMode
export const IS_MOCK_ASSISTANT = ASSISTANT_MODE === 'mock'
export const ASSISTANT_MODE_LABEL = IS_MOCK_ASSISTANT ? '演示模式' : '真实 Agent'

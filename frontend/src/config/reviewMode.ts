/** 求职复盘模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
const rawMode = (import.meta.env.VITE_REVIEW_MODE ?? import.meta.env.VITE_ASSISTANT_MODE ?? 'real')
  .trim()
  .toLowerCase()

if (rawMode !== 'real' && rawMode !== 'mock') {
  throw new Error(`未知的求职复盘模式：${rawMode}（只支持 real 或 mock）`)
}

export const REVIEW_MODE: 'real' | 'mock' = rawMode
export const IS_MOCK_REVIEW = REVIEW_MODE === 'mock'
export const REVIEW_MODE_LABEL = IS_MOCK_REVIEW ? '合成演示模式' : '真实业务模式'

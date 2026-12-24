/** 编译期模式开关：正常运行默认 real；只有显式 VITE_ASSISTANT_MODE=mock 才启用演示。 */
import { parseMode } from './mode'

export const ASSISTANT_MODE = parseMode(import.meta.env.VITE_ASSISTANT_MODE, 'VITE_ASSISTANT_MODE')
export const IS_MOCK_ASSISTANT = ASSISTANT_MODE === 'mock'
export const ASSISTANT_MODE_LABEL = IS_MOCK_ASSISTANT ? '演示模式' : '真实 Agent'

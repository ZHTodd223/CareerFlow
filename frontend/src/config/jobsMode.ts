/** 岗位探索模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { ASSISTANT_MODE } from './assistantMode'
import { resolvePageMode } from './mode'

export const JOBS_MODE = resolvePageMode(
  import.meta.env.VITE_JOBS_MODE,
  'VITE_JOBS_MODE',
  ASSISTANT_MODE,
)
export const IS_MOCK_JOBS = JOBS_MODE === 'mock'

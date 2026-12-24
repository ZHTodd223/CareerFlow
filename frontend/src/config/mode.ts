/** 编译期 Real/Mock 模式解析：未显式设置时继承助手模式，非法值直接报错。 */
export type AppMode = 'real' | 'mock'

export function parseMode(
  raw: string | undefined,
  envName: string,
  fallback: AppMode = 'real',
): AppMode {
  const normalized = (raw ?? fallback).trim().toLowerCase()
  if (normalized !== 'real' && normalized !== 'mock') {
    throw new Error(`${envName} 只能是 real 或 mock`)
  }
  return normalized
}

export function resolvePageMode(
  raw: string | undefined,
  envName: string,
  assistantMode: AppMode,
): AppMode {
  return raw === undefined ? assistantMode : parseMode(raw, envName)
}

const DAY_MS = 86_400_000
const englishWeekdayFormatter = new Intl.DateTimeFormat('en-US', { weekday: 'long' })
const weekdayShortLabels = ['一', '二', '三', '四', '五', '六', '日']

export function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

export function startOfDay(date: Date): Date {
  const result = new Date(date)
  result.setHours(0, 0, 0, 0)
  return result
}

export function addDays(date: Date, amount: number): Date {
  const result = new Date(date)
  result.setDate(result.getDate() + amount)
  return result
}

export function startOfWeek(date: Date): Date {
  const result = startOfDay(date)
  const daysSinceMonday = (result.getDay() + 6) % 7
  return addDays(result, -daysSinceMonday)
}

export function toDateKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

export function parseDateKey(dateKey: string): Date {
  const [year, month, day] = dateKey.split('-').map(Number)
  return new Date(year, month - 1, day)
}

export function getWeekdayShort(date: Date): string {
  return weekdayShortLabels[(date.getDay() + 6) % 7]
}

export function getWeekdayLong(date: Date): string {
  return `周${getWeekdayShort(date)}`
}

export function formatHeroDate(date: Date): string {
  const weekday = englishWeekdayFormatter.format(date).toUpperCase()
  return `${weekday} · ${date.getMonth() + 1}月${date.getDate()}日`
}

export function getGreeting(date: Date): string {
  const hour = date.getHours()
  if (hour >= 5 && hour < 12) return '上午好，欢迎回来。'
  if (hour >= 12 && hour < 18) return '下午好，欢迎回来。'
  return '晚上好，欢迎回来。'
}

export function differenceInCalendarDays(dateKey: string, reference: Date): number {
  const target = parseDateKey(dateKey)
  const targetUtc = Date.UTC(target.getFullYear(), target.getMonth(), target.getDate())
  const referenceUtc = Date.UTC(reference.getFullYear(), reference.getMonth(), reference.getDate())
  return Math.round((targetUtc - referenceUtc) / DAY_MS)
}

export function formatEventTiming(
  dateKey: string,
  reference: Date,
  startTime: string,
  endTime: string,
): string {
  const diff = differenceInCalendarDays(dateKey, reference)
  let dayLabel = `${parseDateKey(dateKey).getMonth() + 1}月${parseDateKey(dateKey).getDate()}日`
  if (diff === 0) dayLabel = '今天'
  else if (diff === 1) dayLabel = '明天'
  else if (diff === 2) dayLabel = '后天'
  else if (diff === -1) dayLabel = '昨天'
  return `${dayLabel} · ${startTime}–${endTime}`
}

export function formatMonthDayWithWeekday(dateKey: string): string {
  const date = parseDateKey(dateKey)
  return `${date.getMonth() + 1}月${date.getDate()}日 · ${getWeekdayLong(date)}`
}

/** P6-B 搜索预填语义的 Vue 版本：只传一次性正向条件，不写长期偏好、不自动搜索。 */
import type { RecruitType } from '@/types/jobs'

const MAX_KEYWORD_CHARS = 200
const MAX_CITIES = 10
const RECRUIT_TYPES: RecruitType[] = ['intern', 'campus', 'social', 'full_time', 'part_time', 'other']

export interface JobSearchPrefill {
  keyword: string
  cities: string[]
  recruit_types: RecruitType[]
  suggestion_id: string
  rationale: string
}

let pendingJobSearchPrefill: JobSearchPrefill | null = null

/** 只接受 keyword/cities/recruit_types 三个正向字段；其它字段一律不读取。 */
export function setPendingJobSearchPrefill(input: {
  keyword?: string | null
  cities?: string[]
  recruit_types?: string[]
  suggestion_id?: string
  rationale?: string
}): boolean {
  const keyword = (input.keyword ?? '').trim().slice(0, MAX_KEYWORD_CHARS)
  const cities: string[] = []
  for (const raw of input.cities ?? []) {
    const city = (raw ?? '').trim()
    if (city && !cities.includes(city) && cities.length < MAX_CITIES) cities.push(city)
  }
  const recruitTypes: RecruitType[] = []
  for (const raw of input.recruit_types ?? []) {
    if (RECRUIT_TYPES.includes(raw as RecruitType) && !recruitTypes.includes(raw as RecruitType)) {
      recruitTypes.push(raw as RecruitType)
    }
  }
  if (!keyword && !cities.length && !recruitTypes.length) return false
  pendingJobSearchPrefill = {
    keyword,
    cities,
    recruit_types: recruitTypes,
    suggestion_id: (input.suggestion_id ?? '').slice(0, 32),
    rationale: (input.rationale ?? '').slice(0, 400),
  }
  return true
}

/** 岗位探索页只消费一次；消费后即清空，不进入 URL 或 localStorage。 */
export function takePendingJobSearchPrefill(): JobSearchPrefill | null {
  const value = pendingJobSearchPrefill
  pendingJobSearchPrefill = null
  return value
}

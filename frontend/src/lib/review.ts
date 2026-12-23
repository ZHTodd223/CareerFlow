/** P6-C7 求职复盘展示工具：只做文案/格式化，不在前端重算业务统计或证据校验。 */
import type { FeedbackSource } from '@/types/applications'
import type {
  ReviewEvidenceSource,
  ReviewRange,
  ReviewResumeSummary,
  ReviewRunResponse,
  ReviewStatus,
} from '@/types/review'

export const REVIEW_RANGE_OPTIONS: { value: ReviewRange; label: string; shortLabel: string }[] = [
  { value: '7d', label: '最近 7 天', shortLabel: '7 天' },
  { value: '30d', label: '最近 30 天', shortLabel: '30 天' },
  { value: 'all', label: '全部记录', shortLabel: '全部' },
]

export function reviewRangeLabel(range: ReviewRange): string {
  return REVIEW_RANGE_OPTIONS.find((item) => item.value === range)?.label ?? '统计范围'
}

export const REVIEW_STATUS_META: Record<ReviewStatus, { label: string; className: string; hint: string }> = {
  ok: {
    label: '已通过依据核对',
    className: 'border-[#BFE5D1] bg-[#F0FAF4] text-[#22784D]',
    hint: '结构化输出与证据逐字核对均通过；仍需结合自己的判断核对。',
  },
  needs_review: {
    label: '待人工核对',
    className: 'border-[#F0D7A6] bg-[#FFF8EA] text-[#8A641C]',
    hint: '有内容未通过依据核对或被剔除，警告已保留。',
  },
  insufficient_data: {
    label: '数据不足',
    className: 'border-[#DDE0EE] bg-[#F6F7FB] text-[#5B6078]',
    hint: '缺少真实反馈、个人总结或备注，未调用模型。',
  },
  failed: {
    label: '生成失败',
    className: 'border-[#F0CDCB] bg-[#FFF5F4] text-[#A74646]',
    hint: '模型调用或输出校验失败，原有记录未受影响。',
  },
}

export const REVIEW_FEEDBACK_SOURCE_LABELS: Record<FeedbackSource, string> = {
  recruiter: '招聘方反馈',
  self_review: '个人总结',
  unknown: '来源待核实',
}

export const REVIEW_FEEDBACK_SOURCE_HINTS: Record<FeedbackSource, string> = {
  recruiter: '招聘方明确说过的内容（邮件、拒信、面试口头反馈等）。',
  self_review: '我自己的判断与复盘，不代表招聘方结论。',
  unknown: '转述或无法确认来源，只能作为待核实的线索。',
}

export const REVIEW_FEEDBACK_SOURCE_BADGE: Record<FeedbackSource, string> = {
  recruiter: 'border-[#CFD3FA] bg-[#EEF0FF] text-[#4F46E5]',
  self_review: 'border-[#CDE7DB] bg-[#F0FAF5] text-[#237A54]',
  unknown: 'border-[#F0D7A6] bg-[#FFF8EA] text-[#8A641C]',
}

export const REVIEW_EVIDENCE_SOURCE_LABELS: Record<ReviewEvidenceSource, string> = {
  feedback: '反馈记录',
  status_history: '状态历史原因',
  job: '投递时的岗位快照',
  resume: '当前已确认简历',
  application: '投递备注',
}

export function evidenceKey(source: ReviewEvidenceSource, reference: string): string {
  return `${source}|${reference}`
}

export function reviewScopeKey(applicationIds: string[]): string {
  return [...new Set(applicationIds)].sort().join('|')
}

export function sameIdSet(left: string[], right: string[]): boolean {
  return reviewScopeKey(left) === reviewScopeKey(right)
}

export function formatResumeVersion(resume: ReviewResumeSummary | null): string {
  if (!resume) return '未确认简历'
  return `v${resume.version_number}`
}

/** 仅在展示时隐藏内部 UUID/引用键；服务端原始校验警告不改写、不删除。 */
export function displayIssue(text: string): string {
  let value = String(text ?? '')
  value = value.replace(/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/g, '所选记录')
  value = value.replace(/投递 所选记录（/g, '该投递（')
  value = value.replace(/#(?:status-\d+|job\.[a-z_]+|note)/g, '')
  value = value.replace(/\b(feedback|status_history|job|resume|application)\/([^\s，。；]+)/g, (_match, source: string) => {
    const labels: Record<string, string> = {
      feedback: '反馈',
      status_history: '状态历史',
      job: '岗位快照',
      resume: '简历',
      application: '投递备注',
    }
    return `${labels[source] ?? '记录'}证据`
  })
  return value
}

function clip(text: string, limit: number): string {
  const value = (text || '').replace(/\s+/g, ' ').trim()
  return value.length > limit ? `${value.slice(0, limit)}…` : value
}

/** 只生成提示词草稿文本；由 AssistantView 预填，绝不会自动发送或授权。 */
export function buildAssistantPlanPrompt(response: ReviewRunResponse, adviceIndex?: number): string {
  const analysis = response.review.analysis
  if (!analysis) return ''
  const advice =
    adviceIndex !== undefined && adviceIndex >= 0
      ? analysis.resume_advice[adviceIndex]
      : analysis.resume_advice[0]
  const parts: string[] = [
    '请结合我当前已确认的简历和这次求职复盘，帮我制定一份可执行的提升计划。',
  ]
  if (advice) {
    parts.push(`复盘建议：${clip(advice.advice, 110)}。`)
    if (advice.reason) parts.push(`原因：${clip(advice.reason, 70)}。`)
  } else if (analysis.hypotheses.length) {
    parts.push(`待验证的推测：${clip(analysis.hypotheses[0].statement, 120)}。`)
    parts.push(`可以这样验证：${clip(analysis.hypotheses[0].how_to_verify, 70)}。`)
  } else {
    parts.push(`本次复盘摘要：${clip(analysis.summary, 150)}。`)
  }
  parts.push('请分成阶段和目标，不要虚构我的经历；需要我补充信息时先提问。')
  return parts.join('').slice(0, 300)
}

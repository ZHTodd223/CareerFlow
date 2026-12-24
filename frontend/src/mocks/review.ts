/** P6-C7 求职复盘合成演示数据：仅用于 Mock 模式，不访问真实后端，也不代表任何真实记录。 */
import type { ApplicationStatus, FeedbackSource } from '@/types/applications'
import type { RecruitType } from '@/types/jobs'
import type {
  ReviewAnalysis,
  ReviewApplicationOption,
  ReviewEvidenceDetail,
  ReviewFeedbackItem,
  ReviewOverview,
  ReviewPreparation,
  ReviewRange,
  ReviewRunResponse,
  ReviewStatistics,
} from '@/types/review'

interface MockApplication {
  application_id: string
  job_title: string
  company: string
  cities: string[]
  status: ApplicationStatus
  created_at: string
  updated_at: string
  resume_confirmed_at: string | null
  note: string
  status_event_count: number
}

interface MockFeedback {
  feedback_id: string
  application_id: string
  source: FeedbackSource
  content: string
  related_status: ApplicationStatus | null
  occurred_at: string
  created_at: string
}

const STATUS_ORDER: ApplicationStatus[] = [
  'draft',
  'submitted',
  'interviewing',
  'offered',
  'rejected',
  'cancelled',
]

const MOCK_RESUME = {
  version_id: 'mock-resume-v3',
  version_number: 3,
  filename: '合成演示简历.pdf',
  confirmed_at: '',
  skill_count: 4,
  project_count: 2,
}

const OK_MESSAGE =
  'AI 复盘已通过结构与依据核对。这不代表结论一定正确，请结合自己的判断核对后使用。'
const DISCLAIMER =
  'AI 生成复盘，请核对。事实与假设分开列出；没有依据的内容不会出现在事实区。复盘不修改任何投递记录、反馈、简历或搜索偏好。'
const INSUFFICIENT_MESSAGE =
  '当前合成数据不足以做出有依据的复盘：所选投递只有系统流程记录，没有可用的真实反馈、个人总结或备注。'

function isoAgo(daysAgo: number, hoursAgo = 0): string {
  return new Date(Date.now() - daysAgo * 86400000 - hoursAgo * 3600000).toISOString()
}

function hashHex(value: string): string {
  let seed = 0x811c9dc5
  const parts: string[] = []
  for (let round = 0; round < 4; round += 1) {
    for (let index = 0; index < value.length; index += 1) {
      seed ^= value.charCodeAt(index) + round
      seed = Math.imul(seed, 0x01000193)
    }
    parts.push((seed >>> 0).toString(16).padStart(8, '0'))
  }
  return parts.join('').slice(0, 64)
}

export function createMockReviewStore() {
  let feedbackSequence = 10
  const confirmedAt = isoAgo(2)
  const resume = { ...MOCK_RESUME, confirmed_at: confirmedAt }
  const applications: MockApplication[] = [
    {
      application_id: 'mock-app-1',
      job_title: '后端开发实习生',
      company: '青禾合成科技',
      cities: ['杭州', '上海'],
      status: 'interviewing',
      created_at: isoAgo(2),
      updated_at: isoAgo(0, 6),
      resume_confirmed_at: confirmedAt,
      note: '合成记录：投递前已核对岗位描述。',
      status_event_count: 2,
    },
    {
      application_id: 'mock-app-2',
      job_title: '数据工程实习生',
      company: '星河合成数据',
      cities: ['上海'],
      status: 'rejected',
      created_at: isoAgo(5),
      updated_at: isoAgo(1, 3),
      resume_confirmed_at: isoAgo(8),
      note: '',
      status_event_count: 2,
    },
    {
      application_id: 'mock-app-3',
      job_title: '前端开发实习生',
      company: '远山合成网络',
      cities: ['杭州'],
      status: 'submitted',
      created_at: isoAgo(12),
      updated_at: isoAgo(10),
      resume_confirmed_at: confirmedAt,
      note: '',
      status_event_count: 1,
    },
    {
      application_id: 'mock-app-4',
      job_title: '测试开发实习生',
      company: '清泉合成软件',
      cities: ['南京'],
      status: 'draft',
      created_at: isoAgo(28),
      updated_at: isoAgo(27),
      resume_confirmed_at: confirmedAt,
      note: '',
      status_event_count: 0,
    },
    {
      application_id: 'mock-app-5',
      job_title: '平台开发实习生',
      company: '木棉合成信息',
      cities: ['杭州'],
      status: 'offered',
      created_at: isoAgo(40),
      updated_at: isoAgo(4),
      resume_confirmed_at: isoAgo(45),
      note: '',
      status_event_count: 3,
    },
  ]
  const feedbacks: MockFeedback[] = [
    {
      feedback_id: 'mock-feedback-1',
      application_id: 'mock-app-1',
      source: 'recruiter',
      content: '招聘方邮件：一面反馈不错，下周安排二面，请准备一个项目介绍。',
      related_status: 'interviewing',
      occurred_at: isoAgo(0, 6),
      created_at: isoAgo(0, 6),
    },
    {
      feedback_id: 'mock-feedback-2',
      application_id: 'mock-app-1',
      source: 'self_review',
      content: '个人复盘：项目介绍时技术选型讲得不够清楚，下次先讲约束再讲取舍。',
      related_status: null,
      occurred_at: isoAgo(1, 2),
      created_at: isoAgo(1, 2),
    },
    {
      feedback_id: 'mock-feedback-3',
      application_id: 'mock-app-2',
      source: 'recruiter',
      content: '招聘方邮件：岗位已招满，暂不推进后续流程，感谢投递。',
      related_status: 'rejected',
      occurred_at: isoAgo(1, 4),
      created_at: isoAgo(1, 4),
    },
    {
      feedback_id: 'mock-feedback-4',
      application_id: 'mock-app-2',
      source: 'unknown',
      content: '转述：据说这个团队今年的实习转正名额较少，来源无法确认。',
      related_status: null,
      occurred_at: isoAgo(2, 1),
      created_at: isoAgo(2, 1),
    },
    {
      feedback_id: 'mock-feedback-5',
      application_id: 'mock-app-3',
      source: 'self_review',
      content: '个人总结：前端岗位的投递材料里项目描述偏后端，可以在下次投递前调整表述。',
      related_status: null,
      occurred_at: isoAgo(9),
      created_at: isoAgo(9),
    },
    {
      feedback_id: 'mock-feedback-6',
      application_id: 'mock-app-5',
      source: 'recruiter',
      content: '招聘方邮件：面试通过，已发放实习 Offer。',
      related_status: 'offered',
      occurred_at: isoAgo(4),
      created_at: isoAgo(4),
    },
  ]

  function appById(id: string): MockApplication | undefined {
    return applications.find((item) => item.application_id === id)
  }

  function feedbacksFor(id: string): MockFeedback[] {
    return feedbacks.filter((item) => item.application_id === id)
  }

  function hasUsableEvidence(app: MockApplication): boolean {
    return feedbacksFor(app.application_id).length > 0 || Boolean(app.note.trim())
  }

  function applicationOptions(): ReviewApplicationOption[] {
    return applications.map((app) => ({
      ...app,
      feedback_count: feedbacksFor(app.application_id).length,
      has_usable_evidence: hasUsableEvidence(app),
    }))
  }

  function feedbackItems(): ReviewFeedbackItem[] {
    return feedbacks
      .map((row) => {
        const app = appById(row.application_id)
        if (!app) return null
        return {
          feedback_id: row.feedback_id,
          application_id: row.application_id,
          job_title: app.job_title,
          company: app.company,
          application_status: app.status,
          source: row.source,
          content: row.content,
          related_status: row.related_status,
          occurred_at: row.occurred_at,
          created_at: row.created_at,
        } as ReviewFeedbackItem
      })
      .filter((item): item is ReviewFeedbackItem => item !== null)
      .sort((a, b) => (a.occurred_at < b.occurred_at ? 1 : -1))
  }

  function statisticsFor(apps: MockApplication[]): ReviewStatistics {
    const statusCounts: Record<string, number> = {}
    for (const status of STATUS_ORDER) statusCounts[status] = 0
    for (const app of apps) statusCounts[app.status] = (statusCounts[app.status] ?? 0) + 1
    const sourceCounts: Record<string, number> = { recruiter: 0, self_review: 0, unknown: 0 }
    let feedbackCount = 0
    let withoutFeedback = 0
    for (const app of apps) {
      const rows = feedbacksFor(app.application_id)
      feedbackCount += rows.length
      if (!rows.length) withoutFeedback += 1
      for (const row of rows) sourceCounts[row.source] = (sourceCounts[row.source] ?? 0) + 1
    }
    return {
      application_count: apps.length,
      status_counts: statusCounts,
      status_change_count: apps.reduce((total, app) => total + app.status_event_count, 0),
      feedback_count: feedbackCount,
      feedback_source_counts: sourceCounts,
      applications_without_feedback: withoutFeedback,
    }
  }

  function overview(range: ReviewRange): ReviewOverview {
    const now = new Date().toISOString()
    const days = range === '7d' ? 7 : range === '30d' ? 30 : null
    const rangeStart = days === null ? null : isoAgo(days)
    const filtered = days === null
      ? applications
      : applications.filter((app) => app.created_at >= (rangeStart as string) && app.created_at <= now)
    const raw = statisticsFor(filtered)
    return {
      range,
      range_start: rangeStart,
      range_end: now,
      generated_at: now,
      statistics: {
        application_count: raw.application_count,
        status_counts: raw.status_counts,
        interviewing_count: raw.status_counts.interviewing ?? 0,
        offered_count: raw.status_counts.offered ?? 0,
        feedback_count: raw.feedback_count,
        recruiter_feedback_count: raw.feedback_source_counts.recruiter ?? 0,
        feedback_source_counts: raw.feedback_source_counts,
        applications_without_feedback: raw.applications_without_feedback,
        status_change_count: raw.status_change_count,
      },
      applications: applicationOptions(),
      feedbacks: feedbackItems(),
      active_resume: resume,
      total_application_count: applications.length,
      warnings: ['当前为合成演示数据：所有企业、岗位、反馈与简历均为虚构，不代表任何真实记录。'],
      applications_truncated: false,
      feedbacks_truncated: false,
    }
  }

  function digestFor(ids: string[]): string {
    return hashHex(`${[...new Set(ids)].sort().join('|')}::${resume.version_id}::${resume.confirmed_at}`)
  }

  function preparation(ids: string[]): ReviewPreparation {
    const unique = [...new Set(ids)]
    const apps = unique.map(appById).filter((item): item is MockApplication => Boolean(item))
    if (!apps.length) throw new Error('请至少选择一条投递记录后再复盘。')
    const feedbackCount = apps.reduce((total, app) => total + feedbacksFor(app.application_id).length, 0)
    const usable = apps.reduce(
      (total, app) =>
        total + feedbacksFor(app.application_id).length + (app.note.trim() ? 1 : 0),
      0,
    )
    const insufficient = usable < 1
    return {
      application_ids: apps.map((app) => app.application_id),
      items: apps.map((app) => ({
        application_id: app.application_id,
        job_title: app.job_title,
        company: app.company,
        status: app.status,
        created_at: app.created_at,
        updated_at: app.updated_at,
        resume_confirmed_at: app.resume_confirmed_at,
        feedback_count: feedbacksFor(app.application_id).length,
        status_event_count: app.status_event_count,
        has_usable_evidence: hasUsableEvidence(app),
      })),
      active_resume: resume,
      consent_digest: digestFor(apps.map((app) => app.application_id)),
      application_count: apps.length,
      feedback_count: feedbackCount,
      status_history_count: apps.reduce((total, app) => total + app.status_event_count, 0),
      note_count: apps.filter((app) => app.note.trim()).length,
      usable_evidence_count: usable,
      insufficient_data: insufficient,
      insufficient_reason: insufficient ? INSUFFICIENT_MESSAGE : null,
      generated_at: new Date().toISOString(),
    }
  }

  function evidenceDetail(row: MockFeedback): ReviewEvidenceDetail {
    const app = appById(row.application_id)
    const labels: Record<FeedbackSource, string> = {
      recruiter: '招聘方明确反馈',
      self_review: '我的自行复盘',
      unknown: '来源未知',
    }
    const notes: string[] = []
    if (row.source === 'unknown') notes.push('来源未确认：只能作为线索，不能当作招聘方明确结论。')
    if (row.source === 'self_review') notes.push('这是个人复盘记录，不是招聘方结论。')
    return {
      source: 'feedback',
      reference: row.feedback_id,
      source_label: labels[row.source],
      record_title: '反馈记录',
      original_text: row.content,
      context_label: app ? `${app.company} · ${app.job_title}` : '合成记录',
      occurred_at: row.occurred_at,
      is_current_resume: false,
      note: notes.join('；'),
    }
  }

  function run(ids: string[], digest: string): ReviewRunResponse {
    const prep = preparation(ids)
    if (prep.consent_digest !== digest) {
      const error = new Error('授权后所选投递记录或当前已确认简历已发生变化，请重新核对并授权。')
      ;(error as Error & { code?: string }).code = 'review_input_changed'
      throw error
    }
    const now = new Date().toISOString()
    const apps = prep.items
      .map((item) => appById(item.application_id))
      .filter((item): item is MockApplication => Boolean(item))
    const statistics = statisticsFor(apps)
    const base = {
      application_ids: apps.map((app) => app.application_id),
      statistics,
      resume_confirmed_at: resume.confirmed_at,
      resume_version_notes: apps.map((app) =>
        app.resume_confirmed_at === resume.confirmed_at
          ? `投递《${app.job_title}》（${app.company}）记录使用的简历版本与当前已确认简历一致。`
          : `投递《${app.job_title}》（${app.company}）记录的简历确认时间与当前已确认简历不同：本次分析中的简历字段只代表当前版本，不能当作历史投递时使用的简历。`,
      ),
    }
    if (prep.insufficient_data) {
      return {
        review: {
          status: 'insufficient_data',
          message: INSUFFICIENT_MESSAGE,
          issues: ['所选投递没有可分析的真实反馈、个人总结或备注；系统自动写入的状态推进原因不计入分析素材。'],
          analysis: null,
          reviewed_at: null,
          disclaimer: DISCLAIMER,
          ...base,
        },
        consent_digest: digest,
        resume,
        is_current: true,
        stale_reasons: [],
        evidence: [],
        verified_at: now,
      }
    }
    const feedbacksForSelected = apps
      .map((app) => feedbacksFor(app.application_id))
      .flat()
      .filter((row) => row.source !== 'unknown')
    const first = feedbacksForSelected[0]
    const second = feedbacksForSelected[1]
    const evidenceRows = [first, second].filter((item): item is MockFeedback => Boolean(item))
    const findings: ReviewAnalysis['findings'] = []
    if (first) {
      findings.push({
        statement: '招聘方给出了明确的下一步信息，可以作为当前最直接的事实依据。',
        evidence: [{ source: 'feedback', reference: first.feedback_id, quote: first.content.slice(0, 18) }],
      })
    }
    if (second) {
      findings.push({
        statement: '已记录的反馈提到面试表达与项目介绍仍有改进空间。',
        evidence: [{ source: 'feedback', reference: second.feedback_id, quote: second.content.slice(0, 18) }],
      })
    }
    findings.push({
      statement: '当前已确认简历明确列出与目标岗位相关的项目与技能。',
      evidence: [{ source: 'resume', reference: 'profile.skills', quote: 'Python' }],
    })
    const analysis: ReviewAnalysis = {
      summary: '合成演示复盘：招聘方反馈较明确，个人总结指出了面试表达与项目呈现的改进方向。',
      findings,
      hypotheses: [
        {
          statement: '项目介绍时的技术选型表达，可能影响面试官对工程能力的判断。',
          basis: '个人复盘提到技术选型讲得不够清楚；这只是可能原因。',
          how_to_verify: '在下一场面试前做一次模拟项目介绍，请同伴从清晰度与取舍逻辑两方面反馈。',
        },
      ],
      resume_advice: [
        {
          advice: '把项目的技术选型整理成“约束—取舍—结果”的三句话结构，并在简历项目描述里补充可核对的量化结果。',
          reason: '个人复盘反馈提到项目介绍不够清楚。',
        },
      ],
      search_suggestions: [
        {
          suggestion_id: 'suggestion-1',
          keyword: '后端开发 实习生',
          cities: ['杭州'],
          recruit_types: ['intern' as RecruitType],
          rationale: '所选记录中已有面试推进，方向保持一致；仅生成正向筛选建议。',
          evidence: first
            ? [{ source: 'feedback', reference: first.feedback_id, quote: first.content.slice(0, 18) }]
            : [],
        },
      ],
      missing_information: ['招聘方尚未说明二面的考察重点，可以主动确认。'],
    }
    const evidence: ReviewEvidenceDetail[] = evidenceRows.map(evidenceDetail)
    evidence.push({
      source: 'resume',
      reference: 'profile.skills',
      source_label: '当前已确认简历',
      record_title: '技能',
      original_text: 'Python、SQL、FastAPI',
      context_label: '当前已确认简历 v3',
      occurred_at: resume.confirmed_at,
      is_current_resume: true,
      note: '只代表当前已确认简历，不能当作历史投递时使用的简历版本。',
    })
    return {
      review: {
        status: 'ok',
        message: OK_MESSAGE,
        analysis,
        issues: [],
        reviewed_at: now,
        disclaimer: DISCLAIMER,
        ...base,
      },
      consent_digest: digest,
      resume,
      is_current: true,
      stale_reasons: [],
      evidence,
      verified_at: now,
    }
  }

  function addFeedback(payload: {
    application_id: string
    content: string
    source: FeedbackSource
    related_status: ApplicationStatus | null
    occurred_at?: string
  }): void {
    const app = appById(payload.application_id)
    if (!app) throw new Error('投递记录不存在。')
    if (!payload.content.trim()) throw new Error('反馈内容不能为空。')
    feedbackSequence += 1
    const now = new Date().toISOString()
    feedbacks.push({
      feedback_id: `mock-feedback-${feedbackSequence}`,
      application_id: payload.application_id,
      source: payload.source,
      content: payload.content.trim(),
      related_status: payload.related_status,
      occurred_at: payload.occurred_at || now,
      created_at: now,
    })
  }

  return {
    resume,
    overview,
    preparation,
    run,
    addFeedback,
  }
}

import { DATA_SCOPE_META } from '@/data/assistant'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import {
  cloneApprovalFixture,
  cloneJobMatchItems,
  cloneMaterialDraft,
  cloneScheduleConflicts,
  MOCK_GENERIC_REPLY,
} from '@/mocks/assistant'
import { differenceInCalendarDays, pad2, toDateKey } from '@/lib/date'
import type {
  ApprovalBlock,
  ApprovalBusinessEvent,
  AssistantConversation,
  AssistantIconName,
  AuthorizationState,
  AuthorizationsByScope,
  ChatMessage,
  DataScope,
  HistoryGroup,
  HistoryGroupId,
  MessageBlock,
  ScenarioId,
} from '@/types/assistant'

export type BusinessScenarioId = Exclude<ScenarioId, 'general'>
export type AuthorizationUiDecision = 'allow' | 'deny'

export type ToolStepKind = 'job_search' | 'resume_match' | 'schedule_check' | 'application_summary' | 'resume_analysis' | 'email_check'

export interface ToolSpec {
  name: string
  icon: AssistantIconName
  description: string
  runningSummary: string
  completedSummary: string
}

export interface ScenarioSteps {
  scope: DataScope
  preAuthTools: ToolStepKind[]
  postAuthTools: ToolStepKind[]
}

export const SCENARIO_STEPS: Record<BusinessScenarioId, ScenarioSteps> = {
  job_search: {
    scope: 'resume',
    preAuthTools: ['job_search'],
    postAuthTools: ['resume_match'],
  },
  schedule_conflict: {
    scope: 'schedule',
    preAuthTools: [],
    postAuthTools: ['schedule_check'],
  },
  application_approval: {
    scope: 'applications',
    preAuthTools: [],
    postAuthTools: ['application_summary'],
  },
  resume_material: {
    scope: 'resume',
    preAuthTools: [],
    postAuthTools: ['resume_analysis'],
  },
  email_check: {
    scope: 'recruitment_emails',
    preAuthTools: [],
    postAuthTools: ['email_check'],
  },
}

const TOOL_SPECS: Record<ToolStepKind, ToolSpec> = {
  job_search: {
    name: '岗位搜索',
    icon: 'search',
    description: '在本地演示岗位库中按方向与城市筛选，不访问任何招聘平台。',
    runningSummary: '正在检索演示岗位库…',
    completedSummary: '在演示岗位库中检索到 3 个相关岗位，保留 2 个方向相近的样本。',
  },
  resume_match: {
    name: '简历匹配核对',
    icon: 'resume',
    description: '将已授权的简历摘要与演示岗位要求逐项对照；不计算真实分数。',
    runningSummary: '正在对照演示岗位要求与简历摘要…',
    completedSummary: '对照了 2 个演示岗位，整理了匹配依据与待核对条件。',
  },
  schedule_check: {
    name: '日程检查',
    icon: 'calendar',
    description: '在演示日程中检查面试、笔试与其他安排的时间重叠。',
    runningSummary: '正在检查演示日程…',
    completedSummary: '检查了 3 个演示日程，发现 1 处时间重叠。',
  },
  application_summary: {
    name: '投递记录核对',
    icon: 'application',
    description: '核对演示投递记录、草稿状态与关联材料版本。',
    runningSummary: '正在核对演示投递记录与材料版本…',
    completedSummary: '找到 1 条待确认的模拟投递，关联材料版本为 v2。',
  },
  resume_analysis: {
    name: '简历解析',
    icon: 'resume',
    description: '读取本次对话已授权的简历摘要，梳理优势与待核对项。',
    runningSummary: '正在梳理已授权的简历摘要…',
    completedSummary: '梳理出 3 项可复用优势与 3 项待核对内容。',
  },
  email_check: {
    name: '招聘邮件核对',
    icon: 'email',
    description: '在演示招聘邮件事件中整理面试时间与形式，不访问真实邮箱。',
    runningSummary: '正在核对演示招聘邮件事件…',
    completedSummary: '核对了 2 封演示招聘邮件，提取出 1 项待确认的面试安排。',
  },
}

export const RESUME_ANALYSIS_SUMMARY = [
  '我已根据本次对话授权的简历摘要完成了初步梳理：',
  '',
  '- **优势**：有 Java 与 Spring Boot 项目经历，课程项目覆盖数据库和接口开发，目标方向比较清晰。',
  '- **待补充**：项目成果中的量化信息较少，作品集链接尚未提供，部分技能需要补充熟练程度说明。',
].join('\n')

export const EMAIL_SUMMARY = [
  '从**演示招聘邮件**中整理出 1 项待确认安排：',
  '',
  '- **面试时间**：周四 10:30–11:15（演示）',
  '- **面试形式**：视频面试 · 链接待确认',
  '- **需要核对**：是否与现有日程冲突、是否需要回复确认',
  '',
  '> 仅读取了本次对话授权的演示招聘邮件事件，未访问真实邮箱。',
].join('\n')

export const PROGRESS_SUMMARY_TEXT = '从**演示投递记录**来看，目前有 **3 条面试进行中**、**1 条草稿等待确认**。下面这条模拟投递需要你完成人工审批。'
export const APPROVAL_NOTICE_TEXT = '这条申请需要你明确确认。请选择“确认模拟投递”或“拒绝投递”；**此操作不会向企业发送真实简历或邮件**。'
export const APPROVAL_ALREADY_DECIDED_TEXT = '这条模拟投递在本对话中已经完成审批，我不会再次开放同一事项的审批。下面展示已记录的结果。'

export function detectScenario(prompt: string): ScenarioId {
  const text = prompt.trim().toLowerCase()
  if (!text) return 'general'
  if (/(招聘.?邮件|邮件.*(面试|安排|事件)|整理.*邮件)/.test(text)) return 'email_check'
  if (/(模拟投递|投递申请|模拟申请|发起.*(投递|申请)|审批.*投递|回顾.*(求职|投递)|投递.*(进展|情况|复盘)|求职进展)/.test(text)) return 'application_approval'
  if (/(日程|时间冲突|面试.*冲突|冲突.*(面试|时间)|面试.*(时间|安排)|笔试.*(时间|安排)|时间安排|冲突检查|撞了|检查.*(面试|笔试|安排))/.test(text)) return 'schedule_conflict'
  if (/(简历|求职信|自荐信|材料|优势|不足|岗位匹配)/.test(text)) return 'resume_material'
  if (/(岗位|实习机会|找工作|职位|求职机会|探索.*岗位|寻找.*(实习|工作|岗位)|找.*(实习|工作|岗位)|推荐.*(实习|岗位)|筛选.*(实习|岗位)|搜索.*(岗位|实习))/.test(text)) return 'job_search'
  return 'general'
}

export function getToolSpec(kind: ToolStepKind): ToolSpec {
  return TOOL_SPECS[kind]
}

export function getScenarioIntro(scenario: ScenarioId): string {
  if (scenario === 'general') return MOCK_GENERIC_REPLY
  switch (scenario) {
    case 'job_search':
      return '我先在**演示岗位库**中检索实习岗位，确认可选范围后再请求读取与你相关的数据。'
    case 'schedule_conflict':
      return '我会用演示日程核对时间是否重叠。读取你的日程前，需要你单独授权。'
    case 'resume_material':
      return '我可以先读取你的简历，梳理优势与待核对项，再起草一份材料；简历数据需要你单独授权。'
    case 'application_approval':
      return '我先核对演示中的投递记录与材料版本，再生成需要你确认的模拟投递申请。'
    case 'email_check':
      return '我会先检查演示招聘邮件事件中的时间与安排，邮件内容需要你单独授权。'
  }
}

export function getGrantedContinuationIntro(scenario: ScenarioId, scope: DataScope): string {
  const label = DATA_SCOPE_META[scope].label
  if (scenario === 'job_search') {
    return `已获得本次对话的${label}读取授权，接下来把演示岗位要求与简历摘要逐项对照。`
  }
  if (scenario === 'schedule_conflict') {
    return `已获得本次对话的${label}读取授权，接下来检查演示日程中的时间重叠。`
  }
  if (scenario === 'application_approval') {
    return `已获得本次对话的${label}读取授权，接下来核对演示草稿与关联材料版本。`
  }
  if (scenario === 'resume_material') {
    return `已获得本次对话的${label}读取授权，接下来梳理简历要点并起草演示材料。`
  }
  return `已获得本次对话的${label}读取授权，接下来整理演示邮件中的面试安排。`
}

export function getDeniedContinuationText(scope: DataScope): string {
  const label = DATA_SCOPE_META[scope].label
  return [
    `已收到你的决定：本次对话不会读取「${label}」，也不会继续生成依赖该数据的演示结果。`,
    '',
    '你可以继续提问其他不依赖这份数据的任务，或在下方“上下文与授权”中重新允许后，再发起相关场景。',
  ].join('\n')
}

export function getAlreadyDeniedText(scope: DataScope): string {
  const label = DATA_SCOPE_META[scope].label
  return [
    `本次对话此前已拒绝读取「${label}」，因此这次不会继续读取，也不会生成依赖该数据的结果。`,
    '',
    '你可以在下方“上下文与授权”中重新允许对应数据，然后再发起这个演示场景。',
  ].join('\n')
}

export function getRevokedDuringTaskText(scope: DataScope): string {
  const label = DATA_SCOPE_META[scope].label
  return [
    `检测到「${label}」的授权已在本次处理过程中被撤销，因此后续依赖该数据的步骤已停止。`,
    '',
    '已经展示的历史内容仍保留在对话中；撤销授权不会删除或改写这些历史结果。如需继续，请重新授权后再发起任务。',
  ].join('\n')
}

export function getAuthorizationChangedText(scope: DataScope): string {
  const label = DATA_SCOPE_META[scope].label
  return [
    `检测到「${label}」的授权在本次处理过程中发生了变化，为避免使用过期授权，后续步骤已停止。`,
    '',
    '已经展示的历史内容仍保留在对话中。如需继续，请基于当前授权重新发起任务。',
  ].join('\n')
}

export function getAuthorizationRequiredAgainText(scope: DataScope): string {
  const label = DATA_SCOPE_META[scope].label
  return [
    `执行这个任务需要重新确认「${label}」的读取授权：当前对话没有有效的授权记录。`,
    '',
    '请在下方授权卡片中重新选择；没有授权前不会读取对应数据。',
  ].join('\n')
}

export function getClosingText(scenario: ScenarioId): string {
  switch (scenario) {
    case 'job_search':
      return '以上就是本次**演示匹配**的结果。请先核对岗位的待核对条件，再决定下一步。'
    case 'schedule_conflict':
      return '建议先核对两个事项的到场要求，再联系相关方调整。**我不会自动修改你的日程**。'
    case 'application_approval':
      return '审批结果只会记录在当前演示会话中，不会向企业发送真实简历或邮件。'
    case 'resume_material':
      return '这份草稿尚未保存或导出。请逐项核对事实依据与待确认内容。'
    case 'email_check':
      return '以上是演示招聘邮件的整理结果，请核对时间与形式后再决定是否更新日程。'
    default:
      return ''
  }
}

export { MOCK_APPROVAL_KEY } from '@/mocks/assistant'

export function getApprovalResultText(decision: 'approved' | 'rejected'): string {
  return decision === 'approved'
    ? '已记录为模拟投递确认（演示）。本次操作不会向企业发送真实简历或邮件。'
    : '已拒绝本次模拟投递，未执行任何提交。'
}

export function applyApprovalDecision(
  block: ApprovalBlock,
  decision: 'approved' | 'rejected',
  time: string,
  eventId: string,
): ApprovalBusinessEvent | null {
  if (block.status !== 'pending') return null
  block.status = decision
  block.decidedAt = time
  block.resultNote = getApprovalResultText(decision)
  return {
    id: eventId,
    type: 'approval',
    approvalId: block.approvalKey,
    blockId: block.id,
    decision,
    createdAt: time,
  }
}

/**
 * Returns the recorded decision for a simulated business approval, if any.
 * A decided approval can only be decided once per conversation.
 */
export function findApprovalDecision(
  conversation: AssistantConversation,
  approvalKey: string,
): ApprovalBusinessEvent | undefined {
  return conversation.events.find(
    (event): event is ApprovalBusinessEvent => event.type === 'approval' && event.approvalId === approvalKey,
  )
}

export function createPendingApprovalBlock(id: string, approvalKey: string) {
  return {
    id,
    type: 'approval' as const,
    approvalKey,
    ...cloneApprovalFixture(),
    status: 'pending' as const,
  }
}

/** Replays an already decided approval as a read-only card. */
export function applyRecordedApprovalDecision(block: ApprovalBlock, event: ApprovalBusinessEvent): boolean {
  if (block.status !== 'pending') return false
  block.status = event.decision
  block.decidedAt = event.createdAt
  block.resultNote = getApprovalResultText(event.decision)
  return true
}

export function createDecidedApprovalBlock(id: string, approvalKey: string, decision: 'approved' | 'rejected', decidedAt: string) {
  return {
    ...createPendingApprovalBlock(id, approvalKey),
    status: decision,
    decidedAt,
    resultNote: getApprovalResultText(decision),
  }
}

export function createJobMatchesBlock(id: string) {
  return { id, type: 'job_matches' as const, items: cloneJobMatchItems() }
}

export function createScheduleBlock(id: string) {
  return { id, type: 'schedule_conflicts' as const, conflicts: cloneScheduleConflicts() }
}

export function createMaterialDraftBlock(id: string, version = 'v1 · 演示') {
  return { id, type: 'material_draft' as const, ...cloneMaterialDraft(version) }
}

export function getAuthorizedScopeCount(authorizations: AuthorizationsByScope): number {
  return Object.values(authorizations).filter((item) => item.status === 'authorized').length
}

export function formatClockTime(iso: string): string {
  const date = new Date(iso)
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

export function groupConversationsByRecency(conversations: AssistantConversation[], now: Date): HistoryGroup[] {
  const groups: Array<{ id: HistoryGroupId; label: string }> = [
    { id: 'today', label: '今天' },
    { id: 'yesterday', label: '昨天' },
    { id: 'week', label: '最近 7 天' },
    { id: 'earlier', label: '更早' },
  ]
  const sorted = [...conversations].sort((first, second) => second.updatedAt.localeCompare(first.updatedAt))
  const result = groups.map((group) => ({ ...group, conversations: [] as AssistantConversation[] }))
  for (const conversation of sorted) {
    const daysAgo = -differenceInCalendarDays(toDateKey(new Date(conversation.updatedAt)), now)
    let groupId: HistoryGroupId = 'earlier'
    if (daysAgo <= 0) groupId = 'today'
    else if (daysAgo === 1) groupId = 'yesterday'
    else if (daysAgo <= 7) groupId = 'week'
    result.find((group) => group.id === groupId)?.conversations.push(conversation)
  }
  return result.filter((group) => group.conversations.length > 0)
}

function blockSearchText(block: MessageBlock): string {
  switch (block.type) {
    case 'text':
      return block.content
    case 'tool':
      return `${block.name} ${block.summary} ${block.description}`
    case 'authorization':
      return `${DATA_SCOPE_META[block.scope].label} ${DATA_SCOPE_META[block.scope].description}`
    case 'approval':
      return `${block.jobTitle} ${block.company} ${block.location} ${block.materialVersion} ${block.resultNote ?? ''}`
    case 'job_matches':
      return block.items
        .map((item) => `${item.title} ${item.company} ${item.location} ${item.skills.join(' ')} ${item.basis.join(' ')} ${item.checks.join(' ')}`)
        .join(' ')
    case 'schedule_conflicts':
      return block.conflicts.map((item) => `${item.title} ${item.items.join(' ')} ${item.timeRange} ${item.suggestion}`).join(' ')
    case 'material_draft':
      return `${block.materialType} ${block.version} ${block.factualBasis.join(' ')} ${block.itemsToVerify.join(' ')} ${block.preview}`
    case 'structured_result':
      return `${block.title} ${block.items.map((item) => `${item.title} ${item.subtitle ?? ''} ${item.lines.join(' ')}`).join(' ')} ${block.note ?? ''}`
  }
}

export function getConversationSearchText(conversation: AssistantConversation): string {
  const parts: string[] = [conversation.title]
  for (const message of conversation.messages) {
    for (const block of message.blocks) parts.push(blockSearchText(block))
  }
  return parts.join(' ').toLowerCase()
}

export function filterConversations(conversations: AssistantConversation[], query: string): AssistantConversation[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (tokens.length === 0) return conversations
  return conversations.filter((conversation) => {
    const text = getConversationSearchText(conversation)
    return tokens.every((token) => text.includes(token))
  })
}

function authorizationStatusLabel(status: AuthorizationState['status']): string {
  if (status === 'authorized') return '已允许'
  if (status === 'denied') return '已拒绝'
  if (status === 'pending') return '待确认'
  return '未授权'
}

export function formatMessageAsText(message: ChatMessage, authorizations?: AuthorizationsByScope): string {
  const sections: string[] = []
  for (const block of message.blocks) {
    switch (block.type) {
      case 'text':
        if (block.content.trim()) sections.push(block.content)
        break
      case 'tool':
        sections.push([
          `【工具】${block.name}（${block.status === 'running' ? '执行中' : block.status === 'failed' ? '失败' : '已完成'}）`,
          `结果摘要：${block.summary}`,
          ...(block.error ? [`异常：${block.error}`] : []),
        ].join('\n'))
        break
      case 'authorization':
        if (authorizations) {
          const auth = authorizations[block.scope]
          sections.push([
            `【数据授权】${DATA_SCOPE_META[block.scope].label}：${authorizationStatusLabel(auth.status)}`,
            `用途：${auth.purpose}`,
            `范围：${auth.scopeNote}`,
          ].join('\n'))
        }
        break
      case 'approval':
        sections.push([
          `【模拟投递审批】${block.jobTitle} · ${block.company}（${block.materialVersion}）`,
          `状态：${block.status === 'pending' ? '待审批' : block.status === 'approved' ? (IS_MOCK_ASSISTANT ? '已确认（演示）' : '已确认（模拟）') : '已拒绝'}`,
          ...(block.resultNote ? [block.resultNote] : []),
          '提示：此操作不会向企业发送真实简历或邮件。',
        ].join('\n'))
        break
      case 'job_matches':
        sections.push([
          `【岗位匹配结果${IS_MOCK_ASSISTANT ? '（演示）' : ''}】`,
          ...block.items.map((item, index) => [
            `${index + 1}. ${item.title} · ${item.company} · ${item.location}`,
            `技能要求：${item.skills.join('、')}`,
            `匹配依据：${item.basis.join('；')}`,
            `待核对：${item.checks.join('；')}`,
          ].join('\n')),
        ].join('\n'))
        break
      case 'schedule_conflicts':
        sections.push([
          `【日程冲突检查${IS_MOCK_ASSISTANT ? '（演示）' : ''}】`,
          ...block.conflicts.map((conflict) => [
            `${conflict.title}（${conflict.items.join(' / ')}）`,
            `时间区间：${conflict.timeRange}`,
            `处理建议：${conflict.suggestion}`,
          ].join('\n')),
        ].join('\n'))
        break
    case 'material_draft':
        sections.push([
          `【材料草稿结果${IS_MOCK_ASSISTANT ? '（演示）' : ''}】`,
          `材料类型：${block.materialType}`,
          `版本：${block.version}`,
          `事实依据：${block.factualBasis.join('；')}`,
          `待核对：${block.itemsToVerify.join('；')}`,
          '',
          block.preview,
        ].join('\n'))
        break
      case 'structured_result':
        sections.push([
          `【${block.title}】`,
          ...block.items.map((item, index) => [
            `${index + 1}. ${item.title}${item.subtitle ? ` · ${item.subtitle}` : ''}`,
            ...item.lines,
          ].join('\n')),
          ...(block.note ? [block.note] : []),
        ].join('\n'))
        break
    }
  }
  return sections.join('\n\n').trim()
}

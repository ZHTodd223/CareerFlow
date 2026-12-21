import { DATA_SCOPE_META, DATA_SCOPE_ORDER } from '@/data/assistant'
import type {
  ApprovalBlock,
  AssistantConversation,
  AssistantWorkspaceState,
  AuthorizationBusinessEvent,
  AuthorizationDecision,
  AuthorizationState,
  AuthorizationsByScope,
  ChatMessage,
  DataScope,
  JobMatchItem,
  MaterialDraftBlock,
  ScheduleConflictItem,
  ScenarioId,
  ToolRunBlock,
} from '@/types/assistant'

export const JOB_MATCH_ITEMS: JobMatchItem[] = [
  {
    id: 'mock-job-java-backend',
    title: 'Java 后端实习生（演示）',
    company: '青禾科技有限公司（演示）',
    location: '杭州 · 混合办公',
    skills: ['Java 基础', 'Spring Boot', 'SQL'],
    basis: ['简历中的项目经历包含 Java 与 Spring Boot 实践', '课程项目覆盖数据库与接口开发', '求职方向与岗位名称一致'],
    checks: ['确认每周可到岗天数与实习周期', '核对岗位原文件中的学历、届次与截止日期'],
  },
  {
    id: 'mock-job-data-backend',
    title: '后端开发实习生（演示）',
    company: '星河数据有限公司（演示）',
    location: '上海 · 现场办公',
    skills: ['Java', 'MySQL', 'Linux 基础'],
    basis: ['数据库与后端接口项目可作为作品素材', '已授权简历中的技能标签与岗位要求有交集', '上海在期望城市范围内'],
    checks: ['确认是否接受现场办公与通勤安排', '进一步核对项目细节与技能熟练程度'],
  },
]

export const SCHEDULE_CONFLICTS: ScheduleConflictItem[] = [
  {
    id: 'mock-schedule-conflict-1',
    title: 'Java 技术面试与在线笔试时间重叠',
    items: ['Java 技术面试（演示）', '在线笔试（演示）'],
    timeRange: '周三 14:00–15:00 与 周三 14:30–15:30',
    suggestion: '建议先确认两项安排是否必须同时参加；可尝试将面试调整至 16:00 后，或将笔试顺延至另一时段。演示不会自动修改任何日程。',
  },
]

export const MATERIAL_DRAFT: Omit<MaterialDraftBlock, 'id' | 'type'> = {
  materialType: '求职信草稿',
  version: 'v1 · 演示',
  factualBasis: [
    '已授权简历中的 Java / Spring Boot 项目经历',
    '已授权简历中的课程项目与数据库实践',
    '目标岗位的演示 JD 中的岗位名称与技能关键词',
  ],
  itemsToVerify: [
    '项目成果中的具体数字与个人贡献是否准确',
    '是否愿意补充可公开的作品集链接',
    '到岗时间与实习周期是否与岗位要求一致',
  ],
  preview: '尊敬的招聘团队：您好！我是一名希望在后端开发方向持续成长的求职者，在学习与项目中积累了 Java、Spring Boot 与数据库相关经验。期待有机会进一步介绍我的项目实践，并了解岗位的成长空间。',
}

export const MOCK_APPROVAL_KEY = 'approval-application-backend-intern'

export const APPROVAL_FIXTURE: Omit<ApprovalBlock, 'id' | 'type' | 'status' | 'approvalKey'> = {
  jobTitle: 'Java 后端实习生（演示）',
  company: '青禾科技有限公司（演示）',
  location: '杭州',
  materialVersion: 'v2 · 演示材料',
}

export const SCENARIO_AUTH_PURPOSE: Partial<Record<ScenarioId, string>> = {
  job_search: '提取已确认简历中的技能、项目与求职意向，用于和演示岗位要求逐项对照。',
  resume_material: '读取简历摘要，梳理优势与待核对项，并起草一份演示材料。',
  schedule_conflict: '读取演示日程，检查面试、笔试与其他安排是否重叠，并给出调整建议。',
  application_approval: '核对演示投递记录、草稿状态与关联材料版本，确认待审批的模拟投递申请。',
  email_check: '读取演示招聘邮件事件，核对面试与笔试安排并整理待确认事项。',
}

export function createInitialAuthorizations(): AuthorizationsByScope {
  const authorizations = {} as AuthorizationsByScope
  for (const scope of DATA_SCOPE_ORDER) {
    const meta = DATA_SCOPE_META[scope]
    authorizations[scope] = {
      scope,
      status: 'none',
      purpose: meta.purpose,
      scopeNote: meta.scopeNote,
      revision: 0,
    }
  }
  return authorizations
}

export function cloneJobMatchItems(): JobMatchItem[] {
  return JOB_MATCH_ITEMS.map((item) => ({
    ...item,
    skills: [...item.skills],
    basis: [...item.basis],
    checks: [...item.checks],
  }))
}

export function cloneScheduleConflicts(): ScheduleConflictItem[] {
  return SCHEDULE_CONFLICTS.map((conflict) => ({
    ...conflict,
    items: [...conflict.items],
  }))
}

export function cloneMaterialDraft(version = MATERIAL_DRAFT.version): Omit<MaterialDraftBlock, 'id' | 'type'> {
  return {
    ...MATERIAL_DRAFT,
    version,
    factualBasis: [...MATERIAL_DRAFT.factualBasis],
    itemsToVerify: [...MATERIAL_DRAFT.itemsToVerify],
  }
}

export function cloneApprovalFixture(): Omit<ApprovalBlock, 'id' | 'type' | 'status' | 'approvalKey'> {
  return { ...APPROVAL_FIXTURE }
}

export const MOCK_GENERIC_REPLY = [
  '当前是**演示模式**，这句话没有命中预设的 Mock 业务场景，所以不会调用真实模型，也不会产生真实业务结果。',
  '',
  '你可以试试下面这些演示指令：',
  '- 帮我寻找适合的实习机会',
  '- 分析我的简历，了解我的优势与不足',
  '- 帮我检查近期日程是否有冲突',
  '- 帮我回顾近期的求职进展',
  '- 发起一个模拟投递申请',
  '- 整理招聘邮件中的面试安排',
].join('\n')

function minutesAgo(now: Date, minutes: number): string {
  return new Date(now.getTime() - minutes * 60_000).toISOString()
}

function earlier(iso: string, minutes: number): string {
  return new Date(new Date(iso).getTime() - minutes * 60_000).toISOString()
}

function authorizedState(scope: DataScope, decidedAt: string): AuthorizationState {
  const meta = DATA_SCOPE_META[scope]
  return {
    scope,
    status: 'authorized',
    purpose: meta.purpose,
    scopeNote: meta.scopeNote,
    requestedAt: earlier(decidedAt, 1),
    decidedAt,
    revision: 1,
  }
}

function authorizationEvent(
  id: string,
  scope: DataScope,
  decision: AuthorizationDecision | 'revoked',
  createdAt: string,
): AuthorizationBusinessEvent {
  return { id, type: 'authorization', scope, decision, createdAt }
}

function message(
  id: string,
  role: 'user' | 'assistant',
  createdAt: string,
  status: 'generating' | 'complete' | 'failed' | 'cancelled',
  blocks: ChatMessage['blocks'],
  extra: Partial<Pick<ChatMessage, 'retryContext' | 'errorMessage'>> = {},
): ChatMessage {
  return { id, role, createdAt, status, blocks, ...extra }
}

function completedTool(id: string, name: string, icon: ToolRunBlock['icon'], description: string, summary: string): ToolRunBlock {
  return { id, type: 'tool', name, icon, description, status: 'completed', summary }
}

function seedConversation(
  conversation: Omit<AssistantConversation, 'events'> & { events?: AssistantConversation['events'] },
): AssistantConversation {
  return { ...conversation, events: conversation.events ?? [] }
}

const seedJobText = [
  '我先在**演示岗位库**里筛选了杭州和上海的 Java 后端实习岗位，并结合你已授权的简历摘要整理了匹配依据。下面只展示与你方向相近的样例，不计算真实匹配分数。',
].join('\n')

const seedJobNextSteps = [
  '### 下一步建议',
  '1. 先核对下方列出的“待核对条件”，再决定是否继续了解岗位。',
  '2. 如需进一步比较，可以让我围绕某一个岗位整理**准备清单**。',
  '',
  '> 本结果为演示数据，不代表真实招聘需求或真实匹配结论。',
].join('\n')

const seedReviewText = [
  '我根据已授权的**演示投递记录**，把近期进展整理成了一版复盘：',
  '',
  '| 阶段 | 数量 | 需要关注 |',
  '| --- | ---: | --- |',
  '| 已投递 | 5 | 2 条已超过 7 天，建议跟进 |',
  '| 面试中 | 3 | 1 场待确认时间冲突 |',
  '| 已结束 | 2 | 可整理复盘笔记 |',
  '',
  '**近期重点**',
  '- 先处理日程冲突，再确认待审批的模拟投递。',
  '- 对超过一周未更新的投递，准备一条简短跟进消息。',
  '',
  '> 以上数字均为演示数据，不代表真实投递统计。',
].join('\n')

const keywordText = [
  '可以把关键词分成**岗位名称**、**能力方向**和**排除词**三组，先扩大覆盖，再用筛选条件收窄范围。',
  '',
  '```text',
  '岗位名称：产品实习 / 产品助理 / 产品运营实习',
  '能力方向：用户研究 / 需求分析 / 原型设计 / 数据分析',
  '排除词：销售 / 纯客服 / 外包驻场',
  '```',
  '',
  '建议每次只调整一个维度，并记录关键词对应的岗位样本，方便之后对比效果。',
].join('\n')

export function createMockAssistantWorkspace(now: Date): AssistantWorkspaceState {
  const nowIso = new Date(now.getTime()).toISOString()
  const jobTime = minutesAgo(now, 75)
  const scheduleTime = minutesAgo(now, 32)
  const approvalTime = minutesAgo(now, 24 * 60 + 50)
  const resumeTime = minutesAgo(now, 24 * 60 + 135)
  const emailTime = minutesAgo(now, 29 * 60)
  const reviewTime = minutesAgo(now, 4 * 24 * 60 + 75)
  const keywordsTime = minutesAgo(now, 9 * 24 * 60 + 180)

  const newConversation: AssistantConversation = seedConversation({
    id: 'conv-new',
    title: '新对话',
    createdAt: nowIso,
    updatedAt: nowIso,
    messages: [],
    authorizations: createInitialAuthorizations(),
    pendingTurn: null,
  })

  const jobAuthorizations = createInitialAuthorizations()
  jobAuthorizations.resume = authorizedState('resume', earlier(jobTime, 5))
  const jobConversation: AssistantConversation = seedConversation({
    id: 'conv-job-search',
    title: 'Java 后端实习岗位筛选',
    createdAt: earlier(jobTime, 30),
    updatedAt: jobTime,
    messages: [
      message(
        'msg-job-user-1',
        'user',
        earlier(jobTime, 14),
        'complete',
        [{ id: 'blk-job-user-1', type: 'text', content: '帮我找一下杭州或上海的 Java 后端实习机会，想优先看能发挥项目经验的方向。' }],
      ),
      message(
        'msg-job-assistant-1',
        'assistant',
        earlier(jobTime, 10),
        'complete',
        [
          { id: 'blk-job-text-1', type: 'text', content: seedJobText },
          completedTool('blk-job-tool-search', '岗位搜索', 'search', '在本地演示岗位库中按方向与城市筛选，不访问任何招聘平台。', '在演示岗位库中检索到 3 个相关岗位，保留 2 个方向相近的样本。'),
          completedTool('blk-job-tool-match', '简历匹配核对', 'resume', '将已授权的简历摘要与演示岗位要求逐项对照；不计算真实分数。', '对照了 2 个演示岗位，整理了匹配依据与待核对条件。'),
          { id: 'blk-job-matches', type: 'job_matches', items: cloneJobMatchItems() },
          { id: 'blk-job-text-2', type: 'text', content: seedJobNextSteps },
        ],
      ),
    ],
    authorizations: jobAuthorizations,
    events: [authorizationEvent('evt-job-auth', 'resume', 'allowed', earlier(jobTime, 5))],
    pendingTurn: null,
  })

  const scheduleAuthorizations = createInitialAuthorizations()
  scheduleAuthorizations.schedule = authorizedState('schedule', earlier(scheduleTime, 9))
  const scheduleConversation: AssistantConversation = seedConversation({
    id: 'conv-schedule',
    title: '下周面试时间冲突确认',
    createdAt: earlier(scheduleTime, 25),
    updatedAt: scheduleTime,
    messages: [
      message(
        'msg-schedule-user-1',
        'user',
        earlier(scheduleTime, 15),
        'complete',
        [{ id: 'blk-schedule-user-1', type: 'text', content: '帮我检查一下下周的面试和笔试安排，好像有一段时间重叠。' }],
      ),
      message(
        'msg-schedule-assistant-1',
        'assistant',
        earlier(scheduleTime, 10),
        'complete',
        [
          { id: 'blk-schedule-text-1', type: 'text', content: '已获得本次对话的日程读取授权。我在**演示日程**中检查了面试、笔试与课程安排，发现 1 处时间重叠。' },
          completedTool('blk-schedule-tool-1', '日程检查', 'calendar', '在演示日程中检查时间重叠。', '检查了 3 个演示日程，发现 1 处时间重叠。'),
          { id: 'blk-schedule-conflicts', type: 'schedule_conflicts', conflicts: cloneScheduleConflicts() },
          { id: 'blk-schedule-text-2', type: 'text', content: '建议先核对两个事项的到场要求，再联系相关方调整。**我不会自动修改你的日程**，确认后再由你手动处理。' },
        ],
      ),
    ],
    authorizations: scheduleAuthorizations,
    events: [authorizationEvent('evt-schedule-auth', 'schedule', 'allowed', earlier(scheduleTime, 9))],
    pendingTurn: null,
  })

  const approvalAuthorizations = createInitialAuthorizations()
  approvalAuthorizations.applications = authorizedState('applications', earlier(approvalTime, 8))
  const approvalConversation: AssistantConversation = seedConversation({
    id: 'conv-approval',
    title: '模拟投递确认 - 后端实习',
    createdAt: earlier(approvalTime, 30),
    updatedAt: approvalTime,
    messages: [
      message(
        'msg-approval-user-1',
        'user',
        earlier(approvalTime, 16),
        'complete',
        [{ id: 'blk-approval-user-1', type: 'text', content: '请帮我核对青禾科技的模拟投递申请，并进入人工审批确认。' }],
      ),
      message(
        'msg-approval-assistant-1',
        'assistant',
        earlier(approvalTime, 10),
        'complete',
        [
          { id: 'blk-approval-text-1', type: 'text', content: '已获得本次对话的投递记录读取授权。我核对了演示草稿与关联材料版本，下面这条申请需要你明确确认。' },
          completedTool('blk-approval-tool-1', '投递记录核对', 'application', '核对演示投递记录、草稿与材料版本。', '找到 1 条待确认的模拟投递，关联材料版本为 v2。'),
          {
            id: 'blk-approval-card-1',
            type: 'approval',
            approvalKey: MOCK_APPROVAL_KEY,
            ...cloneApprovalFixture(),
            status: 'approved',
            decidedAt: earlier(approvalTime, 6),
            resultNote: '已记录为模拟投递确认（演示）。本次操作不会向企业发送真实简历或邮件。',
          },
          { id: 'blk-approval-text-2', type: 'text', content: '审批已完成。如需查看其他投递，可以继续在当前对话里提问。' },
        ],
      ),
    ],
    authorizations: approvalAuthorizations,
    events: [
      authorizationEvent('evt-approval-auth', 'applications', 'allowed', earlier(approvalTime, 8)),
      { id: 'evt-approval-decision', type: 'approval', approvalId: MOCK_APPROVAL_KEY, blockId: 'blk-approval-card-1', decision: 'approved', createdAt: earlier(approvalTime, 6) },
    ],
    pendingTurn: null,
  })

  const resumeAuthorizations = createInitialAuthorizations()
  resumeAuthorizations.resume = authorizedState('resume', earlier(resumeTime, 12))
  const resumeAnalysisText = [
    '我已根据本次对话授权的简历摘要完成了初步梳理：',
    '',
    '- **优势**：有 Java 与 Spring Boot 项目经历，课程项目覆盖数据库和接口开发，目标方向比较清晰。',
    '- **待补充**：项目成果中的量化信息较少，作品集链接尚未提供，部分技能需要补充熟练程度说明。',
].join('\n')
  const resumeConversation: AssistantConversation = seedConversation({
    id: 'conv-resume',
    title: '简历优势分析与求职信草稿',
    createdAt: earlier(resumeTime, 28),
    updatedAt: resumeTime,
    messages: [
      message(
        'msg-resume-user-1',
        'user',
        earlier(resumeTime, 18),
        'complete',
        [{ id: 'blk-resume-user-1', type: 'text', content: '帮我分析简历的优势和不足，并起草一份求职信。' }],
      ),
      message(
        'msg-resume-assistant-1',
        'assistant',
        earlier(resumeTime, 12),
        'complete',
        [
          { id: 'blk-resume-text-1', type: 'text', content: resumeAnalysisText },
          completedTool('blk-resume-tool-1', '简历解析', 'resume', '读取本次对话已授权的简历摘要，梳理优势与待核对项。', '梳理出 3 项可复用优势与 3 项待核对内容。'),
          { id: 'blk-resume-draft', type: 'material_draft', ...cloneMaterialDraft('v1 · 演示') },
          { id: 'blk-resume-text-2', type: 'text', content: '这是一份**演示草稿**，还没有保存、导出或用于真实投递。请先核对其中的事实依据与待确认内容。' },
        ],
      ),
    ],
    authorizations: resumeAuthorizations,
    events: [authorizationEvent('evt-resume-auth', 'resume', 'allowed', earlier(resumeTime, 12))],
    pendingTurn: null,
  })

  const failedMessage: ChatMessage = message(
    'msg-email-failed-assistant',
    'assistant',
    earlier(emailTime, 8),
    'failed',
    [
      { id: 'blk-email-failed-text', type: 'text', content: '我会先核对**演示招聘邮件事件**中的时间与形式，再整理成待确认的安排。' },
      {
        id: 'blk-email-failed-tool',
        type: 'tool',
        name: '招聘邮件核对',
        icon: 'email',
        description: '在演示招聘邮件事件中整理面试时间与形式。',
        status: 'failed',
        summary: '演示工具返回异常，未能读取招聘邮件事件。',
        error: '模拟异常：招聘邮件演示数据暂时不可用。',
      },
    ],
    {
      retryContext: { kind: 'prompt', prompt: '帮我整理一下招聘邮件里的面试安排。' },
      errorMessage: '模拟生成中断：演示邮件数据暂时不可用，未产生业务结果。',
    },
  )

  const failedConversation: AssistantConversation = seedConversation({
    id: 'conv-email-failed',
    title: '招聘邮件面试安排整理',
    createdAt: earlier(emailTime, 20),
    updatedAt: emailTime,
    messages: [
      message(
        'msg-email-failed-user',
        'user',
        earlier(emailTime, 12),
        'complete',
        [{ id: 'blk-email-failed-user', type: 'text', content: '帮我整理一下招聘邮件里的面试安排。' }],
      ),
      failedMessage,
    ],
    authorizations: createInitialAuthorizations(),
    pendingTurn: null,
  })

  const reviewAuthorizations = createInitialAuthorizations()
  reviewAuthorizations.applications = authorizedState('applications', earlier(reviewTime, 8))
  const reviewConversation: AssistantConversation = seedConversation({
    id: 'conv-review',
    title: '秋招投递进度复盘',
    createdAt: earlier(reviewTime, 35),
    updatedAt: reviewTime,
    messages: [
      message(
        'msg-review-user-1',
        'user',
        earlier(reviewTime, 20),
        'complete',
        [{ id: 'blk-review-user-1', type: 'text', content: '帮我复盘一下最近一个月的投递进展，看看哪些节点需要跟进。' }],
      ),
      message(
        'msg-review-assistant-1',
        'assistant',
        earlier(reviewTime, 12),
        'complete',
        [
          { id: 'blk-review-text-1', type: 'text', content: seedReviewText },
          completedTool('blk-review-tool-1', '投递记录核对', 'application', '汇总演示投递记录并识别待跟进节点。', '汇总了 10 条演示投递记录，识别出 2 个待跟进节点。'),
        ],
      ),
    ],
    authorizations: reviewAuthorizations,
    events: [authorizationEvent('evt-review-auth', 'applications', 'allowed', earlier(reviewTime, 8))],
    pendingTurn: null,
  })

  const keywordConversation: AssistantConversation = seedConversation({
    id: 'conv-keywords',
    title: '产品实习岗位关键词整理',
    createdAt: earlier(keywordsTime, 22),
    updatedAt: keywordsTime,
    messages: [
      message(
        'msg-keywords-user-1',
        'user',
        earlier(keywordsTime, 10),
        'complete',
        [{ id: 'blk-keywords-user-1', type: 'text', content: '帮我整理一组产品实习岗位的搜索关键词和筛选思路。' }],
      ),
      message(
        'msg-keywords-assistant-1',
        'assistant',
        earlier(keywordsTime, 8),
        'complete',
        [{ id: 'blk-keywords-text-1', type: 'text', content: keywordText }],
      ),
    ],
    authorizations: createInitialAuthorizations(),
    pendingTurn: null,
  })

  const conversations = [newConversation, jobConversation, scheduleConversation, approvalConversation, resumeConversation, failedConversation, reviewConversation, keywordConversation]
    .sort((first, second) => second.updatedAt.localeCompare(first.updatedAt))
  // Make sure the active blank conversation always has the latest timestamp and stays on top.
  const newConversationIndex = conversations.findIndex((conversation) => conversation.id === 'conv-new')
  if (newConversationIndex > 0) {
    const [newConversation] = conversations.splice(newConversationIndex, 1)
    conversations.unshift(newConversation)
  }

  return {
    conversations,
    activeConversationId: 'conv-new',
  }
}

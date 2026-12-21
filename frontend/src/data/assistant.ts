import type { AssistantIconName, DataScope, DataScopeMeta, QuickTask } from '@/types/assistant'

// Static copy and scope definitions used by the assistant UI and mock service.
export const DATA_SCOPE_ORDER: DataScope[] = [
  'resume',
  'applications',
  'recruitment_emails',
  'schedule',
]

export const DATA_SCOPE_META: Record<DataScope, DataScopeMeta> = {
  resume: {
    label: '我的简历',
    description: '已确认简历中的技能、经历与求职意向摘要',
    purpose: '提取技能、经历与求职意向，用于岗位匹配或材料分析。',
    scopeNote: '仅本次对话 · 只读 · 仅用于当前任务',
    icon: 'resume',
  },
  applications: {
    label: '投递记录',
    description: '演示投递记录、草稿状态与关联材料版本',
    purpose: '核对近期投递进展，并确认待审批的模拟投递申请。',
    scopeNote: '仅本次对话 · 只读 · 不执行真实投递',
    icon: 'application',
  },
  recruitment_emails: {
    label: '招聘邮件事件',
    description: '演示招聘邮件中提取出的面试与笔试安排',
    purpose: '核对面试时间与形式，整理需要进一步确认的招聘邮件事项。',
    scopeNote: '仅本次对话 · 只读 · 不访问真实邮箱',
    icon: 'email',
  },
  schedule: {
    label: '日程安排',
    description: '演示日历中的面试、笔试与其他待确认安排',
    purpose: '检查时间重叠，并给出不会自动执行的调整建议。',
    scopeNote: '仅本次对话 · 只读 · 不自动修改日程',
    icon: 'calendar',
  },
}

export const QUICK_TASKS: QuickTask[] = [
  {
    id: 'find-jobs',
    title: '寻找实习机会',
    subtitle: '探索适合我的岗位。',
    prompt: '帮我寻找适合我的实习机会',
    icon: 'search',
    tone: 'indigo',
  },
  {
    id: 'analyze-resume',
    title: '分析我的简历',
    subtitle: '了解优势与不足。',
    prompt: '分析我的简历，了解我的优势与不足',
    icon: 'resume',
    tone: 'teal',
  },
  {
    id: 'check-schedule',
    title: '检查日程冲突',
    subtitle: '合理安排面试时间。',
    prompt: '帮我检查近期日程是否有冲突',
    icon: 'calendar',
    tone: 'amber',
  },
  {
    id: 'review-progress',
    title: '回顾求职进展',
    subtitle: '了解近期投递情况。',
    prompt: '帮我回顾近期的求职进展',
    icon: 'progress',
    tone: 'rose',
  },
]

export function getScopeMeta(scope: DataScope): DataScopeMeta {
  return DATA_SCOPE_META[scope]
}

export function getScopeIcon(scope: DataScope): AssistantIconName {
  return DATA_SCOPE_META[scope].icon
}

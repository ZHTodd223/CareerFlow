import type { NavigationIconName } from '@/lib/icons'

export interface NavigationItem {
  label: string
  to: string
  icon: NavigationIconName
  keywords: string[]
}

export interface NavigationGroup {
  id: string
  label: string
  items: NavigationItem[]
}

export const navigationGroups: NavigationGroup[] = [
  {
    id: 'workspace',
    label: '工作空间',
    items: [
      { label: '求职工作台', to: '/', icon: 'dashboard', keywords: ['home', 'dashboard', 'overview', '首页'] },
      { label: 'AI 助手', to: '/assistant', icon: 'assistant', keywords: ['ai', 'assistant', 'chat', '对话'] },
    ],
  },
  {
    id: 'management',
    label: '求职管理',
    items: [
      { label: '我的简历', to: '/resume', icon: 'resume', keywords: ['resume', 'cv', '履历'] },
      { label: '岗位探索', to: '/jobs', icon: 'jobs', keywords: ['jobs', 'explore', 'search', '职位', '招聘'] },
      { label: '投递管理', to: '/applications', icon: 'applications', keywords: ['applications', 'apply', '投递', '审批'] },
    ],
  },
  {
    id: 'growth',
    label: '事务与成长',
    items: [
      { label: '智能日程', to: '/schedule', icon: 'schedule', keywords: ['schedule', 'calendar', 'events', '面试', '笔试'] },
      { label: '求职复盘', to: '/review', icon: 'review', keywords: ['review', 'retrospective', 'feedback', '总结', '反馈'] },
    ],
  },
]

export const settingsNavigationItem: NavigationItem = {
  label: '系统设置',
  to: '/settings',
  icon: 'settings',
  keywords: ['settings', 'preferences', '设置', '偏好'],
}

export interface NavigationEntry extends NavigationItem {
  groupLabel: string
}

export const allNavigationItems: NavigationEntry[] = [
  ...navigationGroups.flatMap((group) =>
    group.items.map((item) => ({ ...item, groupLabel: group.label })),
  ),
  { ...settingsNavigationItem, groupLabel: '系统' },
]

export interface PlaceholderDefinition {
  routeName: string
  title: string
  code: string
  icon: NavigationIconName
  description: string
}

export const placeholderDefinitions: Record<string, PlaceholderDefinition> = {
  assistant: {
    routeName: 'assistant',
    title: 'AI 助手',
    code: 'Assistant / 02',
    icon: 'assistant',
    description: '对话式求职助手将在后续阶段接入，当前仅保留首页输入带入与页面跳转。',
  },
  resume: {
    routeName: 'resume',
    title: '我的简历',
    code: 'Resume / 03',
    icon: 'resume',
    description: '简历编辑、版本管理与简历分析能力将在后续阶段接入。',
  },
  jobs: {
    routeName: 'jobs',
    title: '岗位探索',
    code: 'Explore / 04',
    icon: 'jobs',
    description: '岗位搜索、筛选与匹配能力将在后续阶段接入。',
  },
  applications: {
    routeName: 'applications',
    title: '投递管理',
    code: 'Applications / 05',
    icon: 'applications',
    description: '投递进度、审批与沟通记录将在后续阶段接入。',
  },
  schedule: {
    routeName: 'schedule',
    title: '智能日程',
    code: 'Schedule / 06',
    icon: 'schedule',
    description: '面试、笔试等日程的统一管理将在后续阶段接入。',
  },
  review: {
    routeName: 'review',
    title: '求职复盘',
    code: 'Review / 07',
    icon: 'review',
    description: '面试复盘与求职成长记录将在后续阶段接入。',
  },
  settings: {
    routeName: 'settings',
    title: '系统设置',
    code: 'Settings / 08',
    icon: 'settings',
    description: '偏好设置与账户选项将在后续阶段接入。',
  },
}

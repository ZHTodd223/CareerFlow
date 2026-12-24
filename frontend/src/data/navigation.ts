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

import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import AppShell from '@/components/layout/AppShell.vue'
import AssistantView from '@/views/AssistantView.vue'
import ApplicationsView from '@/views/ApplicationsView.vue'
import DashboardView from '@/views/DashboardView.vue'
import PlaceholderView from '@/views/PlaceholderView.vue'
import ResumeView from '@/views/ResumeView.vue'
import JobsView from '@/views/JobsView.vue'
import ScheduleView from '@/views/ScheduleView.vue'
import ReviewView from '@/views/ReviewView.vue'
import SettingsView from '@/views/SettingsView.vue'
import { placeholderDefinitions } from '@/data/navigation'

const placeholderRoutes: RouteRecordRaw[] = Object.values(placeholderDefinitions)
  .filter((page) => !['resume', 'applications', 'schedule', 'review', 'settings'].includes(page.routeName))
  .map((page) => ({
  path: page.routeName,
  name: page.routeName,
  component: PlaceholderView,
  meta: { title: page.title, code: page.code },
  }))

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: AppShell,
    children: [
      {
        path: '',
        name: 'dashboard',
        component: DashboardView,
        meta: { title: '求职工作台', code: 'Overview / 01' },
      },
      {
        path: 'assistant',
        name: 'assistant',
        component: AssistantView,
        meta: { title: 'AI 助手', code: 'Assistant / 02', fullHeight: true },
      },
      {
       path: 'resume',
       name: 'resume',
       component: ResumeView,
       meta: { title: '我的简历', code: 'Resume / 03' },
     },
      {
        path: 'jobs',
        name: 'jobs',
        component: JobsView,
        meta: { title: '岗位探索', code: 'Jobs / 04', fullHeight: true },
      },
      {
        path: 'applications',
        name: 'applications',
        component: ApplicationsView,
        meta: { title: '投递管理', code: 'Applications / 05' },
      },
      {
        path: 'schedule',
        name: 'schedule',
        component: ScheduleView,
        meta: { title: '智能日程', code: 'Schedule / 06' },
      },
      {
        path: 'review',
        name: 'review',
        component: ReviewView,
        meta: { title: '求职复盘', code: 'Review / 07' },
      },
      {
        path: 'settings',
        name: 'settings',
        component: SettingsView,
        meta: { title: '系统设置', code: 'Settings / 08' },
      },
      ...placeholderRoutes,
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
  scrollBehavior(_to, _from, savedPosition) {
    if (savedPosition) return savedPosition
    return { top: 0 }
  },
})

export default router
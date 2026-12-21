import {
  BarChart3,
  Bookmark,
  CalendarDays,
  CircleAlert,
  ClipboardCheck,
  Compass,
  FileText,
  LayoutDashboard,
  Mail,
  MessagesSquare,
  Send,
  Settings,
  Sparkles,
  TriangleAlert,
} from 'lucide-vue-next'

export const navigationIconMap = {
  dashboard: LayoutDashboard,
  assistant: Sparkles,
  resume: FileText,
  jobs: Compass,
  applications: Send,
  schedule: CalendarDays,
  review: BarChart3,
  settings: Settings,
} as const

export type NavigationIconName = keyof typeof navigationIconMap

export const dashboardIconMap = {
  send: Send,
  interview: MessagesSquare,
  bookmark: Bookmark,
  pending: CircleAlert,
  clipboard: ClipboardCheck,
  warning: TriangleAlert,
  mail: Mail,
} as const

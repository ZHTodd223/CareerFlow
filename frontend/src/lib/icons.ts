import {
  BarChart3,
  Bookmark,
  CalendarDays,
  ChartNoAxesColumnIncreasing,
  CheckCircle2,
  CircleAlert,
  ClipboardCheck,
  Compass,
  FileText,
  LayoutDashboard,
  Mail,
  MessagesSquare,
  Search,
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

export const dataScopeIconMap = {
  resume: FileText,
  applications: Send,
  recruitment_emails: Mail,
  schedule: CalendarDays,
  material_generation: Sparkles,
} as const

export const assistantIconMap = {
  search: Search,
  resume: FileText,
  calendar: CalendarDays,
  application: Send,
  email: Mail,
  progress: ChartNoAxesColumnIncreasing,
  sparkles: Sparkles,
  check: CheckCircle2,
} as const

export const dashboardIconMap = {
  send: Send,
  interview: MessagesSquare,
  bookmark: Bookmark,
  pending: CircleAlert,
  clipboard: ClipboardCheck,
  warning: TriangleAlert,
  mail: Mail,
} as const

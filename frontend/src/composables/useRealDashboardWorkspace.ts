import { ref } from 'vue'
import { dashboardApi, DashboardApiError } from '@/services/dashboardApi'
import type { DashboardController, DashboardOverview } from '@/types/dashboard'

function messageOf(error: unknown): string {
  if (error instanceof DashboardApiError) return error.message
  if (error instanceof Error && error.message) return error.message
  return '求职工作台数据读取失败，请稍后重试。'
}

/** 真实模式：只调用 /api/dashboard/overview；失败不回退 Mock，过期响应不会覆盖新结果。 */
export function useRealDashboardWorkspace(): DashboardController {
  const overview = ref<DashboardOverview | null>(null)
  const loading = ref(false)
  const error = ref('')
  let loadToken = 0

  async function loadOverview(month: string, timezone: string): Promise<boolean> {
    const token = ++loadToken
    loading.value = true
    error.value = ''
    try {
      const data = await dashboardApi.getOverview(month, timezone)
      if (token !== loadToken) return false
      overview.value = data
      return true
    } catch (caught) {
      if (token !== loadToken) return false
      // 保留同月旧快照以便明确提示“刷新失败”；切换月份时由视图隐藏不匹配的旧月份日历。
      error.value = messageOf(caught)
      return false
    } finally {
      if (token === loadToken) loading.value = false
    }
  }

  return { overview, loading, error, loadOverview }
}

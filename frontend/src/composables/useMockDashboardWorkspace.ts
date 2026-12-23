import { ref } from 'vue'
import { createMockDashboardOverview } from '@/mocks/dashboard'
import type { DashboardController, DashboardOverview } from '@/types/dashboard'

/** Mock 模式：只读取本地合成数据，不调用真实业务 API；旧响应同样不会覆盖新请求。 */
export function useMockDashboardWorkspace(): DashboardController {
  const overview = ref<DashboardOverview | null>(null)
  const loading = ref(false)
  const error = ref('')
  let loadToken = 0

  async function loadOverview(month: string, timezone: string, now: Date = new Date()): Promise<boolean> {
    const token = ++loadToken
    loading.value = true
    error.value = ''
    try {
      await Promise.resolve()
      if (token !== loadToken) return false
      overview.value = createMockDashboardOverview(month, timezone, now)
      return true
    } finally {
      if (token === loadToken) loading.value = false
    }
  }

  return { overview, loading, error, loadOverview }
}

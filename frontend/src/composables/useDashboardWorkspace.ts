import type { DashboardController } from '@/types/dashboard'
import { IS_MOCK_DASHBOARD } from '@/config/dashboardMode'
import { useMockDashboardWorkspace } from './useMockDashboardWorkspace'
import { useRealDashboardWorkspace } from './useRealDashboardWorkspace'

export function useDashboardWorkspace(): DashboardController {
  return IS_MOCK_DASHBOARD ? useMockDashboardWorkspace() : useRealDashboardWorkspace()
}

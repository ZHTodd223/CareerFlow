import { createMockDashboardSnapshot } from '@/mocks/dashboard'
import type { DashboardSnapshot } from '@/types/dashboard'

/**
 * UI data boundary for the dashboard.
 * Replace this mock gateway with a real API adapter in a later stage.
 */
export interface DashboardGateway {
  getSnapshot(now: Date): Promise<DashboardSnapshot>
}

export const dashboardGateway: DashboardGateway = {
  async getSnapshot(now: Date) {
    return createMockDashboardSnapshot(now)
  },
}

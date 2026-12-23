import type { ScheduleWorkspaceController } from '@/types/schedule'
import { IS_MOCK_SCHEDULE } from '@/config/scheduleMode'
import { getBrowserTimeZone } from '@/lib/schedule'
import { useMockScheduleWorkspace } from './useMockScheduleWorkspace'
import { useRealScheduleWorkspace } from './useRealScheduleWorkspace'

export function useScheduleWorkspace(): ScheduleWorkspaceController {
  const timeZone = getBrowserTimeZone()
  return IS_MOCK_SCHEDULE ? useMockScheduleWorkspace(timeZone) : useRealScheduleWorkspace(timeZone)
}

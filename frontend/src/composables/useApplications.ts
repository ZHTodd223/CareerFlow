/** 投递管理模式选择：Real 与 Mock 严格隔离，接口失败不回退。 */
import { IS_MOCK_APPLICATIONS } from "../config/applicationsMode";
import { useMockApplications } from "./useMockApplications";
import { useRealApplications } from "./useRealApplications";

export function useApplications() {
  return IS_MOCK_APPLICATIONS ? useMockApplications() : useRealApplications();
}

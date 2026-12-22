/** 岗位探索模式选择；real/mock 严格分离。 */
import { IS_MOCK_JOBS } from "../config/jobsMode";
import { useMockJobExploration } from "./useMockJobExploration";
import { useRealJobExploration } from "./useRealJobExploration";

export function useJobExploration() {
  return IS_MOCK_JOBS ? useMockJobExploration() : useRealJobExploration();
}
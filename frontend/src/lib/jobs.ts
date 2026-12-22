/** 岗位探索纯展示辅助：仅格式化来源事实，不推断缺失字段、不重判匹配分类。 */
import type { Job, JobItem, MatchCategory, MatchBatchResponse, SortMode } from "../types/jobs";

export const MATCH_CATEGORY_ORDER: MatchCategory[] = [
  "condition_match", "needs_review", "hard_mismatch", "unmatched",
];

export const MATCH_CATEGORY_META: Record<MatchCategory, { label: string; className: string }> = {
  condition_match: { label: "条件匹配", className: "border-[#BDE8D4] bg-[#EDFBF4] text-[#16855A]" },
  needs_review: { label: "存在待核对项", className: "border-[#F3D9B1] bg-[#FFF8EC] text-[#B26A16]" },
  hard_mismatch: { label: "硬性条件不符", className: "border-[#F3C7C7] bg-[#FFF1F1] text-[#C53B3B]" },
  unmatched: { label: "尚未匹配", className: "border-[#E3E5F0] bg-[#F5F6FA] text-[#7A7F96]" },
};

export const MATCH_PRIORITY: Record<MatchCategory, number> = {
  condition_match: 0,
  needs_review: 1,
  hard_mismatch: 2,
  unmatched: 3,
};

export const RECRUIT_TYPE_LABELS: Record<string, string> = {
  intern: "实习",
  campus: "校招",
  social: "社招",
  full_time: "全职",
  part_time: "兼职",
  other: "其他",
};

/** 只从来源原文中逐字提取显式薪资行；缺失时返回 null，不推测。 */
export function displaySalary(job: Job): string | null {
  const text = job.description ?? "";
  const match = text.match(/薪资[:：]\s*([^\n]{1,40})/);
  const value = match?.[1]?.trim();
  return value || null;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "来源未提供";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "来源未提供";
  return value.slice(0, 10);
}

export function freshnessLabel(freshness: Job["freshness"]): string {
  switch (freshness) {
    case "recent": return "近期观测";
    case "stale": return "数据可能迟滞";
    case "not_seen": return "最近采集未重现";
    default: return "时效未知";
  }
}

export function snapshotKindLabel(kind: JobItem["snapshot_kind"]): string {
  switch (kind) {
    case "live_search": return "实时搜索";
    case "historical_snapshot": return "历史快照";
    case "manual_import": return "手动导入";
  }
}

/** 匹配优先排序：类别优先，同类别内用后端 PASS 数、待确认数与原始索引保持稳定排序。 */
export function sortJobItems(
  items: JobItem[],
  mode: SortMode,
  matchDetails?: Record<string, { pass_criteria_count: number; unknown_criteria_count: number }>,
): JobItem[] {
  if (mode === "original") return [...items];
  return items.map((item, index) => ({ item, index })).sort((left, right) => {
    const rank = MATCH_PRIORITY[left.item.match_category] - MATCH_PRIORITY[right.item.match_category];
    if (rank !== 0) return rank;
    const l = matchDetails?.[`${left.item.job.source}:${left.item.job.source_job_id}`];
    const r = matchDetails?.[`${right.item.job.source}:${right.item.job.source_job_id}`];
    if (l && r) {
      const pass = r.pass_criteria_count - l.pass_criteria_count;
      if (pass !== 0) return pass;
      const unknown = l.unknown_criteria_count - r.unknown_criteria_count;
      if (unknown !== 0) return unknown;
    }
    return left.index - right.index;
  }).map((entry) => entry.item);
}

export function matchCounts(batch: MatchBatchResponse | null, items: JobItem[]): Record<MatchCategory, number> {
  if (batch) return batch.counts;
  const counts: Record<MatchCategory, number> = { condition_match: 0, needs_review: 0, hard_mismatch: 0, unmatched: 0 };
  for (const item of items) counts[item.match_category] += 1;
  return counts;
}
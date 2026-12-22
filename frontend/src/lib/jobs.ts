/** 岗位探索纯展示辅助：格式化来源事实与中文文案，不重判后端匹配分类。 */
import type { Job, JobItem, MatchCategory, SortMode } from "../types/jobs";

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

export const JOB_STATUS_LABELS: Record<string, string> = {
  listed: "来源仍登记",
  closed: "来源已关闭",
  expired: "来源已过期",
  unknown: "来源状态未知",
};

export const CRITERION_KIND_LABELS: Record<string, string> = {
  status: "招聘状态",
  recruit_type: "招聘类型",
  degree: "最低学历要求",
  grad_year: "毕业届次",
  deadline: "截止日期",
};

/** 招聘类型只展示中文用户文案，避免英文枚举与中文来源标签重复。 */
export function displayRecruitLabels(job: Job): string[] {
  const labels = job.recruit_labels.map((label) => label.trim()).filter(Boolean);
  const source = labels.length ? labels : job.recruit_types;
  return [...new Set(source.map((label) => RECRUIT_TYPE_LABELS[label.toLowerCase()] ?? label))];
}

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
    case "stale": return "招聘信息可能已过期";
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

/** 匹配优先时直接采用后端排序，前端只按类别与原始顺序兜底，避免语义分叉。 */
export function sortJobItems(
  items: JobItem[],
  mode: SortMode,
  priorityOrder?: string[],
): JobItem[] {
  if (mode === "original") return [...items];
  if (priorityOrder?.length) {
    const rank = new Map(priorityOrder.map((id, index) => [id, index]));
    return [...items].sort((a, b) => {
      const ra = rank.get(`${a.job.source}:${a.job.source_job_id}`) ?? Number.MAX_SAFE_INTEGER;
      const rb = rank.get(`${b.job.source}:${b.job.source_job_id}`) ?? Number.MAX_SAFE_INTEGER;
      return ra - rb;
    });
  }
  return items.map((item, index) => ({ item, index })).sort((left, right) => {
    const rank = MATCH_PRIORITY[left.item.match_category] - MATCH_PRIORITY[right.item.match_category];
    return rank !== 0 ? rank : left.index - right.index;
  }).map((entry) => entry.item);
}

/** 计数始终基于当前范围，切换标签页时不会出现旧范围数字。 */
export function matchCounts(items: JobItem[]): Record<MatchCategory, number> {
  const counts: Record<MatchCategory, number> = { condition_match: 0, needs_review: 0, hard_mismatch: 0, unmatched: 0 };
  for (const item of items) counts[item.match_category] += 1;
  return counts;
}
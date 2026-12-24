/** 岗位探索前后端共享 DTO；匹配分类与标签仅由后端结果映射。 */
export type RecruitType = "intern" | "campus" | "social" | "full_time" | "part_time" | "other";
export type JobSourceKey = "job_radar" | "offerdao";
export type MatchCategory = "condition_match" | "needs_review" | "hard_mismatch" | "unmatched";
export type SortMode = "match_priority" | "original";
export type ResultTab = "search" | "favorites";

export interface Job {
  source: string;
  source_job_id: string;
  title: string;
  company: string;
  cities: string[];
  recruit_types: RecruitType[];
  recruit_labels: string[];
  description: string | null;
  requirements: string | null;
  degree_min: string | null;
  grad_year: number | null;
  published_at: string | null;
  deadline: string | null;
  observed_at: string | null;
  freshness: "recent" | "stale" | "not_seen" | "unknown";
  status: "listed" | "closed" | "expired" | "unknown";
  validity_note: string | null;
  source_url: string | null;
  detail_url: string | null;
  apply_url: string | null;
}

/** 服务端投递记录与收藏只保存的岗位白名单快照。 */
export interface JobSnapshot {
  source: string;
  source_job_id: string;
  title: string;
  company: string;
  cities: string[];
  source_url: string | null;
}

export interface JobItem {
  job: Job;
  snapshot_hash: string;
  origin: "search" | "manual_import" | "favorite";
  source_label: string;
  snapshot_kind: "live_search" | "historical_snapshot" | "manual_import";
  source_status: "ok" | "empty" | "failed" | "unavailable" | "saved";
  source_message: string;
  recorded_at: string;
  skill_tags: string[];
  match_category: MatchCategory;
  match_label: string;
  trusted: boolean;
  risk_flags: string[];
}

export interface SourceSearchStatus {
  source: string;
  source_label: string;
  status: "ok" | "empty" | "failed" | "unavailable";
  message: string;
  requested_cities: string[];
  covered_cities: string[];
  uncovered_cities: string[];
  limit: number;
  offset: number;
  result_count: number;
}

export interface JobSearchResponse {
  jobs: JobItem[];
  source_statuses: SourceSearchStatus[];
  warnings: string[];
  searched_at: string;
  keyword: string | null;
  cities: string[];
  recruit_types: RecruitType[];
  limit: number;
  offset: number;
  deduplicated_count: number;
  snapshot_time: string | null;
}

export interface CriterionResult {
  kind: string;
  verdict: "pass" | "fail" | "unknown";
  requirement: string;
  candidate: string;
  reason: string;
}

export interface PreferenceMismatch {
  kind: string;
  preference: string;
  actual: string;
}

export interface JobMatchItem {
  item: JobItem;
  hard_pass: boolean;
  criteria: CriterionResult[];
  preference_mismatches: PreferenceMismatch[];
  gaps: string[];
  category: "condition_match" | "needs_review" | "hard_mismatch";
  label: string;
  matched_at: string;
  pass_criteria_count: number;
  unknown_criteria_count: number;
  review_criteria_count: number;
  unverifiable_criteria_count: number;
  preference_alignment: number;
  skill_evidence_count: number;
  classification_note: string;
  risk_flags: string[];
  original_index: number;
}

export interface MatchBatchResponse {
  batch_id: string;
  scope: "search" | "favorites";
  resume_confirmed_at: string;
  as_of: string;
  matched_at: string;
  counts: Record<MatchCategory, number>;
  matches: JobMatchItem[];
  job_refs: JobReference[];
  is_current: boolean;
  stale_reason: string | null;
}

export interface JobReference {
  job_identity: string;
  snapshot_hash: string;
}

export interface TrustedJobHandoffResponse {
  session_id: string;
  job_identity: string;
  snapshot_hash: string;
  target_prompt_ref: string;
  origin: string;
  source_label: string;
  stored_count: number;
  session_job_count: number;
  is_current: boolean;
  message: string;
}

export interface JobQueryState {
  keyword: string;
  cities: string[];
  recruit_types: RecruitType[];
  sources: JobSourceKey[];
  limit: number;
}

export interface ManualDraftPayload {
  title: string;
  company: string;
  cities: string[];
  recruit_types: RecruitType[];
  recruit_labels: string[];
  description: string | null;
  requirements: string | null;
  degree_min: string | null;
  grad_year: number | null;
  published_at: string | null;
  deadline: string | null;
  validity_note: string | null;
  source_url: string | null;
  origin: string | null;
  evidence: Record<string, string>;
  evidence_fields: string[];
}

export interface ManualImportRecord {
  record_id: string;
  cleaned_text: string;
  draft: ManualDraftPayload;
  issues: { field: string; message: string; value: string; evidence: string }[];
  extracted: boolean;
  confirmed_item: JobItem | null;
  used_model: boolean;
  revision: number;
}

export interface ActiveResumeInfo {
  version_id: string;
  version_number: number;
  confirmed_at: string;
  target_cities: string[];
  target_roles: string[];
  skill_count: number;
}

export interface JobExplorationController {
  isMock: boolean;
  loading: boolean;
  matching: boolean;
  error: string;
  notice: string;
  activeResume: ActiveResumeInfo | null;
  searchResult: JobSearchResponse | null;
  searchJobs: (query: JobQueryState) => Promise<JobSearchResponse | null>;
  loadFavorites: () => Promise<JobItem[]>;
  toggleFavorite: (item: JobItem) => Promise<boolean>;
  favoriteIdentities: () => Set<string>;
  matchBatch: (scope: ResultTab, items: JobItem[], confirmed: boolean) => Promise<MatchBatchResponse | null>;
  prepareImport: (payload: { raw_text: string; title: string; company: string; origin: string; source_url: string }) => Promise<ManualImportRecord | null>;
  extractImport: (recordId: string, consented: boolean, expectedRevision: number) => Promise<ManualImportRecord | null>;
  saveLocalDraft: (recordId: string, draft: ManualDraftPayload, expectedRevision: number) => Promise<ManualImportRecord | null>;
  confirmImport: (payload: { record_id: string; draft: ManualDraftPayload; title: string; company: string; origin: string; source_url: string | null; acknowledged: boolean; expected_revision: number }) => Promise<ManualImportRecord | null>;
  validateMatchBatch: (batchId: string) => Promise<MatchBatchResponse | null>;
  handoffToAssistant: (sessionId: string, item: JobItem) => Promise<TrustedJobHandoffResponse | null>;
  clearFeedback: () => void;
}

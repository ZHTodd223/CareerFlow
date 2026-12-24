/** P6-C5 投递管理 DTO：只包含服务端白名单字段，不使用完整业务对象做前端写入。 */
import type { JobSnapshot } from "./jobs";

export type ApplicationStatus =
  | "draft"
  | "submitted"
  | "interviewing"
  | "offered"
  | "rejected"
  | "cancelled";

export type ApplicationSort = "updated_desc" | "created_desc" | "created_asc";
export type ApplicationSource = "manual" | "simulated" | "external";
export type ApplicationResolution = "all" | ApplicationStatus;

export interface ApplicationRecord {
  application_id: string;
  job: JobSnapshot;
  status: ApplicationStatus;
  source: ApplicationSource;
  resume_confirmed_at: string | null;
  note: string;
  created_at: string;
  updated_at: string;
}

export interface ApplicationAction {
  kind: "approval" | "schedule" | "mail_event";
  title: string;
  detail: string;
  due_at: string | null;
  source: string;
  reference_id: string;
}

export interface ApplicationListItem {
  application: ApplicationRecord;
  next_action: ApplicationAction | null;
  recruitment_candidate_count: number;
}

export interface ApplicationSummary {
  total: number;
  counts: Record<ApplicationStatus, number>;
}

export interface ApplicationWorkspace {
  summary: ApplicationSummary;
  items: ApplicationListItem[];
  total_filtered: number;
  keyword: string;
  status: ApplicationStatus | null;
  sort: ApplicationSort;
  generated_at: string;
  warnings: string[];
  existing_job_identities: string[];
}

export interface ApplicationWorkspaceQuery {
  keyword: string;
  status: ApplicationResolution;
  sort: ApplicationSort;
}

export interface ApplicationStatusEvent {
  from_status: ApplicationStatus | null;
  to_status: ApplicationStatus;
  reason: string;
  occurred_at: string;
}

export type FeedbackSource = "recruiter" | "self_review" | "unknown";

export interface ApplicationFeedback {
  feedback_id: string;
  source: FeedbackSource;
  content: string;
  related_status: ApplicationStatus | null;
  occurred_at: string;
  created_at: string;
}

export type MailEventType =
  | "interview"
  | "written_test"
  | "deadline"
  | "reschedule"
  | "cancellation"
  | "unknown";

export interface ApplicationRecruitmentEvent {
  event_id: string;
  event_type: MailEventType;
  status: "extracted" | "needs_review" | "linked";
  company: string;
  position: string;
  event_time: string | null;
  location: string;
  deadline: string | null;
  warnings: string[];
  extracted_at: string;
}

export interface MaterialFact {
  statement: string;
  resume_field: string;
  evidence: string;
  user_supplied: boolean;
  is_placeholder: boolean;
}

export type MaterialType =
  | "resume_suggestion"
  | "cover_letter"
  | "greeting"
  | "application_email"
  | "self_intro"
  | "interview_prep";

export interface ApplicationMaterialDraft {
  material_type: MaterialType;
  content: string;
  facts: MaterialFact[];
  unsupported_claims: MaterialFact[];
  resume_confirmed_at: string;
  revision: number;
}

export interface ApplicationConfirmedMaterial {
  material_type: MaterialType;
  content: string;
  facts: MaterialFact[];
  confirmed_at: string;
  resume_confirmed_at: string;
  job_identity: string;
}

export interface ApplicationMaterial {
  material_id: string;
  application_id: string;
  material_type: MaterialType;
  job_identity: string;
  draft: ApplicationMaterialDraft | null;
  confirmed: ApplicationConfirmedMaterial | null;
  revision: number;
  created_at: string;
  updated_at: string;
}

export type ApplicationApprovalExecutionStatus =
  | "awaiting_decision"
  | "approved_not_executed"
  | "resumable"
  | "executed"
  | "rejected"
  | "invalid"
  | "unknown"
  | "unavailable"
  | "missing";

export interface ApplicationReceipt {
  task_id: string;
  application_id: string;
  material_id: string;
  material_version: number;
  material_fingerprint: string;
  channel: string;
  submitted_at: string;
  message: string;
}

export interface ApplicationApprovalView {
  taskId: string;
  applicationId: string;
  materialId: string;
  materialVersion: number;
  materialFingerprint: string;
  action: string;
  createdAt: string;
  decidedAt: string | null;
  decision: "approved" | "rejected" | null;
  stage: string;
  outcome: string | null;
  awaitingApproval: boolean;
  canResume: boolean;
  request: Record<string, unknown> | null;
  receipt: ApplicationReceipt | null;
  invalidReason: string | null;
  pendingNodes: string[];
  checkpointError: string | null;
  staleReason: string | null;
  jobTitle: string;
  company: string;
  location: string;
  materialType: string | null;
  executionStatus: ApplicationApprovalExecutionStatus;
  receiptValid: boolean;
}

export interface ApplicationTrustedJobRef {
  job_identity: string;
  snapshot_hash: string;
  source_label: string;
  origin: string;
  snapshot_kind: string;
  recorded_at: string;
  current_snapshot: JobSnapshot | null;
  matches_application_snapshot: boolean | null;
}

export interface ApplicationDetail {
  application: ApplicationRecord;
  next_actions: ApplicationAction[];
  status_events: ApplicationStatusEvent[];
  materials: ApplicationMaterial[];
  approvals: ApplicationApprovalView[];
  feedbacks: ApplicationFeedback[];
  recruitment_events: ApplicationRecruitmentEvent[];
  recruitment_candidates: ApplicationAction[];
  direct_transitions: ApplicationStatus[];
  requires_approval_to_submit: boolean;
  trusted_job: ApplicationTrustedJobRef | null;
  assistant_handoff_available: boolean;
  assistant_handoff_reason: string;
  warnings: string[];
  generated_at: string;
}

export interface CreateApplicationPayload {
  job_identity: string;
  snapshot_hash: string;
  note: string;
}

export interface MaterialDraftUpdatePayload {
  session_id: string;
  expected_confirmed_at: string | null;
  expected_revision: number;
  content: string;
}

export interface MaterialConfirmPayload {
  expected_revision: number;
  expected_confirmed_at: string | null;
  acknowledged: boolean;
}

export type ApplicationAssistantPurpose = "analysis" | "materials" | "approval";

export interface ApplicationHandoffResult {
  session_id: string;
  application_id: string;
  purpose: ApplicationAssistantPurpose;
  reused: boolean;
  job_identity: string;
  snapshot_hash: string;
  stored_count: number;
  session_job_count: number;
  context_source: "trusted_registry";
}

export interface ApplicationsController {
  isMock: boolean;
  loading: boolean;
  detailLoading: boolean;
  mutating: boolean;
  materialBusy: boolean;
  materialConflict: boolean;
  detailStale: boolean;
  error: string;
  notice: string;
  workspace: ApplicationWorkspace | null;
  detail: ApplicationDetail | null;
  detailError: string;
  activeResume: import("./jobs").ActiveResumeInfo | null;
  activeResumeError: string;
  loadWorkspace: (query: ApplicationWorkspaceQuery) => Promise<boolean>;
  loadDetail: (applicationId: string) => Promise<ApplicationDetail | null>;
  clearDetail: () => void;
  createApplication: (payload: CreateApplicationPayload) => Promise<ApplicationRecord | null>;
  transitionStatus: (applicationId: string, status: ApplicationStatus, reason: string) => Promise<boolean>;
  generateMaterial: (
    applicationId: string,
    materialType: MaterialType,
    consented: boolean,
  ) => Promise<boolean>;
  updateMaterialDraft: (
    materialId: string,
    content: string,
    expectedRevision: number,
    expectedConfirmedAt: string | null,
  ) => Promise<boolean>;
  confirmMaterial: (
    materialId: string,
    expectedRevision: number,
    expectedConfirmedAt: string | null,
    acknowledged: boolean,
  ) => Promise<boolean>;
  createApproval: (applicationId: string, materialId: string) => Promise<boolean>;
  decideApproval: (taskId: string, decision: "approved" | "rejected") => Promise<boolean>;
  resumeApproval: (taskId: string) => Promise<boolean>;
  handoffToAssistant: (
    applicationId: string,
    purpose?: "analysis" | "materials",
  ) => Promise<string | null>;
  loadTrustedJobs: () => Promise<import("./jobs").JobItem[]>;
  registerJobCandidate: (item: import("./jobs").JobItem) => void;
  clearFeedback: () => void;
}

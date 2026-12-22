/** 投递管理 Mock 合成数据：全部为虚构演示，不请求真实后端，也不调用外部模型。 */
import { MOCK_JOBS, MOCK_RESUME } from "./jobs";
import type { JobItem, JobSnapshot } from "../types/jobs";
import type {
  ApplicationAction,
  ApplicationApprovalView,
  ApplicationDetail,
  ApplicationFeedback,
  ApplicationMaterial,
  ApplicationRecord,
  ApplicationRecruitmentEvent,
  ApplicationStatus,
  ApplicationStatusEvent,
  MaterialType,
} from "../types/applications";

export function cloneMock<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export const MOCK_APPLICATION_JOB_CATALOG: JobItem[] = cloneMock(MOCK_JOBS);

function identityOf(job: JobSnapshot | JobItem["job"]): string {
  return `${job.source}:${job.source_job_id}`;
}

function snapshotOf(item: JobItem): JobSnapshot {
  return {
    source: item.job.source,
    source_job_id: item.job.source_job_id,
    title: item.job.title,
    company: item.job.company,
    cities: [...item.job.cities],
    source_url: item.job.source_url,
  };
}

function iso(value: number): string {
  return new Date(value).toISOString();
}

const DAY = 24 * 60 * 60 * 1000;
const NOW = Date.now();

function nextActionsFor(status: ApplicationStatus, seed: number): ApplicationAction[] {
  if (status === "interviewing" && seed % 2 === 0) {
    return [{
      kind: "schedule",
      title: "合成演示：线上技术面试",
      detail: "虚构日程 · 仅用于展示已关联日程如何成为下一步行动",
      due_at: iso(NOW + 2 * DAY),
      source: "智能日程（合成演示）",
      reference_id: `mock-schedule-${seed}`,
    }];
  }
  return [];
}

function candidateActionFor(event: ApplicationRecruitmentEvent): ApplicationAction {
  const label = event.event_type === "written_test" ? "笔试安排" : "面试安排";
  return {
    kind: "mail_event",
    title: `合成演示：${label}（待核对候选）`,
    detail: "虚构邮件事件 · 仅按公司与岗位名称精确匹配，未经人工确认",
    due_at: event.event_time,
    source: "招聘邮件事件候选（合成演示）",
    reference_id: event.event_id,
  };
}

function eventsFor(
  status: ApplicationStatus,
  createdAt: string,
  updatedAt: string,
): ApplicationStatusEvent[] {
  const chains: Record<ApplicationStatus, ApplicationStatus[]> = {
    draft: [],
    submitted: ["submitted"],
    interviewing: ["submitted", "interviewing"],
    offered: ["submitted", "interviewing", "offered"],
    rejected: ["submitted", "rejected"],
    cancelled: ["cancelled"],
  };
  const chain = chains[status];
  const start = Date.parse(createdAt);
  const end = Date.parse(updatedAt);
  const previous: ApplicationStatus = "draft";
  let from: ApplicationStatus | null = previous;
  return chain.map((to, index) => {
    const occurred = new Date(start + ((end - start) * (index + 1)) / (chain.length + 1)).toISOString();
    const event: ApplicationStatusEvent = {
      from_status: from,
      to_status: to,
      reason: to === "submitted"
        ? "合成演示：人工审批通过并写入本地模拟回执"
        : to === "cancelled"
          ? "合成演示：用户撤回"
          : `合成演示：推进到 ${to}`,
      occurred_at: occurred,
    };
    from = to;
    return event;
  });
}

function directTransitions(status: ApplicationStatus): ApplicationStatus[] {
  const map: Record<ApplicationStatus, ApplicationStatus[]> = {
    draft: ["cancelled"],
    submitted: ["interviewing", "rejected", "cancelled"],
    interviewing: ["offered", "rejected", "cancelled"],
    offered: [],
    rejected: [],
    cancelled: [],
  };
  return [...map[status]];
}

function makeMaterial(
  record: ApplicationRecord,
  type: MaterialType,
  content: string,
  confirmed: boolean,
  index: number,
): ApplicationMaterial {
  const identity = identityOf(record.job);
  const updatedAt = record.updated_at;
  return {
    material_id: `mock-material-${record.application_id}-${index}`,
    application_id: record.application_id,
    material_type: type,
    job_identity: identity,
    draft: {
      material_type: type,
      content,
      facts: [],
      unsupported_claims: [],
      resume_confirmed_at: MOCK_RESUME.confirmed_at,
      revision: 1,
    },
    confirmed: confirmed ? {
      material_type: type,
      content,
      facts: [],
      confirmed_at: updatedAt,
      resume_confirmed_at: MOCK_RESUME.confirmed_at,
      job_identity: identity,
    } : null,
    revision: 1,
    created_at: record.created_at,
    updated_at: updatedAt,
  };
}

function makeExecutedApproval(
  record: ApplicationRecord,
  material: ApplicationMaterial,
  taskId: string,
): ApplicationApprovalView {
  const submittedAt = record.updated_at;
  return {
    taskId,
    applicationId: record.application_id,
    materialId: material.material_id,
    materialVersion: material.revision,
    materialFingerprint: "mock-fingerprint-" + taskId,
    action: "submit_application",
    createdAt: record.created_at,
    decidedAt: record.updated_at,
    decision: "approved",
    stage: "done",
    outcome: "executed",
    awaitingApproval: false,
    canResume: false,
    request: null,
    receipt: {
      task_id: taskId,
      application_id: record.application_id,
      material_id: material.material_id,
      material_version: material.revision,
      material_fingerprint: "mock-fingerprint-" + taskId,
      channel: "simulated",
      submitted_at: submittedAt,
      message: "合成演示：已记录本地模拟投递回执（未向任何招聘方发送）。",
    },
    invalidReason: null,
    pendingNodes: [],
    checkpointError: null,
    staleReason: null,
    jobTitle: record.job.title,
    company: record.job.company,
    location: record.job.cities.join("、"),
    materialType: material.material_type,
    executionStatus: "executed",
    receiptValid: true,
  };
}

function makeReplyEvent(record: ApplicationRecord, seed: number): ApplicationRecruitmentEvent {
  return {
    event_id: `mock-mail-event-${seed}`,
    event_type: seed % 2 === 0 ? "interview" : "written_test",
    status: "needs_review",
    company: record.job.company,
    position: record.job.title,
    event_time: iso(NOW + (seed % 2 === 0 ? 2 : 3) * DAY),
    location: seed % 2 === 0 ? "线上会议" : "",
    deadline: null,
    warnings: ["合成演示：请核对邮件原文，本事件未改变投递状态"],
    extracted_at: iso(NOW - DAY),
  };
}

export interface MockApplicationSeed {
  records: ApplicationRecord[];
  details: Record<string, ApplicationDetail>;
}

export function createMockApplicationSeed(): MockApplicationSeed {
  const jobs = MOCK_APPLICATION_JOB_CATALOG;
  const createdAt = (daysAgo: number) => iso(NOW - daysAgo * DAY);
  const specs: Array<{
    id: string;
    jobIndex: number;
    status: ApplicationStatus;
    createdDaysAgo: number;
    updatedDaysAgo: number;
    note: string;
  }> = [
    { id: "mock-app-1", jobIndex: 2, status: "submitted", createdDaysAgo: 7, updatedDaysAgo: 4, note: "合成演示备注：已记录本地模拟投递回执。" },
    { id: "mock-app-2", jobIndex: 1, status: "interviewing", createdDaysAgo: 10, updatedDaysAgo: 2, note: "合成演示备注：收到面试邮件事件，待核对。" },
    { id: "mock-app-3", jobIndex: 0, status: "draft", createdDaysAgo: 3, updatedDaysAgo: 3, note: "合成演示备注：已准备确认材料，等待发起模拟投递审批。" },
    { id: "mock-app-4", jobIndex: 4, status: "draft", createdDaysAgo: 2, updatedDaysAgo: 2, note: "合成演示备注：尚未生成材料。" },
    { id: "mock-app-5", jobIndex: 5, status: "interviewing", createdDaysAgo: 14, updatedDaysAgo: 5, note: "合成演示备注：笔试邮件事件待核对。" },
    { id: "mock-app-6", jobIndex: 6, status: "offered", createdDaysAgo: 21, updatedDaysAgo: 1, note: "合成演示备注：收到虚构 Offer。" },
    { id: "mock-app-7", jobIndex: 3, status: "rejected", createdDaysAgo: 18, updatedDaysAgo: 6, note: "合成演示备注：虚构流程未通过。" },
    { id: "mock-app-8", jobIndex: 7, status: "cancelled", createdDaysAgo: 12, updatedDaysAgo: 8, note: "合成演示备注：用户主动撤回。" },
  ];
  const records: ApplicationRecord[] = [];
  const details: Record<string, ApplicationDetail> = {};
  for (const [seed, spec] of specs.entries()) {
    const item = jobs[spec.jobIndex];
    const created = createdAt(spec.createdDaysAgo);
    const updated = createdAt(spec.updatedDaysAgo);
    const record: ApplicationRecord = {
      application_id: spec.id,
      job: snapshotOf(item),
      status: spec.status,
      source: "manual",
      resume_confirmed_at: MOCK_RESUME.confirmed_at,
      note: spec.note,
      created_at: created,
      updated_at: updated,
    };
    const materials: ApplicationMaterial[] = [];
    if (spec.status !== "draft" || spec.id === "mock-app-3") {
      materials.push(makeMaterial(
        record,
        "cover_letter",
        `合成演示材料（${item.job.company} · ${item.job.title}）\n\n您好！感谢您阅读这份合成材料。\n这是 Mock 模式下的虚构内容，不代表任何真实候选人或招聘方。`,
        true,
        1,
      ));
    }
    if (spec.id === "mock-app-3") {
      materials.push(makeMaterial(
        record,
        "self_intro",
        "合成演示自我介绍草稿：仅用于展示材料草稿状态。",
        false,
        2,
      ));
    }
    const approvals: ApplicationApprovalView[] = [];
    if (spec.id === "mock-app-1" && materials[0]) {
      approvals.push(makeExecutedApproval(record, materials[0], "mock-task-executed-1"));
    }
    const recruitmentEvents: ApplicationRecruitmentEvent[] = spec.status === "interviewing"
      ? [makeReplyEvent(record, seed)]
      : [];
    const recruitmentCandidates = recruitmentEvents.map(candidateActionFor);
    const feedbacks: ApplicationFeedback[] = [];
    if (spec.id === "mock-app-6") {
      feedbacks.push({
        feedback_id: "mock-feedback-1",
        source: "recruiter",
        content: "合成演示：招聘方通过虚构渠道发送了 Offer 信息。",
        related_status: "offered",
        occurred_at: updated,
        created_at: updated,
      });
    }
    if (spec.id === "mock-app-7") {
      feedbacks.push({
        feedback_id: "mock-feedback-2",
        source: "self_review",
        content: "合成演示复盘：这是虚构的求职复盘记录，不改变投递状态。",
        related_status: "rejected",
        occurred_at: updated,
        created_at: updated,
      });
    }
    const detail: ApplicationDetail = {
      application: record,
      next_actions: nextActionsFor(spec.status, seed),
      status_events: eventsFor(spec.status, created, updated),
      materials,
      approvals,
      feedbacks,
      recruitment_events: recruitmentEvents,
      recruitment_candidates: recruitmentCandidates,
      direct_transitions: directTransitions(spec.status),
      requires_approval_to_submit: spec.status === "draft",
      trusted_job: {
        job_identity: identityOf(record.job),
        snapshot_hash: item.snapshot_hash,
        source_label: item.source_label,
        origin: item.origin,
        snapshot_kind: item.snapshot_kind,
        recorded_at: item.recorded_at,
        current_snapshot: snapshotOf(item),
        matches_application_snapshot: true,
      },
      assistant_handoff_available: true,
      assistant_handoff_reason: "",
      warnings: [],
      generated_at: iso(NOW),
    };
    records.push(record);
    details[spec.id] = detail;
  }
  return { records, details };
}

export const MOCK_APPLICATIONS_WARNING = "Mock 合成演示数据：所有记录、时间线、材料、日程与回执均为虚构，不请求真实后端或模型。";

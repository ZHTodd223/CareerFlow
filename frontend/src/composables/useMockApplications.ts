/** 投递管理 Mock 控制器：全部合成数据与本地规则，不发起任何网络请求。 */
import { reactive, ref } from "vue";
import { MOCK_RESUME } from "@/mocks/jobs";
import {
  cloneMock,
  createMockApplicationSeed,
  MOCK_APPLICATION_JOB_CATALOG,
  MOCK_APPLICATIONS_WARNING,
} from "@/mocks/applications";
import { APPLICATION_STATUS_META, MATERIAL_TYPE_LABELS } from "@/lib/applications";
import type { JobItem, JobSnapshot } from "@/types/jobs";
import type {
  ApplicationAction,
  ApplicationApprovalView,
  ApplicationDetail,
  ApplicationMaterial,
  ApplicationRecord,
  ApplicationStatus,
  ApplicationsController,
  ApplicationWorkspace,
  ApplicationWorkspaceQuery,
  CreateApplicationPayload,
  MaterialType,
} from "@/types/applications";

const DIRECT_TRANSITIONS: Record<ApplicationStatus, ApplicationStatus[]> = {
  draft: ["cancelled"],
  submitted: ["interviewing", "rejected", "cancelled"],
  interviewing: ["offered", "rejected", "cancelled"],
  offered: [],
  rejected: [],
  cancelled: [],
};

function snapshotOf(job: JobItem["job"]): JobSnapshot {
  return {
    source: job.source,
    source_job_id: job.source_job_id,
    title: job.title,
    company: job.company,
    cities: [...job.cities],
    source_url: job.source_url,
  };
}

function identityOf(job: JobSnapshot): string {
  return `${job.source}:${job.source_job_id}`;
}

function approvalAction(view: ApplicationApprovalView): ApplicationAction | null {
  if (view.executionStatus === "awaiting_decision") {
    return {
      kind: "approval",
      title: "待你审批模拟投递（合成演示）",
      detail: "合成演示审批：批准后仅执行本地模拟提交。",
      due_at: view.createdAt,
      source: "人工审批（合成演示）",
      reference_id: view.taskId,
    };
  }
  if (view.executionStatus === "resumable" || view.executionStatus === "approved_not_executed") {
    return {
      kind: "approval",
      title: "审批已批准，模拟投递尚未执行（合成演示）",
      detail: "没有有效回执，不能视为模拟投递成功。",
      due_at: view.createdAt,
      source: "人工审批（合成演示）",
      reference_id: view.taskId,
    };
  }
  return null;
}

function sortByDue(actions: ApplicationAction[]): ApplicationAction[] {
  return [...actions].sort((left, right) => {
    const l = left.due_at ? Date.parse(left.due_at) : Number.POSITIVE_INFINITY;
    const r = right.due_at ? Date.parse(right.due_at) : Number.POSITIVE_INFINITY;
    return l - r;
  });
}

function syncApprovalActions(detail: ApplicationDetail): void {
  const others = detail.next_actions.filter((item) => item.kind !== "approval");
  const approvals = detail.approvals
    .map(approvalAction)
    .filter((item): item is ApplicationAction => item !== null);
  detail.next_actions = sortByDue([...approvals, ...others]);
}

export function useMockApplications(): ApplicationsController {
  const seed = createMockApplicationSeed();
  const records = ref<ApplicationRecord[]>(seed.records);
  const details = reactive<Record<string, ApplicationDetail>>(seed.details);
  const catalog = reactive(cloneMock(MOCK_APPLICATION_JOB_CATALOG));
  const loading = ref(false);
  const detailLoading = ref(false);
  const mutating = ref(false);
  const materialBusy = ref(false);
  const materialConflict = ref(false);
  const detailStale = ref(false);
  const error = ref("");
  const notice = ref("");
  const workspace = ref<ApplicationWorkspace | null>(null);
  const detail = ref<ApplicationDetail | null>(null);
  const detailError = ref("");
  const activeResume = ref(MOCK_RESUME);
  const activeResumeError = ref("");
  let sequence = 100;
  let detailRequestSeq = 0;

  function syncRecord(record: ApplicationRecord): void {
    const index = records.value.findIndex((item) => item.application_id === record.application_id);
    if (index >= 0) records.value[index] = cloneMock(record);
    const current = details[record.application_id];
    if (current) current.application = cloneMock(record);
    if (detail.value?.application.application_id === record.application_id) {
      detail.value = cloneMock(current);
    }
  }

  async function loadWorkspace(query: ApplicationWorkspaceQuery): Promise<boolean> {
    loading.value = true;
    error.value = "";
    await Promise.resolve();
    const counts: Record<ApplicationStatus, number> = {
      draft: 0, submitted: 0, interviewing: 0, offered: 0, rejected: 0, cancelled: 0,
    };
    for (const record of records.value) counts[record.status] += 1;
    const needle = query.keyword.trim().toLowerCase();
    const filtered = records.value.filter((record) => {
      if (query.status !== "all" && record.status !== query.status) return false;
      if (!needle) return true;
      return record.job.title.toLowerCase().includes(needle)
        || record.job.company.toLowerCase().includes(needle);
    });
    const sorted = [...filtered].sort((left, right) => {
      const field = query.sort === "updated_desc" ? "updated_at" : "created_at";
      const delta = Date.parse(left[field]) - Date.parse(right[field]);
      if (delta !== 0) return query.sort === "created_asc" ? delta : -delta;
      return left.application_id.localeCompare(right.application_id);
    });
    workspace.value = {
      summary: { total: records.value.length, counts },
      items: sorted.map((record) => ({
        application: cloneMock(record),
        next_action: cloneMock(details[record.application_id]?.next_actions[0] ?? null),
        recruitment_candidate_count: details[record.application_id]?.recruitment_candidates.length ?? 0,
      })),
      total_filtered: sorted.length,
      keyword: query.keyword.trim(),
      status: query.status === "all" ? null : query.status,
      sort: query.sort,
      generated_at: new Date().toISOString(),
      warnings: [],
      existing_job_identities: records.value.map((record) => identityOf(record.job)),
    };
    loading.value = false;
    return true;
  }

  async function loadDetail(applicationId: string): Promise<ApplicationDetail | null> {
    const seq = ++detailRequestSeq;
    detailLoading.value = true;
    detailError.value = "";
    detailStale.value = true;
    await Promise.resolve();
    if (seq !== detailRequestSeq) return null;
    const found = details[applicationId];
    if (!found) {
      detailLoading.value = false;
      detail.value = null;
      detailError.value = "Mock 演示中不存在该投递记录。";
      return null;
    }
    detailStale.value = false;
    detail.value = cloneMock(found);
    detailLoading.value = false;
    return cloneMock(found);
  }

  function clearDetail(): void {
    detailRequestSeq += 1;
    detailLoading.value = false;
    detailError.value = "";
    materialConflict.value = false;
    detailStale.value = false;
    detail.value = null;
  }

  function syncOpenDetail(target: ApplicationDetail): void {
    target.generated_at = new Date().toISOString();
    if (detail.value?.application.application_id === target.application.application_id) {
      detail.value = cloneMock(target);
    }
  }

  async function generateMaterial(
    applicationId: string,
    materialType: MaterialType,
    consented: boolean,
  ): Promise<boolean> {
    if (mutating.value) return false;
    error.value = "";
    notice.value = "";
    materialConflict.value = false;
    if (consented !== true) {
      error.value = "Mock 合成演示：请先勾选明确授权，再生成材料草稿。";
      return false;
    }
    mutating.value = true;
    materialBusy.value = true;
    await Promise.resolve();
    const target = details[applicationId];
    if (!target) {
      mutating.value = false;
      materialBusy.value = false;
      error.value = "Mock 演示中不存在该投递记录。";
      return false;
    }
    const now = new Date().toISOString();
    const typeLabel = MATERIAL_TYPE_LABELS[materialType] ?? materialType;
    const content = `合成演示${typeLabel}草稿\n\n您好，我是林知夏，目标岗位为 ${target.application.job.title} · ${target.application.job.company}。\n\n本内容为 Mock 合成演示，仅保存在当前页面内存，不调用外部模型，也不会投递或发信。`;
    const material: ApplicationMaterial = {
      material_id: `mock-material-${applicationId}-${++sequence}`,
      application_id: applicationId,
      material_type: materialType,
      job_identity: identityOf(target.application.job),
      draft: {
        material_type: materialType,
        content,
        facts: [{
          statement: "林知夏",
          resume_field: "profile.name",
          evidence: "姓名：林知夏",
          user_supplied: false,
          is_placeholder: false,
        }],
        unsupported_claims: [],
        resume_confirmed_at: MOCK_RESUME.confirmed_at,
        revision: 0,
      },
      confirmed: null,
      revision: 0,
      created_at: now,
      updated_at: now,
    };
    target.materials.unshift(material);
    syncOpenDetail(target);
    notice.value = "Mock 合成演示：已生成材料草稿（虚构）；请修改、核验并由你人工确认。";
    mutating.value = false;
    materialBusy.value = false;
    return true;
  }

  async function updateMaterialDraft(
    materialId: string,
    content: string,
    expectedRevision: number,
    expectedConfirmedAt: string | null,
  ): Promise<boolean> {
    if (mutating.value) return false;
    error.value = "";
    notice.value = "";
    materialConflict.value = false;
    mutating.value = true;
    materialBusy.value = true;
    await Promise.resolve();
    const currentId = detail.value?.application.application_id;
    const target = currentId ? details[currentId] : undefined;
    const material = target?.materials.find((item) => item.material_id === materialId);
    if (!target || !material || !material.draft) {
      mutating.value = false;
      materialBusy.value = false;
      error.value = "Mock 演示中不存在可编辑的材料草稿。";
      return false;
    }
    const actualConfirmedAt = material.confirmed?.confirmed_at ?? null;
    if (material.revision !== expectedRevision || actualConfirmedAt !== expectedConfirmedAt) {
      materialConflict.value = true;
      error.value = "材料版本或确认状态已变化（Mock 合成演示：版本不一致）你的未保存文本仍保留在输入框中；请先点击“重新加载投递详情”核对最新版本后再保存。";
      mutating.value = false;
      materialBusy.value = false;
      return false;
    }
    if (!content.trim()) {
      mutating.value = false;
      materialBusy.value = false;
      error.value = "Mock 合成演示：材料正文不能为空，未保存修改。";
      return false;
    }
    const normalized = content.trim();
    if (normalized !== material.draft.content) {
      const now = new Date().toISOString();
      material.draft = {
        ...material.draft,
        content: normalized,
        unsupported_claims: [],
        revision: material.draft.revision + 1,
      };
      material.confirmed = null;
      material.revision += 1;
      material.updated_at = now;
      syncOpenDetail(target);
      notice.value = "Mock 合成演示：已保存修改并重新核验（虚构）；旧确认快照已失效，请重新人工确认。";
    } else {
      notice.value = "Mock 合成演示：正文未变化，无需重新保存。";
    }
    mutating.value = false;
    materialBusy.value = false;
    return true;
  }

  async function confirmMaterial(
    materialId: string,
    expectedRevision: number,
    expectedConfirmedAt: string | null,
    acknowledged: boolean,
  ): Promise<boolean> {
    if (mutating.value) return false;
    error.value = "";
    notice.value = "";
    materialConflict.value = false;
    if (acknowledged !== true) {
      error.value = "Mock 合成演示：请先勾选人工确认，再生成材料快照。";
      return false;
    }
    mutating.value = true;
    materialBusy.value = true;
    await Promise.resolve();
    const currentId = detail.value?.application.application_id;
    const target = currentId ? details[currentId] : undefined;
    const material = target?.materials.find((item) => item.material_id === materialId);
    if (!target || !material || !material.draft) {
      mutating.value = false;
      materialBusy.value = false;
      error.value = "Mock 演示中不存在可确认的材料草稿。";
      return false;
    }
    const actualConfirmedAt = material.confirmed?.confirmed_at ?? null;
    if (material.revision !== expectedRevision || actualConfirmedAt !== expectedConfirmedAt) {
      materialConflict.value = true;
      error.value = "材料版本或确认状态已变化（Mock 合成演示：版本不一致）你的未保存文本仍保留在输入框中；请先点击“重新加载投递详情”核对最新版本后再保存。";
      mutating.value = false;
      materialBusy.value = false;
      return false;
    }
    if (material.draft.unsupported_claims.length) {
      mutating.value = false;
      materialBusy.value = false;
      error.value = `Mock 合成演示：草稿仍有 ${material.draft.unsupported_claims.length} 条未解决断言，不能确认。`;
      return false;
    }
    if (material.confirmed && material.confirmed.content === material.draft.content) {
      notice.value = "Mock 合成演示：同一草稿重复确认保持幂等，返回同一快照。";
      mutating.value = false;
      materialBusy.value = false;
      return true;
    }
    const now = new Date().toISOString();
    material.confirmed = {
      material_type: material.draft.material_type,
      content: material.draft.content,
      facts: cloneMock(material.draft.facts),
      confirmed_at: now,
      resume_confirmed_at: material.draft.resume_confirmed_at,
      job_identity: material.job_identity,
    };
    material.updated_at = now;
    syncOpenDetail(target);
    notice.value = "Mock 合成演示：已由你人工确认并生成材料快照（虚构）。";
    mutating.value = false;
    materialBusy.value = false;
    return true;
  }

  async function createApplication(payload: CreateApplicationPayload): Promise<ApplicationRecord | null> {
    if (mutating.value) return null;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    await Promise.resolve();
    const item = catalog.find(
      (candidate) => identityOf(snapshotOf(candidate.job)) === payload.job_identity
        && candidate.snapshot_hash === payload.snapshot_hash,
    );
    if (!item) {
      mutating.value = false;
      error.value = "Mock 校验：没有匹配的服务端可信岗位快照，请重新选择岗位。";
      return null;
    }
    if (records.value.some((record) => identityOf(record.job) === payload.job_identity)) {
      mutating.value = false;
      error.value = "Mock 校验：该岗位已有投递记录，已阻止重复创建。";
      return null;
    }
    const now = new Date().toISOString();
    const record: ApplicationRecord = {
      application_id: `mock-created-${++sequence}`,
      job: snapshotOf(item.job),
      status: "draft",
      source: "manual",
      resume_confirmed_at: MOCK_RESUME.confirmed_at,
      note: payload.note.trim(),
      created_at: now,
      updated_at: now,
    };
    const created: ApplicationDetail = {
      application: cloneMock(record),
      next_actions: [],
      status_events: [],
      materials: [],
      approvals: [],
      feedbacks: [],
      recruitment_events: [],
      recruitment_candidates: [],
      direct_transitions: ["cancelled"],
      requires_approval_to_submit: true,
      trusted_job: {
        job_identity: payload.job_identity,
        snapshot_hash: item.snapshot_hash,
        source_label: item.source_label,
        origin: item.origin,
        snapshot_kind: item.snapshot_kind,
        recorded_at: item.recorded_at,
        current_snapshot: snapshotOf(item.job),
        matches_application_snapshot: true,
      },
      assistant_handoff_available: true,
      assistant_handoff_reason: "",
      warnings: [MOCK_APPLICATIONS_WARNING],
      generated_at: now,
    };
    records.value = [cloneMock(record), ...records.value];
    details[record.application_id] = created;
    notice.value = "Mock 合成演示：已创建待投递记录。";
    mutating.value = false;
    return cloneMock(record);
  }

  async function transitionStatus(
    applicationId: string,
    status: ApplicationStatus,
    reason: string,
  ): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    await Promise.resolve();
    const record = records.value.find((item) => item.application_id === applicationId);
    const target = details[applicationId];
    if (!record || !target) {
      mutating.value = false;
      error.value = "Mock 演示中不存在该投递记录。";
      return false;
    }
    if (record.status === status) {
      notice.value = "状态未变化。";
      mutating.value = false;
      return true;
    }
    if (!DIRECT_TRANSITIONS[record.status].includes(status)) {
      mutating.value = false;
      error.value = `Mock 状态机不允许从「${APPLICATION_STATUS_META[record.status].label}」直接转换到「${APPLICATION_STATUS_META[status].label}」。`;
      return false;
    }
    const now = new Date().toISOString();
    const updated: ApplicationRecord = { ...cloneMock(record), status, updated_at: now };
    target.status_events.push({
      from_status: record.status,
      to_status: status,
      reason: reason.trim() || "Mock 合成演示：手动推进状态",
      occurred_at: now,
    });
    target.direct_transitions = [...DIRECT_TRANSITIONS[status]];
    target.requires_approval_to_submit = status === "draft";
    target.generated_at = now;
    syncRecord(updated);
    notice.value = `Mock 合成演示：状态已更新为「${APPLICATION_STATUS_META[status].label}」。`;
    mutating.value = false;
    return true;
  }

  async function createApproval(applicationId: string, materialId: string): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    await Promise.resolve();
    const target = details[applicationId];
    if (!target) {
      mutating.value = false;
      error.value = "Mock 演示中不存在该投递记录。";
      return false;
    }
    const material = target.materials.find((item) => item.material_id === materialId);
    if (target.application.status !== "draft") {
      mutating.value = false;
      error.value = "Mock 状态机：只有待投递记录可以发起模拟投递审批。";
      return false;
    }
    if (!material || !material.confirmed) {
      mutating.value = false;
      error.value = "Mock 审批：只能绑定该投递下已确认的材料快照。";
      return false;
    }
    const active = target.approvals.find(
      (item) => item.materialId === materialId
        && (item.executionStatus === "awaiting_decision" || item.canResume || item.executionStatus === "approved_not_executed"),
    );
    if (active) {
      notice.value = "Mock 合成演示：复用了同一材料版本的有效审批任务，没有重复创建。";
      mutating.value = false;
      return true;
    }
    const now = new Date().toISOString();
    target.approvals.unshift({
      taskId: `mock-task-${++sequence}`,
      applicationId,
      materialId,
      materialVersion: material.revision,
      materialFingerprint: `mock-fingerprint-${sequence}`,
      action: "submit_application",
      createdAt: now,
      decidedAt: null,
      decision: null,
      stage: "awaiting_approval",
      outcome: null,
      awaitingApproval: true,
      canResume: false,
      request: null,
      receipt: null,
      invalidReason: null,
      pendingNodes: ["execute"],
      checkpointError: null,
      staleReason: null,
      jobTitle: target.application.job.title,
      company: target.application.job.company,
      location: target.application.job.cities.join("、"),
      materialType: material.material_type,
      executionStatus: "awaiting_decision",
      receiptValid: false,
    });
    syncApprovalActions(target);
    if (detail.value?.application.application_id === target.application.application_id) {
      detail.value = cloneMock(target);
    }
    notice.value = "Mock 合成演示：已创建模拟投递审批任务；仍需你明确批准或拒绝。";
    mutating.value = false;
    return true;
  }

  async function decideApproval(taskId: string, decision: "approved" | "rejected"): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    await Promise.resolve();
    let target: ApplicationDetail | null = null;
    let view: ApplicationApprovalView | null = null;
    for (const detailValue of Object.values(details)) {
      const found = detailValue.approvals.find((item) => item.taskId === taskId);
      if (found) {
        target = detailValue;
        view = found;
        break;
      }
    }
    if (!target || !view) {
      mutating.value = false;
      error.value = "Mock 演示中不存在该审批任务。";
      return false;
    }
    if (view.decision !== null) {
      notice.value = "Mock 合成演示：审批已有首次决定，后续请求保持幂等。";
      mutating.value = false;
      return true;
    }
    const now = new Date().toISOString();
    view.decision = decision;
    view.decidedAt = now;
    view.awaitingApproval = false;
    if (decision === "rejected") {
      view.executionStatus = "rejected";
      view.outcome = "rejected";
      view.receiptValid = false;
      notice.value = "Mock 合成演示：已拒绝模拟投递，没有执行提交或生成回执。";
    } else if (target.application.status === "draft") {
      view.executionStatus = "executed";
      view.outcome = "executed";
      view.stage = "done";
      view.receiptValid = true;
      view.receipt = {
        task_id: taskId,
        application_id: target.application.application_id,
        material_id: view.materialId,
        material_version: view.materialVersion,
        material_fingerprint: view.materialFingerprint,
        channel: "simulated",
        submitted_at: now,
        message: "Mock 合成演示：已记录本地模拟投递回执（不会向招聘方发送）。",
      };
      const before = target.application.status;
      const updated: ApplicationRecord = { ...cloneMock(target.application), status: "submitted", updated_at: now };
      target.status_events.push({
        from_status: before,
        to_status: "submitted",
        reason: `Mock 合成演示：人工审批通过（任务 ${taskId}）`,
        occurred_at: now,
      });
      target.direct_transitions = [...DIRECT_TRANSITIONS.submitted];
      target.requires_approval_to_submit = false;
      syncRecord(updated);
      notice.value = "Mock 合成演示：审批通过并取得本地模拟投递回执。";
    } else {
      view.executionStatus = "invalid";
      view.outcome = "invalid";
      view.invalidReason = "Mock 合成演示：投递已不是待投递状态，审批失效。";
      notice.value = "Mock 合成演示：审批已失效，没有执行模拟提交。";
    }
    target.generated_at = now;
    syncApprovalActions(target);
    if (detail.value?.application.application_id === target.application.application_id) {
      detail.value = cloneMock(target);
    }
    mutating.value = false;
    return true;
  }

  async function resumeApproval(taskId: string): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    await Promise.resolve();
    for (const target of Object.values(details)) {
      const view = target.approvals.find((item) => item.taskId === taskId);
      if (!view) continue;
      if (!view.canResume) {
        mutating.value = false;
        error.value = "Mock 审批：只有已批准但执行中断的任务可以恢复。";
        return false;
      }
      view.canResume = false;
      view.executionStatus = "executed";
      view.outcome = "executed";
      view.receiptValid = true;
      view.receipt = {
        task_id: taskId,
        application_id: target.application.application_id,
        material_id: view.materialId,
        material_version: view.materialVersion,
        material_fingerprint: view.materialFingerprint,
        channel: "simulated",
        submitted_at: new Date().toISOString(),
        message: "Mock 合成演示：受控恢复后写入本地模拟回执。",
      };
      const now = new Date().toISOString();
      target.status_events.push({
        from_status: target.application.status,
        to_status: "submitted",
        reason: `Mock 合成演示：人工审批恢复执行（任务 ${taskId}）`,
        occurred_at: now,
      });
      syncRecord({ ...cloneMock(target.application), status: "submitted", updated_at: now });
      target.direct_transitions = [...DIRECT_TRANSITIONS.submitted];
      target.requires_approval_to_submit = false;
      syncApprovalActions(target);
      notice.value = "Mock 合成演示：已恢复执行并取得本地模拟回执。";
      if (detail.value?.application.application_id === target.application.application_id) {
        detail.value = cloneMock(target);
      }
      mutating.value = false;
      return true;
    }
    mutating.value = false;
    error.value = "Mock 演示中不存在该审批任务。";
    return false;
  }

  async function handoffToAssistant(
    _applicationId: string,
    _purpose: "analysis" | "materials" = "analysis",
  ): Promise<string | null> {
    notice.value = "Mock 合成演示：已模拟绑定投递与可信岗位上下文；不会发送消息、请求后端或调用模型。";
    return "mock-session";
  }

  async function loadTrustedJobs(): Promise<JobItem[]> {
    await Promise.resolve();
    return cloneMock(catalog);
  }

  function registerJobCandidate(item: JobItem): void {
    const identity = `${item.job.source}:${item.job.source_job_id}`;
    const index = catalog.findIndex((candidate) => `${candidate.job.source}:${candidate.job.source_job_id}` === identity);
    if (index >= 0) catalog[index] = cloneMock(item);
    else catalog.unshift(cloneMock(item));
  }

  return reactive({
    isMock: true,
    loading,
    detailLoading,
    mutating,
    materialBusy,
    materialConflict,
    detailStale,
    error,
    notice,
    workspace,
    detail,
    detailError,
    activeResume,
    activeResumeError,
    loadWorkspace,
    loadDetail,
    clearDetail,
    createApplication,
    transitionStatus,
    generateMaterial,
    updateMaterialDraft,
    confirmMaterial,
    createApproval,
    decideApproval,
    resumeApproval,
    handoffToAssistant,
    loadTrustedJobs,
    registerJobCandidate,
    clearFeedback: () => {
      error.value = "";
      notice.value = "";
      detailError.value = "";
      materialConflict.value = false;
    },
  }) as ApplicationsController;
}

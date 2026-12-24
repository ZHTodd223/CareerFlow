/** 投递管理真实模式控制器：接口失败只展示真实错误，不降级到 Mock。 */
import { reactive, ref } from "vue";
import { assistantApi } from "@/services/assistantApi";
import { applicationsApi, ApplicationsApiError } from "@/services/applicationsApi";
import { jobsApi } from "@/services/jobsApi";
import { APPLICATION_STATUS_META } from "@/lib/applications";
import type { ActiveResumeInfo, JobItem } from "@/types/jobs";
import type {
  ApplicationAssistantPurpose,
  ApplicationDetail,
  ApplicationRecord,
  ApplicationStatus,
  ApplicationTrustedJobRef,
  ApplicationsController,
  ApplicationWorkspace,
  ApplicationWorkspaceQuery,
  CreateApplicationPayload,
  MaterialType,
} from "@/types/applications";

function messageOf(error: unknown): string {
  if (error instanceof ApplicationsApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "请求失败，请检查本地后端服务状态。";
}

export function useRealApplications(): ApplicationsController {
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
  const activeResume = ref<ActiveResumeInfo | null>(null);
  const activeResumeError = ref("");
  let workspaceRequestSeq = 0;
  let detailRequestSeq = 0;

  async function refreshActiveResume(): Promise<void> {
    activeResumeError.value = "";
    try {
      activeResume.value = await jobsApi.getActiveResume();
    } catch (err: unknown) {
      activeResume.value = null;
      activeResumeError.value = `读取当前已确认简历失败：${messageOf(err)}`;
    }
  }

  async function loadWorkspace(query: ApplicationWorkspaceQuery): Promise<boolean> {
    const seq = ++workspaceRequestSeq;
    loading.value = true;
    error.value = "";
    try {
      const [result] = await Promise.all([
        applicationsApi.getWorkspace(query),
        refreshActiveResume(),
      ]);
      if (seq !== workspaceRequestSeq) return false;
      workspace.value = result;
      return true;
    } catch (err: unknown) {
      if (seq !== workspaceRequestSeq) return false;
      workspace.value = null;
      error.value = `读取投递管理数据失败：${messageOf(err)}`;
      return false;
    } finally {
      if (seq === workspaceRequestSeq) loading.value = false;
    }
  }

  async function loadDetail(applicationId: string): Promise<ApplicationDetail | null> {
    const seq = ++detailRequestSeq;
    detailLoading.value = true;
    detailError.value = "";
    if (detail.value?.application.application_id !== applicationId) {
      detail.value = null;
      detailStale.value = true;
    }
    try {
      const [result] = await Promise.all([
        applicationsApi.getDetail(applicationId),
        refreshActiveResume(),
      ]);
      if (seq !== detailRequestSeq) return null;
      detail.value = result;
      detailStale.value = false;
      return result;
    } catch (err: unknown) {
      if (seq !== detailRequestSeq) return null;
      detailError.value = `读取投递详情失败：${messageOf(err)}`;
      detailStale.value = true;
      return null;
    } finally {
      if (seq === detailRequestSeq) detailLoading.value = false;
    }
  }

  function clearDetail(): void {
    detailRequestSeq += 1;
    detailLoading.value = false;
    detailError.value = "";
    materialConflict.value = false;
    detailStale.value = false;
    detail.value = null;
  }

  function ensureDetailFresh(): boolean {
    if (!detailStale.value) return true;
    error.value = "当前投递详情已过期，请先点击「重新加载投递详情」成功刷新后，再继续生成、保存、人工确认、审批或状态推进。";
    return false;
  }

  function markRefreshFailure(successDescription: string): void {
    detailStale.value = true;
    error.value = `${successDescription}，但刷新投递详情失败：${detailError.value || "未知错误"} 当前详情已过期，请先点击「重新加载投递详情」；刷新成功前禁止继续生成、保存、人工确认、审批或状态推进，避免重复执行或基于过期详情操作。`;
  }

  async function completeMaterialWrite(
    applicationId: string,
    successDescription: string,
    successMessage: string,
  ): Promise<boolean> {
    const refreshed = await loadDetail(applicationId);
    if (!refreshed) {
      markRefreshFailure(successDescription);
      return true;
    }
    notice.value = successMessage;
    return true;
  }

  async function refreshOpenDetail(applicationId: string): Promise<boolean> {
    if (detail.value?.application.application_id !== applicationId) return true;
    return (await loadDetail(applicationId)) !== null;
  }

  /**
   * 由服务端按 application_id + 用途解析稳定会话（重命名不影响、标题碰撞不误用、删除/快照变化安全重建），
   * 并复核返回的会话归属与当前可信岗位快照。
   */
  async function resolveApplicationSession(
    applicationId: string,
    purpose: ApplicationAssistantPurpose,
    expectedJob: ApplicationTrustedJobRef | null | undefined,
  ): Promise<string> {
    const result = await applicationsApi.handoffToAssistant(applicationId, { purpose });
    if (result.application_id !== applicationId) {
      throw new ApplicationsApiError(
        409,
        "assistant_application_binding_conflict",
        "服务端返回的会话未绑定当前投递记录，已拒绝使用。",
      );
    }
    if (
      expectedJob
      && (result.job_identity !== expectedJob.job_identity
        || result.snapshot_hash !== expectedJob.snapshot_hash)
    ) {
      throw new ApplicationsApiError(
        409,
        "material_context_conflict",
        "当前可信岗位快照与投递详情不一致，请重新加载投递详情后再操作。",
      );
    }
    return result.session_id;
  }

  async function ensureMaterialSession(
    applicationId: string,
    expectedJob: ApplicationTrustedJobRef | null | undefined,
  ): Promise<string> {
    return resolveApplicationSession(applicationId, "materials", expectedJob);
  }

  function isMaterialConflict(err: unknown): boolean {
    return err instanceof ApplicationsApiError && err.status === 409 && err.code === "material_conflict";
  }

  function isMaterialContextConflict(err: unknown): boolean {
    return (
      err instanceof ApplicationsApiError
      && err.status === 409
      && err.code === "material_context_conflict"
    );
  }

  function materialConflictError(err: ApplicationsApiError): string {
    return `材料版本或确认状态已变化（${err.message}）当前投递详情已过期，你的未保存文本仍独立保留；请先点击“重新加载投递详情”核对最新版本后再继续操作。`;
  }

  async function createApplication(payload: CreateApplicationPayload): Promise<ApplicationRecord | null> {
    if (mutating.value) return null;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      const created = await applicationsApi.createFromTrustedJob(payload);
      notice.value = "投递记录已创建，初始状态为待投递。";
      return created;
    } catch (err: unknown) {
      error.value = `创建投递失败：${messageOf(err)}`;
      return null;
    } finally {
      mutating.value = false;
    }
  }

  async function transitionStatus(
    applicationId: string,
    status: ApplicationStatus,
    reason: string,
  ): Promise<boolean> {
    if (mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      await applicationsApi.transitionStatus(applicationId, status, reason);
      const refreshed = await refreshOpenDetail(applicationId);
      if (!refreshed) {
        markRefreshFailure(`投递状态已更新为「${APPLICATION_STATUS_META[status].label}」`);
        return true;
      }
      notice.value = `投递状态已更新为「${APPLICATION_STATUS_META[status].label}」。`;
      return true;
    } catch (err: unknown) {
      error.value = `更新投递状态失败：${messageOf(err)}`;
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function generateMaterial(
    applicationId: string,
    materialType: MaterialType,
    consented: boolean,
  ): Promise<boolean> {
    if (mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    if (consented !== true) {
      error.value = "请先勾选明确授权，再调用材料生成。";
      return false;
    }
    const seenResume = activeResume.value;
    const seenTrustedJob = detail.value?.trusted_job;
    if (
      !seenResume
      || !seenTrustedJob
      || seenTrustedJob.matches_application_snapshot !== true
      || detail.value?.assistant_handoff_available !== true
    ) {
      detailStale.value = true;
      error.value = "所见简历版本或可信岗位快照尚未就绪或已变化，旧授权已清除；请先重新加载投递详情核对当前简历版本与岗位快照后重新授权。";
      return false;
    }
    error.value = "";
    notice.value = "";
    materialConflict.value = false;
    mutating.value = true;
    materialBusy.value = true;
    try {
      try {
        const sessionId = await ensureMaterialSession(applicationId, seenTrustedJob);
        await applicationsApi.generateMaterial({
          session_id: sessionId,
          application_id: applicationId,
          material_type: materialType,
          consented: true,
          expected_resume_confirmed_at: seenResume.confirmed_at,
          expected_job_snapshot_hash: seenTrustedJob.snapshot_hash,
        });
      } catch (err: unknown) {
        if (isMaterialContextConflict(err)) {
          detailStale.value = true;
          error.value = `简历版本或岗位快照已变化（${messageOf(err)}）旧授权已清除，当前投递详情已过期；请先点击「重新加载投递详情」重新查看当前简历版本与岗位快照后再重新授权生成。`;
        } else {
          error.value = `生成材料失败：${messageOf(err)}`;
        }
        return false;
      }
      return await completeMaterialWrite(
        applicationId,
        "材料草稿已生成",
        "已生成材料草稿；请核对事实依据、修改并重新核验后，由你人工确认。",
      );
    } finally {
      mutating.value = false;
      materialBusy.value = false;
    }
  }

  async function updateMaterialDraft(
    materialId: string,
    content: string,
    expectedRevision: number,
    expectedConfirmedAt: string | null,
  ): Promise<boolean> {
    const applicationId = detail.value?.application.application_id;
    if (!applicationId || mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    if (!content.trim()) {
      error.value = "材料正文不能为空，未保存修改。";
      return false;
    }
    const seenTrustedJob = detail.value?.trusted_job;
    if (!seenTrustedJob || seenTrustedJob.matches_application_snapshot !== true) {
      detailStale.value = true;
      error.value = "可信岗位快照尚未就绪或已变化，请先重新加载投递详情核对后再保存。";
      return false;
    }
    error.value = "";
    notice.value = "";
    materialConflict.value = false;
    mutating.value = true;
    materialBusy.value = true;
    try {
      try {
        const sessionId = await ensureMaterialSession(applicationId, seenTrustedJob);
        await applicationsApi.updateMaterialDraft(materialId, {
          session_id: sessionId,
          expected_confirmed_at: expectedConfirmedAt,
          expected_revision: expectedRevision,
          content,
        });
      } catch (err: unknown) {
        if (isMaterialConflict(err)) {
          materialConflict.value = true;
          detailStale.value = true;
          error.value = materialConflictError(err as ApplicationsApiError);
        } else if (isMaterialContextConflict(err)) {
          detailStale.value = true;
          error.value = `岗位快照或会话绑定已变化（${messageOf(err)}）当前投递详情已过期；请先点击「重新加载投递详情」核对后再保存。`;
        } else {
          error.value = `保存材料修改失败：${messageOf(err)}`;
        }
        return false;
      }
      return await completeMaterialWrite(
        applicationId,
        "材料修改已保存并重新核验",
        "已保存修改并重新核验事实依据；旧确认快照已失效，请重新核对后人工确认。",
      );
    } finally {
      mutating.value = false;
      materialBusy.value = false;
    }
  }

  async function confirmMaterial(
    materialId: string,
    expectedRevision: number,
    expectedConfirmedAt: string | null,
    acknowledged: boolean,
  ): Promise<boolean> {
    const applicationId = detail.value?.application.application_id;
    if (!applicationId || mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    if (acknowledged !== true) {
      error.value = "请先勾选人工确认，再生成材料快照。";
      return false;
    }
    error.value = "";
    notice.value = "";
    materialConflict.value = false;
    mutating.value = true;
    materialBusy.value = true;
    try {
      try {
        await applicationsApi.confirmMaterial(materialId, {
          expected_revision: expectedRevision,
          expected_confirmed_at: expectedConfirmedAt,
          acknowledged: true,
        });
      } catch (err: unknown) {
        if (isMaterialConflict(err)) {
          materialConflict.value = true;
          detailStale.value = true;
          error.value = materialConflictError(err as ApplicationsApiError);
        } else {
          error.value = `人工确认材料失败：${messageOf(err)}`;
        }
        return false;
      }
      return await completeMaterialWrite(
        applicationId,
        "人工确认已提交并生成材料快照",
        "已由你人工确认并生成材料快照；请到审批区主动选择该材料后发起模拟投递审批。",
      );
    } finally {
      mutating.value = false;
      materialBusy.value = false;
    }
  }

  async function createApproval(applicationId: string, materialId: string): Promise<boolean> {
    if (mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      let result: Awaited<ReturnType<typeof assistantApi.createApproval>>;
      try {
        const expectedJob = detail.value?.trusted_job ?? null;
        if (!expectedJob || expectedJob.matches_application_snapshot !== true) {
          detailStale.value = true;
          throw new Error("可信岗位快照尚未就绪或已变化，请重新加载投递详情后再发起审批。");
        }
        const sessionId = await resolveApplicationSession(applicationId, "approval", expectedJob);
        result = await assistantApi.createApproval(sessionId, applicationId, materialId);
      } catch (err: unknown) {
        if (err instanceof ApplicationsApiError && err.status === 409) {
          detailStale.value = true;
        }
        error.value = `发起模拟投递审批失败：${messageOf(err)}`;
        return false;
      }
      const refreshed = await refreshOpenDetail(applicationId);
      if (!refreshed) {
        markRefreshFailure(result.created ? "模拟投递审批任务已创建" : "已复用同一材料版本的有效审批任务");
        return true;
      }
      notice.value = result.created
        ? "已创建模拟投递审批任务；请核对材料版本后由你批准或拒绝。"
        : "已复用同一材料版本的有效审批任务，没有重复创建。";
      return true;
    } finally {
      mutating.value = false;
    }
  }

  async function decideApproval(taskId: string, decision: "approved" | "rejected"): Promise<boolean> {
    if (mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      try {
        await assistantApi.decideApproval(taskId, decision);
      } catch (err: unknown) {
        error.value = `提交审批决定失败：${messageOf(err)}`;
        return false;
      }
      const currentId = detail.value?.application.application_id;
      const refreshed = currentId ? (await loadDetail(currentId)) !== null : true;
      if (!refreshed) {
        markRefreshFailure(decision === "approved" ? "审批决定已提交" : "审批拒绝决定已提交");
        return true;
      }
      const updated = detail.value?.approvals.find((item) => item.taskId === taskId);
      if (updated?.receiptValid) {
        notice.value = "人工审批已批准，且已收到本地模拟投递回执。";
      } else if (updated?.executionStatus === "rejected") {
        notice.value = "已拒绝本次模拟投递；没有执行提交，也没有回执。";
      } else if (updated?.canResume) {
        notice.value = "审批已批准，但执行中断；当前没有有效回执，可受控恢复。";
      } else {
        notice.value = "审批决定已提交；是否执行成功以详情中的执行状态与回执为准。";
      }
      return true;
    } finally {
      mutating.value = false;
    }
  }

  async function resumeApproval(taskId: string): Promise<boolean> {
    if (mutating.value) return false;
    if (!ensureDetailFresh()) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      try {
        await assistantApi.resumeApproval(taskId);
      } catch (err: unknown) {
        error.value = `恢复模拟投递执行失败：${messageOf(err)}`;
        return false;
      }
      const currentId = detail.value?.application.application_id;
      const refreshed = currentId ? (await loadDetail(currentId)) !== null : true;
      if (!refreshed) {
        markRefreshFailure("恢复模拟投递执行请求已提交");
        return true;
      }
      const updated = detail.value?.approvals.find((item) => item.taskId === taskId);
      notice.value = updated?.receiptValid
        ? "恢复执行完成，已取得本地模拟投递回执。"
        : "已请求恢复执行；请以最新执行状态与回执为准。";
      return true;
    } finally {
      mutating.value = false;
    }
  }

  async function handoffToAssistant(
    applicationId: string,
    purpose: "analysis" | "materials" = "analysis",
  ): Promise<string | null> {
    if (mutating.value) return null;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      const expectedJob = detail.value?.application.application_id === applicationId
        ? detail.value.trusted_job
        : null;
      const sessionId = await resolveApplicationSession(applicationId, purpose, expectedJob);
      notice.value = "已绑定服务端投递与可信岗位上下文；发送由你在 AI 助手中确认。";
      return sessionId;
    } catch (err: unknown) {
      error.value = `交接投递上下文到 AI 助手失败：${messageOf(err)}`;
      return null;
    } finally {
      mutating.value = false;
    }
  }

  async function loadTrustedJobs(): Promise<JobItem[]> {
    try {
      return await jobsApi.listTrustedJobs();
    } catch (err: unknown) {
      error.value = `读取可信岗位失败：${messageOf(err)}`;
      return [];
    }
  }

  return reactive({
    isMock: false,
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
    registerJobCandidate: () => {},
    clearFeedback: () => {
      error.value = "";
      notice.value = "";
      detailError.value = "";
      materialConflict.value = false;
    },
  }) as ApplicationsController;
}

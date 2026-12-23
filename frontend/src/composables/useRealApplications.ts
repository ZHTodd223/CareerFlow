/** 投递管理真实模式控制器：接口失败只展示真实错误，不降级到 Mock。 */
import { reactive, ref } from "vue";
import { assistantApi } from "@/services/assistantApi";
import { applicationsApi, ApplicationsApiError } from "@/services/applicationsApi";
import { jobsApi } from "@/services/jobsApi";
import { APPLICATION_STATUS_META } from "@/lib/applications";
import type { ActiveResumeInfo, JobItem } from "@/types/jobs";
import type {
  ApplicationDetail,
  ApplicationRecord,
  ApplicationStatus,
  ApplicationsController,
  ApplicationWorkspace,
  ApplicationWorkspaceQuery,
  CreateApplicationPayload,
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
    if (detail.value?.application.application_id !== applicationId) detail.value = null;
    try {
      const result = await applicationsApi.getDetail(applicationId);
      if (seq !== detailRequestSeq) return null;
      detail.value = result;
      return result;
    } catch (err: unknown) {
      if (seq !== detailRequestSeq) return null;
      detailError.value = `读取投递详情失败：${messageOf(err)}`;
      return null;
    } finally {
      if (seq === detailRequestSeq) detailLoading.value = false;
    }
  }

  function clearDetail(): void {
    detailRequestSeq += 1;
    detailLoading.value = false;
    detailError.value = "";
    detail.value = null;
  }

  async function refreshOpenDetail(applicationId: string): Promise<void> {
    if (detail.value?.application.application_id === applicationId) {
      await loadDetail(applicationId);
    }
  }

  async function resolveAssistantSession(): Promise<string> {
    const sessions = await assistantApi.listSessions();
    if (sessions.length) return sessions[0].id;
    const created = await assistantApi.createSession("投递管理");
    return created.id;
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
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      await applicationsApi.transitionStatus(applicationId, status, reason);
      await refreshOpenDetail(applicationId);
      notice.value = `投递状态已更新为「${APPLICATION_STATUS_META[status].label}」。`;
      return true;
    } catch (err: unknown) {
      error.value = `更新投递状态失败：${messageOf(err)}`;
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function createApproval(applicationId: string, materialId: string): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      const sessionId = await resolveAssistantSession();
      const result = await assistantApi.createApproval(sessionId, applicationId, materialId);
      await refreshOpenDetail(applicationId);
      notice.value = result.created
        ? "已创建模拟投递审批任务；请核对材料版本后由你批准或拒绝。"
        : "已复用同一材料版本的有效审批任务，没有重复创建。";
      return true;
    } catch (err: unknown) {
      error.value = `发起模拟投递审批失败：${messageOf(err)}`;
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function decideApproval(taskId: string, decision: "approved" | "rejected"): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      await assistantApi.decideApproval(taskId, decision);
      const currentId = detail.value?.application.application_id;
      if (currentId) await loadDetail(currentId);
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
    } catch (err: unknown) {
      error.value = `提交审批决定失败：${messageOf(err)}`;
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function resumeApproval(taskId: string): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      await assistantApi.resumeApproval(taskId);
      const currentId = detail.value?.application.application_id;
      if (currentId) await loadDetail(currentId);
      const updated = detail.value?.approvals.find((item) => item.taskId === taskId);
      notice.value = updated?.receiptValid
        ? "恢复执行完成，已取得本地模拟投递回执。"
        : "已请求恢复执行；请以最新执行状态与回执为准。";
      return true;
    } catch (err: unknown) {
      error.value = `恢复模拟投递执行失败：${messageOf(err)}`;
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function handoffToAssistant(applicationId: string): Promise<boolean> {
    if (mutating.value) return false;
    mutating.value = true;
    error.value = "";
    notice.value = "";
    try {
      const sessionId = await resolveAssistantSession();
      await applicationsApi.handoffToAssistant(applicationId, sessionId);
      notice.value = "已绑定服务端投递与可信岗位上下文；发送由你在 AI 助手中确认。";
      return true;
    } catch (err: unknown) {
      error.value = `交接投递上下文到 AI 助手失败：${messageOf(err)}`;
      return false;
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
    },
  }) as ApplicationsController;
}

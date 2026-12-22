/** 投递管理展示辅助：只映射后端真实枚举与事实，不根据状态编造历史。 */
import type { ApprovalBlock } from "@/types/assistant";
import type {
  ApplicationAction,
  ApplicationApprovalView,
  ApplicationMaterial,
  ApplicationSummary,
  ApplicationStatus,
  FeedbackSource,
  MailEventType,
  MaterialType,
} from "@/types/applications";

export type JourneyStageKey = "draft" | "submitted" | "written_test" | "interviewing" | "offered" | "closed";

export interface JourneyStageDefinition {
  key: JourneyStageKey;
  label: string;
  status: ApplicationStatus | null;
  hint: string;
}

export const JOURNEY_STAGE_DEFINITIONS: JourneyStageDefinition[] = [
  { key: "draft", label: "待投递", status: "draft", hint: "当前仍为草稿" },
  { key: "submitted", label: "已投递", status: "submitted", hint: "已有本地模拟投递回执" },
  { key: "written_test", label: "笔试", status: null, hint: "暂未独立统计；现有状态机未单列，笔试只能从招聘事件中查看" },
  { key: "interviewing", label: "面试", status: "interviewing", hint: "当前处于面试阶段" },
  { key: "offered", label: "Offer", status: "offered", hint: "已获得 Offer" },
];

export function summaryStageCount(summary: ApplicationSummary | null, stage: JourneyStageKey): number {
  if (!summary) return 0;
  if (stage === "closed") return summary.counts.rejected + summary.counts.cancelled;
  if (stage === "written_test") return 0;
  return summary.counts[stage] ?? 0;
}

export const APPLICATION_STATUS_ORDER: ApplicationStatus[] = [
  "draft", "submitted", "interviewing", "offered", "rejected", "cancelled",
];

export interface StatusMeta {
  label: string;
  shortLabel: string;
  description: string;
  dotClass: string;
  badgeClass: string;
}

export const APPLICATION_STATUS_META: Record<ApplicationStatus, StatusMeta> = {
  draft: {
    label: "待投递",
    shortLabel: "待投递",
    description: "本地草稿。提交操作需先关联已确认材料并完成人工审批。",
    dotClass: "bg-[#8A8FA5]",
    badgeClass: "border-[#E3E5F0] bg-[#F5F6FA] text-[#666B82]",
  },
  submitted: {
    label: "已投递",
    shortLabel: "已投递",
    description: "已记录本地模拟投递回执，等待后续招聘进展。",
    dotClass: "bg-[#6366F1]",
    badgeClass: "border-[#D9DDF9] bg-[#EEF0FF] text-[#4F46E5]",
  },
  interviewing: {
    label: "面试中",
    shortLabel: "面试",
    description: "正在推进面试阶段；笔试不单列为投递状态。",
    dotClass: "bg-[#D68A20]",
    badgeClass: "border-[#F3D9B1] bg-[#FFF8EC] text-[#9A5B0B]",
  },
  offered: {
    label: "已获 Offer",
    shortLabel: "Offer",
    description: "已记录获得 Offer 的投递结局。",
    dotClass: "bg-[#0E9F7A]",
    badgeClass: "border-[#BFE8D9] bg-[#EDFBF4] text-[#0A765C]",
  },
  rejected: {
    label: "已拒绝",
    shortLabel: "未通过",
    description: "已结束：未通过或拒绝。",
    dotClass: "bg-[#C45164]",
    badgeClass: "border-[#F3C7CD] bg-[#FFF1F3] text-[#A13D4D]",
  },
  cancelled: {
    label: "已撤回",
    shortLabel: "撤回",
    description: "已结束：用户撤回或取消。",
    dotClass: "bg-[#9196AB]",
    badgeClass: "border-[#E3E5F0] bg-[#F4F5F9] text-[#676C82]",
  },
};

export const MATERIAL_TYPE_LABELS: Record<MaterialType, string> = {
  resume_suggestion: "简历优化建议",
  cover_letter: "求职信",
  greeting: "打招呼话术",
  application_email: "投递邮件",
  self_intro: "自我介绍",
  interview_prep: "面试准备建议",
};

export const FEEDBACK_SOURCE_LABELS: Record<FeedbackSource, string> = {
  recruiter: "招聘方反馈",
  self_review: "个人复盘",
  unknown: "来源未确认",
};

export const MAIL_EVENT_TYPE_LABELS: Record<MailEventType, string> = {
  interview: "面试",
  written_test: "笔试",
  deadline: "截止时间",
  reschedule: "改期",
  cancellation: "取消",
  unknown: "未识别",
};

export const MAIL_EVENT_STATUS_LABELS: Record<string, string> = {
  extracted: "已抽取",
  needs_review: "待核对",
  linked: "已关联",
};

export function jobSourceLabel(source: string): string {
  const labels: Record<string, string> = {
    job_radar: "Job Radar",
    offerdao: "OfferDao",
    manual: "手动导入",
  };
  return labels[source] ?? source;
}

export function applicationRecordSourceLabel(source: string): string {
  const labels: Record<string, string> = {
    manual: "手动创建",
    simulated: "系统模拟",
    external: "外部记录",
  };
  return labels[source] ?? source;
}

export function materialTypeLabel(type: string | null | undefined): string {
  if (!type) return "已确认材料";
  return MATERIAL_TYPE_LABELS[type as MaterialType] ?? type;
}

function asDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

export function formatDateTimeCn(value: string | null | undefined): string {
  const date = asDate(value);
  if (!date) return value || "时间未提供";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatRecordDate(value: string | null | undefined): string {
  const date = asDate(value);
  if (!date) return "日期未提供";
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

export function formatActionDate(value: string | null | undefined): string {
  const date = asDate(value);
  if (!date) return "";
  return date.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function nextActionText(action: ApplicationAction | null | undefined): string {
  return action?.title || "暂无已关联安排";
}

export function companyInitial(company: string): string {
  return company.trim().slice(0, 1).toUpperCase() || "岗";
}

export function companyTone(company: string): string {
  const tones = [
    "bg-[#EEF0FF] text-[#4F46E5]",
    "bg-[#EAF7F4] text-[#0B7962]",
    "bg-[#FFF3E2] text-[#9A5B0B]",
    "bg-[#F2ECFF] text-[#6551B5]",
  ];
  let hash = 0;
  for (const char of company) hash = (hash * 31 + char.charCodeAt(0)) % 997;
  return tones[hash % tones.length];
}

export function materialSummary(material: ApplicationMaterial): string {
  const confirmed = material.confirmed ? "已确认快照" : "草稿";
  return `${materialTypeLabel(material.material_type)} · v${material.revision} · ${confirmed}`;
}

export function materialExcerpt(content: string, limit = 320): string {
  const text = content.trim();
  return text.length > limit ? `${text.slice(0, limit)}…` : text || "（空内容）";
}

export function approvalViewToBlock(view: ApplicationApprovalView): ApprovalBlock {
  const decision = view.decision;
  const receipt = view.receipt;
  const status = decision === "rejected" || view.outcome === "rejected"
    ? "rejected"
    : view.receiptValid || decision === "approved" || view.outcome === "executed"
      ? "approved"
      : "pending";
  let resultNote = "";
  if (view.receiptValid && receipt) {
    resultNote = receipt.message || "已记录本地模拟投递回执。";
  } else if (status === "rejected") {
    resultNote = "已拒绝本次模拟投递，未执行任何提交。";
  } else if (view.canResume) {
    resultNote = "审批已批准，但执行中断，可恢复执行。";
  } else if (view.outcome === "invalid" || view.outcome === "unknown") {
    resultNote = view.invalidReason || "任务状态异常，无法继续执行。";
  } else if (view.checkpointError) {
    resultNote = view.checkpointError;
  } else if (view.staleReason) {
    resultNote = view.staleReason;
  } else if (view.executionStatus === "approved_not_executed" || view.executionStatus === "resumable") {
    resultNote = "审批已批准，但业务提交尚未完成；这不代表模拟投递成功。";
  }
  const taskStage = view.awaitingApproval
    ? "awaiting_approval"
    : view.canResume
      ? "resumable"
      : (view.outcome || view.stage);
  return {
    id: `detail-approval-${view.taskId}`,
    type: "approval",
    approvalKey: view.taskId,
    applicationId: view.applicationId,
    materialId: view.materialId,
    materialVersion: `v${view.materialVersion} · ${materialTypeLabel(view.materialType)}`,
    jobTitle: view.jobTitle,
    company: view.company,
    location: view.location,
    status,
    taskStage,
    executionStatus: view.executionStatus,
    receiptValid: view.receiptValid,
    canResume: view.canResume,
    staleReason: view.staleReason || undefined,
    checkpointError: view.checkpointError || undefined,
    decidedAt: view.decidedAt || undefined,
    resultNote: resultNote || undefined,
    receiptChannel: view.receiptValid && receipt ? receipt.channel : undefined,
    receiptSubmittedAt: view.receiptValid && receipt ? receipt.submitted_at : undefined,
    receiptMessage: view.receiptValid && receipt ? receipt.message : undefined,
  };
}

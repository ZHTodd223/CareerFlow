<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import {
  AlertTriangle,
  CalendarDays,
  CircleAlert,
  Clock3,
  ExternalLink,
  FileText,
  History,
  LoaderCircle,
  Mail,
  MessageSquareText,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { SelectControl, type SelectOption } from "@/components/ui/select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "@/components/ui/sheet";
import HumanApprovalCard from "@/components/assistant/HumanApprovalCard.vue";
import { setPendingAssistantPrompt } from "@/composables/useAssistantHandoff";
import {
  APPLICATION_STATUS_META,
  FEEDBACK_SOURCE_LABELS,
  MAIL_EVENT_STATUS_LABELS,
  MAIL_EVENT_TYPE_LABELS,
  applicationRecordSourceLabel,
  approvalViewToBlock,
  companyInitial,
  companyTone,
  formatActionDate,
  formatDateTimeCn,
  jobSourceLabel,
  materialExcerpt,
  materialTypeLabel,
} from "@/lib/applications";
import type { ApplicationStatus, ApplicationsController } from "@/types/applications";

const props = defineProps<{
  open: boolean;
  applicationId: string | null;
  controller: ApplicationsController;
}>();
const emit = defineEmits<{
  close: [];
  changed: [];
}>();

const router = useRouter();
const transitionTarget = ref<ApplicationStatus | null>(null);
const transitionReason = ref("");
const transitionBusy = ref(false);
const approvalBusy = ref(false);
const handoffBusy = ref<"analysis" | "materials" | null>(null);
const selectedMaterialId = ref("");

const detail = computed(() => props.controller.detail);
const application = computed(() => detail.value?.application ?? null);
const isMock = computed(() => props.controller.isMock);
const confirmedMaterials = computed(
  () => detail.value?.materials.filter((item) => item.confirmed !== null) ?? [],
);
const confirmedMaterialOptions = computed<SelectOption[]>(() =>
  confirmedMaterials.value.map((item) => ({
    value: item.material_id,
    label: `v${item.revision} · ${materialTypeLabel(item.material_type)}`,
    hint: item.confirmed ? formatActionDate(item.confirmed.confirmed_at) : "",
  })),
);
const approvalBlocks = computed(
  () => detail.value?.approvals.map((view) => approvalViewToBlock(view)) ?? [],
);

watch(
  () => [props.open, props.applicationId] as const,
  ([isOpen, applicationId]) => {
    if (isOpen && applicationId) {
      props.controller.clearFeedback();
      selectedMaterialId.value = "";
      void props.controller.loadDetail(applicationId);
    } else if (!isOpen) {
      props.controller.clearDetail();
      selectedMaterialId.value = "";
    }
  },
  { immediate: true },
);

watch(
  confirmedMaterials,
  (materials) => {
    if (!materials.length) {
      selectedMaterialId.value = "";
      return;
    }
    if (!materials.some((item) => item.material_id === selectedMaterialId.value)) {
      selectedMaterialId.value = materials[0].material_id;
    }
  },
  { immediate: true },
);

const timeline = computed(() => {
  const current = application.value;
  if (!current) return [];
  const entries: Array<{
    kind: "created" | "status";
    occurred_at: string;
    title: string;
    detail: string;
    technical?: string;
  }> = [{
    kind: "created",
    occurred_at: current.created_at,
    title: "创建投递记录",
    detail: "记录时间线起点，不是一次状态变更事件。",
  }];
  for (const event of detail.value?.status_events ?? []) {
    const from = event.from_status ? APPLICATION_STATUS_META[event.from_status].label : "未记录";
    const to = APPLICATION_STATUS_META[event.to_status].label;
    const parsedReason = splitStatusReason(event.reason);
    entries.push({
      kind: "status",
      occurred_at: event.occurred_at,
      title: `${from} → ${to}`,
      detail: parsedReason.visible,
      technical: parsedReason.raw,
    });
  }
  entries.sort((left, right) => Date.parse(left.occurred_at) - Date.parse(right.occurred_at));
  return entries;
});

function splitStatusReason(reason: string): { visible: string; raw: string } {
  const trimmed = reason.trim();
  if (!trimmed) return { visible: "未填写原因", raw: "" };
  const marker = trimmed.match(/（task_id=[^）]+）/);
  if (!marker) return { visible: trimmed, raw: "" };
  return {
    visible: trimmed.replace(marker[0], "").trim() || "人工审批完成",
    raw: trimmed,
  };
}

function actionKindLabel(kind: string): string {
  if (kind === "approval") return "人工审批";
  if (kind === "schedule") return "智能日程";
  if (kind === "mail_event") return "招聘事件";
  return "下一步行动";
}

function transitionLabel(status: ApplicationStatus): string {
  if (status === "interviewing") return "标记进入面试";
  if (status === "offered") return "记录已获 Offer";
  if (status === "rejected") return "标记为已拒绝";
  if (status === "cancelled") return "撤回 / 取消投递";
  return `推进为「${APPLICATION_STATUS_META[status].label}」`;
}

function askTransition(status: ApplicationStatus): void {
  if (props.controller.mutating) return;
  transitionReason.value = "";
  transitionTarget.value = status;
}

function closeTransitionDialog(): void {
  if (transitionBusy.value) return;
  transitionTarget.value = null;
  transitionReason.value = "";
}

async function confirmTransition(): Promise<void> {
  const target = transitionTarget.value;
  const applicationId = props.applicationId;
  if (!target || !applicationId || transitionBusy.value || props.controller.mutating) return;
  transitionBusy.value = true;
  const ok = await props.controller.transitionStatus(applicationId, target, transitionReason.value.trim());
  transitionBusy.value = false;
  if (ok) {
    transitionTarget.value = null;
    transitionReason.value = "";
    emit("changed");
  }
}

async function reloadDetail(): Promise<void> {
  if (!props.applicationId || props.controller.detailLoading) return;
  props.controller.clearFeedback();
  await props.controller.loadDetail(props.applicationId);
}

async function createApproval(): Promise<void> {
  const applicationId = props.applicationId;
  const materialId = selectedMaterialId.value;
  if (!applicationId || !materialId || approvalBusy.value || props.controller.mutating) return;
  approvalBusy.value = true;
  const ok = await props.controller.createApproval(applicationId, materialId);
  approvalBusy.value = false;
  if (ok) emit("changed");
}

async function handleApprovalDecision(taskId: string, decision: "approved" | "rejected"): Promise<void> {
  if (approvalBusy.value || props.controller.mutating) return;
  approvalBusy.value = true;
  const ok = await props.controller.decideApproval(taskId, decision);
  approvalBusy.value = false;
  if (ok) emit("changed");
}

async function handleApprovalResume(taskId: string): Promise<void> {
  if (approvalBusy.value || props.controller.mutating) return;
  approvalBusy.value = true;
  const ok = await props.controller.resumeApproval(taskId);
  approvalBusy.value = false;
  if (ok) emit("changed");
}

async function handoff(purpose: "analysis" | "materials"): Promise<void> {
  const applicationId = props.applicationId;
  if (!applicationId || handoffBusy.value || !detail.value?.assistant_handoff_available) return;
  handoffBusy.value = purpose;
  const ok = await props.controller.handoffToAssistant(applicationId);
  handoffBusy.value = null;
  if (!ok) return;
  const current = application.value;
  const jobLabel = current ? `${current.job.title} · ${current.job.company}` : "该投递";
  const prompt = purpose === "analysis"
    ? `请只围绕已绑定的指定岗位与投递记录（${jobLabel}）分析当前投递进展；不要重新搜索或改用其他岗位；先说明仍需我授权的数据和不能确认的信息，不要自动发送、投递或创建审批。`
    : `请只围绕已绑定的指定岗位（${jobLabel}）准备投递材料草稿；不要重新搜索或改用其他岗位；仅生成草稿，不自动投递、发信或创建审批。`;
  setPendingAssistantPrompt(prompt.slice(0, 300));
  emit("close");
  await router.push({ name: "assistant" });
}

function handleSheetOpen(value: boolean): void {
  if (!value) emit("close");
}
</script>

<template>
  <Sheet :open="props.open" @update:open="handleSheetOpen">
    <SheetContent
      side="right"
      class="!w-full !max-w-none !bg-[#F6F7FB] !p-0 sm:!w-[640px]"
      close-label="关闭投递详情"
    >
      <div class="flex h-full min-h-0 flex-col">
        <header class="shrink-0 border-b border-[#E6E8F1] bg-white px-5 pb-4 pr-14 pt-5">
          <div class="flex items-center justify-between gap-2">
            <SheetTitle class="text-[15px] font-semibold text-[#242438]">投递详情</SheetTitle>
            <Button
              v-if="application"
              variant="ghost"
              size="icon-sm"
              aria-label="刷新投递详情"
              :disabled="props.controller.detailLoading"
              @click="reloadDetail"
            >
              <RefreshCw :size="14" :class="{ 'animate-spin': props.controller.detailLoading }" />
            </Button>
          </div>
          <SheetDescription class="sr-only">查看投递记录的真实状态、时间线、关联材料、招聘反馈与人工审批。</SheetDescription>

          <template v-if="application">
            <div class="mt-3 flex items-start gap-3">
              <span
                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-[12px] text-[16px] font-semibold"
                :class="companyTone(application.job.company)"
              >
                {{ companyInitial(application.job.company) }}
              </span>
              <div class="min-w-0 flex-1">
                <h2 class="break-words text-[17px] font-semibold leading-snug text-[#242438]">
                  {{ application.job.title }}
                </h2>
                <p class="mt-1 break-words text-[12.5px] text-[#656A82]">
                  {{ application.job.company }} · {{ application.job.cities.join('、') || '城市未提供' }}
                </p>
              </div>
            </div>
            <div class="mt-3 flex flex-wrap items-center gap-2">
              <span
                class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium"
                :class="APPLICATION_STATUS_META[application.status].badgeClass"
              >
                <span class="h-1.5 w-1.5 rounded-full" :class="APPLICATION_STATUS_META[application.status].dotClass" />
                {{ APPLICATION_STATUS_META[application.status].label }}
              </span>
              <span v-if="detail?.trusted_job?.matches_application_snapshot === true" class="rounded-full border border-[#DDE0F5] bg-[#F7F8FF] px-2.5 py-1 text-[10.5px] text-[#5D62A9]">
                可信岗位 · 投递快照字段一致
              </span>
              <span v-else-if="detail?.trusted_job" class="rounded-full border border-[#F3D9B1] bg-[#FFF8EC] px-2.5 py-1 text-[10.5px] text-[#9A5B0B]">
                可信岗位 · 当前快照与历史不同
              </span>
              <span v-else class="rounded-full border border-[#E3E5F0] bg-[#F8F9FC] px-2.5 py-1 text-[10.5px] text-[#7B8097]">
                无可信岗位快照
              </span>
              <span v-if="isMock" class="rounded-full border border-[#F3D9B1] bg-[#FFF8EC] px-2.5 py-1 text-[10.5px] text-[#9A5B0B]">合成演示数据</span>
            </div>
            <dl class="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 rounded-[10px] border border-[#ECEEF6] bg-[#FAFAFD] px-3 py-2.5 text-[11px] sm:grid-cols-3">
              <div class="min-w-0">
                <dt class="text-[#8A8EA4]">岗位来源</dt>
                <dd class="mt-0.5 truncate font-medium text-[#4F546B]">{{ jobSourceLabel(application.job.source) }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-[#8A8EA4]">记录来源</dt>
                <dd class="mt-0.5 truncate font-medium text-[#4F546B]">{{ applicationRecordSourceLabel(application.source) }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-[#8A8EA4]">记录日期</dt>
                <dd class="mt-0.5 truncate font-medium text-[#4F546B]">{{ formatDateTimeCn(application.created_at) }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-[#8A8EA4]">简历关联</dt>
                <dd class="mt-0.5 truncate font-medium text-[#4F546B]">
                  {{ application.resume_confirmed_at ? `已确认 · ${formatDateTimeCn(application.resume_confirmed_at)}` : '未关联已确认简历' }}
                </dd>
              </div>
              <div class="min-w-0">
                <dt class="text-[#8A8EA4]">最近更新</dt>
                <dd class="mt-0.5 truncate font-medium text-[#4F546B]">{{ formatDateTimeCn(application.updated_at) }}</dd>
              </div>
              <div v-if="application.job.source_url" class="min-w-0">
                <dt class="text-[#8A8EA4]">来源链接</dt>
                <dd class="mt-0.5 truncate">
                  <a
                    :href="application.job.source_url"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="inline-flex items-center gap-1 font-medium text-[#6366F1] hover:underline"
                  >
                    打开来源 <ExternalLink :size="11" />
                  </a>
                </dd>
              </div>
            </dl>
          </template>
        </header>

        <div class="min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-5">
          <div v-if="props.controller.error" class="mb-3 rounded-[9px] border border-[#F3C7C7] bg-[#FFF1F1] px-3 py-2.5 text-[12px] leading-relaxed text-[#B43B47]" role="alert">
            {{ props.controller.error }}
          </div>
          <div v-if="props.controller.detailError" class="mb-3 flex items-start gap-2 rounded-[9px] border border-[#F3C7C7] bg-[#FFF1F1] px-3 py-2.5 text-[12px] leading-relaxed text-[#B43B47]" role="alert">
            <span class="min-w-0 flex-1 break-words">{{ props.controller.detailError }}</span>
            <button type="button" class="shrink-0 font-medium text-[#8F3341] underline-offset-2 hover:underline" :disabled="props.controller.detailLoading" @click="reloadDetail">重试</button>
          </div>
          <div v-if="props.controller.notice" class="mb-3 rounded-[9px] border border-[#BDE8D4] bg-[#EDFBF4] px-3 py-2.5 text-[12px] leading-relaxed text-[#16855A]" role="status">
            {{ props.controller.notice }}
          </div>

          <div v-if="props.controller.detailLoading && !detail" class="flex flex-col gap-3" role="status" aria-label="正在加载投递详情">
            <div class="flex items-center gap-2 rounded-[10px] border border-dashed border-[#DDE0EC] bg-white px-4 py-5 text-[12px] text-[#7A7F96]">
              <LoaderCircle :size="15" class="animate-spin" /> 正在读取真实投递详情…
            </div>
            <div class="h-24 animate-pulse rounded-[12px] border border-[#E7E9F2] bg-white" />
            <div class="h-36 animate-pulse rounded-[12px] border border-[#E7E9F2] bg-white" />
          </div>

          <div v-else-if="props.controller.detailError && !detail" class="rounded-[12px] border border-[#F3C7C7] bg-white px-4 py-6 text-center">
            <CircleAlert :size="22" class="mx-auto text-[#C53B3B]" />
            <p class="mt-2 text-[13px] font-medium text-[#4B3040]">读取投递详情失败</p>
            <p class="mx-auto mt-1 max-w-[420px] break-words text-[11.5px] leading-relaxed text-[#8B5B67]">{{ props.controller.detailError }}</p>
            <Button variant="outline" size="sm" class="mt-3 !h-8 !text-[11.5px]" @click="reloadDetail">
              <RefreshCw :size="12" class="mr-1" />重试
            </Button>
          </div>

          <div v-else-if="!detail" class="rounded-[12px] border border-dashed border-[#DDE0EC] bg-white px-4 py-8 text-center text-[12px] text-[#7A7F96]">
            请选择一条投递记录。
          </div>

          <template v-else>
            <div v-if="detail.warnings.length" class="mb-3 rounded-[10px] border border-[#F3D9B1] bg-[#FFF9EE] px-3 py-2.5 text-[11.5px] leading-relaxed text-[#8A5A12]" role="status">
              <p class="font-medium">部分只读数据源不可用，以下结果可能不完整：</p>
              <ul class="mt-1 list-disc space-y-0.5 pl-4">
                <li v-for="(warning, index) in detail.warnings" :key="index" class="break-words">{{ warning }}</li>
              </ul>
            </div>

            <div
              v-if="detail.trusted_job && detail.trusted_job.matches_application_snapshot === false"
              class="snapshot-alert"
              role="status"
            >
              <div class="snapshot-alert__title">
                <AlertTriangle :size="14" aria-hidden="true" />历史投递快照与当前岗位快照不同
              </div>
              <p>
                投递记录保存的是创建或收藏时的岗位历史快照；当前可信岗位信息已有变化。系统不会静默替换历史快照，也已停用本投递的 AI 上下文交接，避免 Agent 分析到错误版本。请到岗位探索复核当前岗位后重新交接。
              </p>
              <div class="snapshot-alert__grid">
                <div>
                  <span>历史投递快照</span>
                  <strong>{{ application?.job.title }}</strong>
                  <small>{{ application?.job.company }} · {{ application?.job.cities.join('、') || '城市未提供' }}</small>
                </div>
                <div>
                  <span>当前可信岗位快照</span>
                  <strong>{{ detail.trusted_job.current_snapshot?.title || '未提供' }}</strong>
                  <small>{{ detail.trusted_job.current_snapshot?.company || '未提供' }} · {{ detail.trusted_job.current_snapshot?.cities.join('、') || '城市未提供' }}</small>
                </div>
              </div>
            </div>
            <div
              v-else-if="!detail.assistant_handoff_available && detail.assistant_handoff_reason"
              class="snapshot-alert"
              role="status"
            >
              <div class="snapshot-alert__title">
                <AlertTriangle :size="14" aria-hidden="true" />无法建立精确可信的岗位目标
              </div>
              <p>{{ detail.assistant_handoff_reason }}</p>
            </div>

            <!-- 下一步行动 -->
            <section class="detail-card" aria-labelledby="detail-next-actions-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--brand"><Clock3 :size="15" /></span>
                  <h3 id="detail-next-actions-title" class="detail-card__title">下一步行动</h3>
                </div>
                <span class="detail-card__hint">仅来自已有关联记录</span>
              </div>
              <div v-if="!detail.next_actions.length" class="detail-empty">
                <template v-if="detail.warnings.length">
                  暂无可读取的下一步安排；部分只读数据源不可用（见上方提示），不能据此判断“没有安排”。
                </template>
                <template v-else>
                  暂无已关联的下一步安排。当前没有可读取的已关联日程或待处理审批；不会把未经确认的招聘事件当作行动，也不会猜测面试时间或招聘方回复。
                </template>
              </div>
              <div v-else class="space-y-2">
                <article v-for="action in detail.next_actions" :key="`${action.kind}-${action.reference_id}`" class="next-action">
                  <span class="next-action__icon" aria-hidden="true">
                    <ShieldCheck v-if="action.kind === 'approval'" :size="15" />
                    <CalendarDays v-else-if="action.kind === 'schedule'" :size="15" />
                    <Mail v-else :size="15" />
                  </span>
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="next-action__kind">{{ actionKindLabel(action.kind) }}</span>
                      <span v-if="action.due_at" class="text-[10.5px] text-[#8589A0]">{{ formatActionDate(action.due_at) }}</span>
                    </div>
                    <p class="mt-1 break-words text-[12.5px] font-medium text-[#30324C]">{{ action.title }}</p>
                    <p v-if="action.detail" class="mt-1 break-words text-[11px] leading-relaxed text-[#7A7F96]">{{ action.detail }}</p>
                    <p class="mt-1 text-[10px] text-[#989CB0]">来源：{{ action.source }}</p>
                  </div>
                </article>
              </div>
              <div v-if="detail.recruitment_candidates.length" class="candidate-box">
                <p class="candidate-box__title">待核对招聘候选 · {{ detail.recruitment_candidates.length }} 条</p>
                <p class="mt-1 text-[10.5px] leading-relaxed text-[#8A5A12]">
                  仅按公司与岗位名称精确匹配，未经人工确认；以下内容不计入“下一步行动”，请先核对招聘邮件原文。
                </p>
                <ul class="mt-2 space-y-1.5">
                  <li v-for="candidate in detail.recruitment_candidates" :key="`candidate-${candidate.reference_id}`" class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[11px] leading-relaxed text-[#7A5A1C]">
                    <span class="font-medium">{{ candidate.title }}</span>
                    <span v-if="candidate.due_at">{{ formatActionDate(candidate.due_at) }}</span>
                  </li>
                </ul>
              </div>
            </section>

            <!-- 状态推进 -->
            <section class="detail-card" aria-labelledby="detail-transitions-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--amber"><ShieldCheck :size="15" /></span>
                  <h3 id="detail-transitions-title" class="detail-card__title">状态推进</h3>
                </div>
                <span class="detail-card__hint">由后端状态机校验</span>
              </div>
              <p class="detail-copy">
                只显示当前记录被允许的推进；不会按五个视觉阶段自动递增。待投递 → 已投递必须经人工审批并取得有效模拟回执，不能直接修改。
              </p>

              <div v-if="detail.direct_transitions.length" class="mt-2.5 flex flex-wrap gap-2">
                <Button
                  v-for="status in detail.direct_transitions"
                  :key="status"
                  variant="outline"
                  size="sm"
                  class="!h-8 !text-[11.5px]"
                  :class="status === 'rejected' || status === 'cancelled' ? '!border-[#F0D3D8] !text-[#A14351] hover:!bg-[#FFF7F8]' : ''"
                  :disabled="props.controller.mutating"
                  @click="askTransition(status)"
                >
                  {{ transitionLabel(status) }}
                </Button>
              </div>
              <p v-else class="mt-2 text-[11.5px] text-[#8A8EA4]">当前状态已是终态，没有可用的直接状态推进。</p>

              <div v-if="detail.requires_approval_to_submit" class="approval-launcher">
                <div class="flex items-start gap-2.5">
                  <span class="detail-icon detail-icon--brand shrink-0"><ShieldCheck :size="15" /></span>
                  <div class="min-w-0 flex-1">
                    <p class="text-[12.5px] font-semibold text-[#30324C]">模拟投递人工审批</p>
                    <p class="mt-1 text-[11px] leading-relaxed text-[#7A7F96]">
                      只有你在此明确发起并批准/拒绝后，审批才会运行。批准通过不等于执行成功，只有后端验证有效的本地模拟投递回执，才表示本地模拟投递已执行。
                    </p>
                  </div>
                </div>

                <template v-if="confirmedMaterials.length">
                  <div class="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
                    <label class="min-w-0 flex-1">
                      <span class="mb-1 block text-[10.5px] font-medium text-[#7B8097]">选择已确认材料快照</span>
                      <SelectControl
                        v-model="selectedMaterialId"
                        :options="confirmedMaterialOptions"
                        aria-label="选择用于模拟投递审批的已确认材料"
                        class="!w-full"
                        :disabled="props.controller.mutating"
                      />
                    </label>
                    <Button
                      size="sm"
                      class="!h-9 !shrink-0 !bg-[#6366F1] !px-3.5 !text-[11.5px] hover:!bg-[#5558E3]"
                      :disabled="!selectedMaterialId || props.controller.mutating"
                      @click="createApproval"
                    >
                      <LoaderCircle v-if="approvalBusy || props.controller.mutating" :size="13" class="mr-1 animate-spin" />
                      发起模拟投递审批
                    </Button>
                  </div>
                  <p class="mt-2 text-[10.5px] leading-relaxed text-[#8A8EA4]">
                    审批任务会绑定当前选择的材料版本与确认快照；重复点击会复用同一有效任务。
                  </p>
                </template>
                <div v-else class="mt-3 rounded-[9px] border border-[#F3D9B1] bg-[#FFF9EE] px-3 py-2.5">
                  <p class="text-[11.5px] leading-relaxed text-[#8A5A12]">
                    尚无该投递下已确认的材料快照，不能发起模拟投递审批。请先在 AI 助手生成草稿并人工确认；本页不会自动生成或确认材料。
                  </p>
                  <Button
                    variant="outline"
                    size="sm"
                    class="mt-2 !h-8 !text-[11.5px]"
                    :disabled="Boolean(handoffBusy) || props.controller.mutating || !detail.assistant_handoff_available"
                    @click="handoff('materials')"
                  >
                    <Sparkles :size="13" class="mr-1" />去 AI 助手准备材料
                  </Button>
                </div>
              </div>

              <div v-if="approvalBlocks.length" class="mt-3 space-y-3" :class="{ 'pointer-events-none opacity-70': approvalBusy || props.controller.mutating }">
                <HumanApprovalCard
                  v-for="block in approvalBlocks"
                  :key="block.approvalKey"
                  :block="block"
                  :collapse-technical="true"
                  @decide="(decision) => handleApprovalDecision(block.approvalKey, decision)"
                  @resume="() => handleApprovalResume(block.approvalKey)"
                />
              </div>
            </section>

            <!-- 投递备注 -->
            <section class="detail-card" aria-labelledby="detail-note-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--gray"><MessageSquareText :size="15" /></span>
                  <h3 id="detail-note-title" class="detail-card__title">投递备注</h3>
                </div>
              </div>
              <p v-if="application?.note" class="mt-2 whitespace-pre-wrap break-words text-[12px] leading-relaxed text-[#4F546B]">{{ application.note }}</p>
              <p v-else class="detail-empty mt-2">未填写备注。</p>
            </section>

            <!-- 材料 -->
            <section class="detail-card" aria-labelledby="detail-materials-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--teal"><FileText :size="15" /></span>
                  <h3 id="detail-materials-title" class="detail-card__title">已关联材料与版本快照</h3>
                </div>
                <span class="detail-card__hint">{{ detail.materials.length }} 个材料工作区</span>
              </div>
              <p class="detail-copy">版本快照与生成/确认时的简历确认时间保持绑定；新简历版本不会覆盖历史快照。</p>
              <div v-if="!detail.materials.length" class="detail-empty mt-2">
                尚未关联材料。可前往 AI 助手生成草稿，并在材料工作区人工核验、确认后回到这里查看。
              </div>
              <div v-else class="mt-2.5 space-y-2.5">
                <article v-for="material in detail.materials" :key="material.material_id" class="material-card">
                  <div class="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p class="text-[12.5px] font-semibold text-[#30324C]">{{ materialTypeLabel(material.material_type) }} <span class="font-normal text-[#8A8EA4]">v{{ material.revision }}</span></p>
                      <p class="mt-1 text-[10.5px] text-[#8A8EA4]">更新于 {{ formatDateTimeCn(material.updated_at) }}</p>
                    </div>
                    <div class="flex flex-wrap gap-1.5">
                      <span v-if="material.confirmed" class="rounded-full border border-[#BFE8D9] bg-[#EDFBF4] px-2 py-0.5 text-[10px] font-medium text-[#0A765C]">已确认快照</span>
                      <span v-if="material.draft" class="rounded-full border border-[#E3E5F0] bg-[#F6F7FA] px-2 py-0.5 text-[10px] font-medium text-[#72778F]">草稿</span>
                      <span v-if="!material.confirmed && !material.draft" class="rounded-full border border-[#E3E5F0] bg-[#F6F7FA] px-2 py-0.5 text-[10px] text-[#72778F]">空记录</span>
                    </div>
                  </div>

                  <div v-if="material.confirmed" class="material-snapshot">
                    <p class="text-[10.5px] font-medium text-[#5E6380]">确认快照</p>
                    <p class="mt-1 text-[10.5px] leading-relaxed text-[#7A7F96]">
                      确认于 {{ formatDateTimeCn(material.confirmed.confirmed_at) }}<br />
                      简历快照确认于 {{ formatDateTimeCn(material.confirmed.resume_confirmed_at) }}
                    </p>
                    <p class="mt-2 whitespace-pre-wrap break-words text-[11.5px] leading-relaxed text-[#4F546B]">{{ materialExcerpt(material.confirmed.content, 360) }}</p>
                    <details class="mt-2 text-[11px] text-[#666B82]">
                      <summary class="cursor-pointer text-[#6366F1]">查看完整确认正文与事实依据</summary>
                      <pre class="mt-2 whitespace-pre-wrap break-words font-sans text-[11px] leading-relaxed text-[#4F546B]">{{ material.confirmed.content }}</pre>
                      <p class="mt-2 text-[10.5px] text-[#8A8EA4]">事实依据 {{ material.confirmed.facts.length }} 条</p>
                      <p class="mt-1 break-all text-[10.5px] leading-relaxed text-[#8A8EA4]">岗位身份：{{ material.confirmed.job_identity }}</p>
                    </details>
                  </div>

                  <div v-if="material.draft" class="mt-2 rounded-[8px] border border-[#ECEEF6] bg-[#FAFAFD] px-3 py-2.5">
                    <p class="text-[10.5px] font-medium text-[#666B82]">草稿 v{{ material.draft.revision }}</p>
                    <p class="mt-1 text-[10.5px] leading-relaxed text-[#8A8EA4]">
                      草稿简历确认时间 {{ formatDateTimeCn(material.draft.resume_confirmed_at) }} · 无依据断言 {{ material.draft.unsupported_claims.length }} 条
                    </p>
                    <p v-if="!material.confirmed || material.confirmed.content !== material.draft.content" class="mt-1.5 whitespace-pre-wrap break-words text-[11px] leading-relaxed text-[#666B82]">
                      {{ materialExcerpt(material.draft.content, 240) }}
                    </p>
                    <details class="mt-1.5 text-[11px] text-[#666B82]">
                      <summary class="cursor-pointer text-[#6366F1]">查看完整草稿正文</summary>
                      <pre class="mt-2 whitespace-pre-wrap break-words font-sans text-[11px] leading-relaxed text-[#666B82]">{{ material.draft.content }}</pre>
                    </details>
                  </div>
                </article>
              </div>
            </section>

            <!-- 状态时间线 -->
            <section class="detail-card" aria-labelledby="detail-timeline-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--brand"><History :size="15" /></span>
                  <h3 id="detail-timeline-title" class="detail-card__title">状态变更时间线</h3>
                </div>
                <span class="detail-card__hint">仅真实状态历史</span>
              </div>
              <p class="detail-copy">事件来自后端状态历史；没有发生过的推进不会出现在这里。</p>
              <ol class="timeline mt-3">
                <li v-for="(item, index) in timeline" :key="`${item.kind}-${index}-${item.occurred_at}`" class="timeline__item">
                  <span class="timeline__dot" :class="item.kind === 'status' ? 'is-status' : ''" aria-hidden="true" />
                  <div class="min-w-0 flex-1 pb-3">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="rounded-full border px-1.5 py-0.5 text-[9.5px] font-medium" :class="item.kind === 'status' ? 'border-[#CFD3F6] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E3E5F0] bg-[#F7F8FB] text-[#777C93]'">
                        {{ item.kind === 'status' ? '状态变更' : '记录创建' }}
                      </span>
                      <span class="text-[10.5px] text-[#8A8EA4]">{{ formatDateTimeCn(item.occurred_at) }}</span>
                    </div>
                    <p class="mt-1 break-words text-[12px] font-medium text-[#3F4462]">{{ item.title }}</p>
                    <p class="mt-0.5 break-words text-[11px] leading-relaxed text-[#7A7F96]">{{ item.detail }}</p>
                    <details v-if="item.technical" class="mt-1 text-[10.5px] text-[#7A7F96]">
                      <summary class="cursor-pointer text-[#6366F1]">查看技术记录</summary>
                      <p class="mt-1 break-all leading-relaxed">{{ item.technical }}</p>
                    </details>
                  </div>
                </li>
              </ol>
              <p v-if="!detail.status_events.length" class="mt-1 text-[11px] text-[#8A8EA4]">尚无真实状态变更事件。</p>
            </section>

            <!-- 招聘反馈 -->
            <section class="detail-card" aria-labelledby="detail-feedback-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--amber"><MessageSquareText :size="15" /></span>
                  <h3 id="detail-feedback-title" class="detail-card__title">招聘反馈记录</h3>
                </div>
                <span class="detail-card__hint">{{ detail.feedbacks.length }} 条</span>
              </div>
              <div v-if="!detail.feedbacks.length" class="detail-empty mt-2">
                暂无已记录的招聘反馈。没有依据时不会编造招聘方回复。
              </div>
              <div v-else class="mt-2.5 space-y-2">
                <article v-for="feedback in detail.feedbacks" :key="feedback.feedback_id" class="rounded-[10px] border border-[#E8EAF3] bg-[#FCFCFE] px-3 py-2.5">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="rounded-full border border-[#E3E5F0] bg-white px-2 py-0.5 text-[10px] font-medium text-[#5B6280]">{{ FEEDBACK_SOURCE_LABELS[feedback.source] }}</span>
                    <span v-if="feedback.related_status" class="rounded-full border px-2 py-0.5 text-[10px]" :class="APPLICATION_STATUS_META[feedback.related_status].badgeClass">
                      关联状态：{{ APPLICATION_STATUS_META[feedback.related_status].label }}
                    </span>
                    <span class="text-[10.5px] text-[#8A8EA4]">{{ formatDateTimeCn(feedback.occurred_at) }}</span>
                  </div>
                  <p class="mt-1.5 whitespace-pre-wrap break-words text-[11.5px] leading-relaxed text-[#4F546B]">{{ feedback.content }}</p>
                </article>
              </div>
            </section>

            <!-- 招聘事件 -->
            <section class="detail-card" aria-labelledby="detail-events-title">
              <div class="detail-card__head">
                <div class="flex items-center gap-2">
                  <span class="detail-icon detail-icon--gray"><Mail :size="15" /></span>
                  <h3 id="detail-events-title" class="detail-card__title">招聘事件（只读）</h3>
                </div>
                <span class="detail-card__hint">名称匹配候选 · 未人工确认</span>
              </div>
              <p class="detail-copy">以下事件仅按公司与岗位原文精确匹配，未经人工确认的只作为待核对候选，不会计入下一步行动，也不会自动修改投递状态。</p>
              <div v-if="!detail.recruitment_events.length" class="detail-empty mt-2">
                暂无匹配的招聘事件。
              </div>
              <div v-else class="mt-2.5 space-y-2">
                <article v-for="event in detail.recruitment_events" :key="event.event_id" class="rounded-[10px] border border-[#E8EAF3] bg-[#FCFCFE] px-3 py-2.5">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="rounded-full border border-[#E3E5F0] bg-white px-2 py-0.5 text-[10px] font-medium text-[#5B6280]">{{ MAIL_EVENT_TYPE_LABELS[event.event_type] }}</span>
                    <span class="rounded-full border border-[#F3D9B1] bg-[#FFF8EC] px-2 py-0.5 text-[10px] text-[#9A5B0B]">{{ MAIL_EVENT_STATUS_LABELS[event.status] || event.status }}</span>
                    <span v-if="event.event_time" class="text-[10.5px] text-[#8A8EA4]">活动时间 {{ formatDateTimeCn(event.event_time) }}</span>
                    <span v-if="event.deadline" class="text-[10.5px] text-[#8A8EA4]">截止 {{ formatDateTimeCn(event.deadline) }}</span>
                  </div>
                  <p class="mt-1.5 break-words text-[11.5px] text-[#4F546B]">{{ event.company }} · {{ event.position }}</p>
                  <p v-if="event.location" class="mt-0.5 text-[10.5px] text-[#7A7F96]">地点：{{ event.location }}</p>
                  <p v-if="event.warnings.length" class="mt-0.5 break-words text-[10.5px] leading-relaxed text-[#9A5B0B]">{{ event.warnings.join('；') }}</p>
                </article>
              </div>
            </section>

            <!-- AI 助手入口 -->
            <section class="detail-card detail-card--ai" aria-labelledby="detail-ai-title">
              <div class="flex items-start gap-2.5">
                <span class="detail-icon detail-icon--brand shrink-0"><Sparkles :size="15" /></span>
                <div class="min-w-0">
                  <h3 id="detail-ai-title" class="detail-card__title">带着这条投递去问 AI 助手</h3>
                  <p v-if="detail.assistant_handoff_available" class="mt-1 text-[11px] leading-relaxed text-[#7A7F96]">
                    将以与投递快照字段一致的服务端当前可信岗位建立精确目标，不改写投递记录中的历史快照；只预填用户意图，不会自动发送消息、自动调用模型、自动创建或批准审批。投递记录读取授权、数据授权与发送仍由你在 AI 助手独立确认。
                  </p>
                  <p v-else class="mt-1 text-[11px] leading-relaxed text-[#8A5A12]">
                    AI 交接已停用：{{ detail.assistant_handoff_reason }}
                  </p>
                  <div class="mt-2.5 flex flex-wrap gap-2">
                    <Button size="sm" class="!h-8 !text-[11.5px]" :disabled="Boolean(handoffBusy) || props.controller.mutating || !detail.assistant_handoff_available" @click="handoff('analysis')">
                      <LoaderCircle v-if="handoffBusy === 'analysis'" :size="13" class="mr-1 animate-spin" /><Sparkles v-else :size="13" class="mr-1" />
                      分析投递进展
                    </Button>
                    <Button variant="outline" size="sm" class="!h-8 !text-[11.5px]" :disabled="Boolean(handoffBusy) || props.controller.mutating || !detail.assistant_handoff_available" @click="handoff('materials')">
                      <LoaderCircle v-if="handoffBusy === 'materials'" :size="13" class="mr-1 animate-spin" />
                      准备材料草稿
                    </Button>
                  </div>
                </div>
              </div>
            </section>
          </template>
        </div>
      </div>
    </SheetContent>
  </Sheet>

  <Dialog :open="Boolean(transitionTarget)" @update:open="(value: boolean) => { if (!value) closeTransitionDialog(); }">
    <DialogContent class="!max-w-[440px]">
      <div class="border-b border-[#ECEEF6] px-5 py-4">
        <div class="flex items-center gap-2">
          <span class="detail-icon" :class="transitionTarget === 'rejected' || transitionTarget === 'cancelled' ? 'detail-icon--rose' : 'detail-icon--brand'"><AlertTriangle :size="15" /></span>
          <DialogTitle class="text-[15px] font-semibold text-[#242438]">确认状态变更</DialogTitle>
        </div>
        <DialogDescription class="mt-1.5 text-[12px] leading-relaxed text-[#7A7F96]">
          将把当前投递状态从「{{ application ? APPLICATION_STATUS_META[application.status].label : '' }}」更新为「{{ transitionTarget ? APPLICATION_STATUS_META[transitionTarget].label : '' }}」。请确认这是你已发生的事实。
        </DialogDescription>
      </div>
      <div class="px-5 py-4">
        <label class="block">
          <span class="flex items-center justify-between text-[12px] font-medium text-[#4F546B]">
            变更原因 <span class="text-[10.5px] font-normal text-[#8A8EA4]">选填，最多 500 字</span>
          </span>
          <textarea
            v-model="transitionReason"
            rows="3"
            maxlength="500"
            placeholder="例如：已收到面试邀请、已主动撤回等；没有真实依据也可以留空。"
            class="mt-1.5 w-full resize-y rounded-[10px] border border-[#DFE2EE] bg-white px-3 py-2.5 text-[12.5px] leading-relaxed text-[#30324C] outline-none focus:border-[#AEB3F7] focus:ring-4 focus:ring-[#6366F1]/10 placeholder:text-[#9DA1B3]"
          />
        </label>
        <div v-if="transitionTarget === 'rejected' || transitionTarget === 'cancelled'" class="mt-2 rounded-[8px] border border-[#F0D8DC] bg-[#FFF7F8] px-3 py-2 text-[11px] leading-relaxed text-[#8B444D]">
          该状态是终态，变更后不能再次推进。请确认这是真实发生的投递结果。
        </div>
        <div class="mt-4 flex justify-end gap-2">
          <Button variant="outline" size="sm" :disabled="transitionBusy" @click="closeTransitionDialog">取消</Button>
          <Button size="sm" :disabled="transitionBusy || props.controller.mutating" @click="confirmTransition">
            <LoaderCircle v-if="transitionBusy" :size="13" class="mr-1 animate-spin" />确认变更
          </Button>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.detail-card {
  margin-bottom: 12px;
  border: 1px solid #e7e9f2;
  border-radius: 12px;
  background: #ffffff;
  padding: 14px 14px 13px;
  box-shadow: 0 5px 16px rgba(49, 50, 88, 0.025);
}
.detail-card--ai { border-color: #dfe2fb; background: #fbfbff; }
.detail-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
}
.detail-card__title { margin: 0; color: #2f314e; font-size: 13px; font-weight: 600; line-height: 1.4; }
.detail-card__hint { color: #8a8ea4; font-size: 10.5px; }
.detail-icon {
  display: inline-flex;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: #f0f2fb;
  color: #6066bd;
}
.detail-icon--brand { background: #eef0ff; color: #565acc; }
.detail-icon--amber { background: #fff4e0; color: #9a5b0b; }
.detail-icon--gray { background: #f1f3f9; color: #6a718b; }
.detail-icon--teal { background: #eaf8f3; color: #0d7b64; }
.detail-icon--rose { background: #fff1f3; color: #a13d4d; }
.detail-copy { margin: 9px 0 0; color: #7a7f96; font-size: 11px; line-height: 1.65; }
.detail-empty {
  margin-top: 9px;
  border-radius: 9px;
  border: 1px dashed #dfe2ee;
  background: #fbfcff;
  padding: 10px 11px;
  color: #858aa1;
  font-size: 11.5px;
  line-height: 1.65;
}
.snapshot-alert {
  margin-bottom: 12px;
  border: 1px solid #ecd4ab;
  border-radius: 10px;
  background: #fffaf0;
  padding: 10px 11px;
  color: #80591c;
  font-size: 11.5px;
  line-height: 1.65;
}
.snapshot-alert__title {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #725017;
  font-size: 12px;
  font-weight: 600;
}
.snapshot-alert p { margin: 5px 0 0; }
.snapshot-alert__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
  margin-top: 8px;
}
.snapshot-alert__grid > div {
  min-width: 0;
  border: 1px solid #efe0c6;
  border-radius: 8px;
  background: #fffdf8;
  padding: 7px 8px;
}
.snapshot-alert__grid span,
.snapshot-alert__grid small { display: block; font-size: 10px; line-height: 1.5; }
.snapshot-alert__grid span { color: #947546; }
.snapshot-alert__grid strong { display: block; margin-top: 1px; overflow-wrap: anywhere; color: #5e451c; font-size: 11.5px; font-weight: 600; }
.snapshot-alert__grid small { color: #8a6b3d; }
.candidate-box {
  margin-top: 10px;
  border: 1px dashed #ecd4ab;
  border-radius: 9px;
  background: #fffbf4;
  padding: 9px 10px;
}
.candidate-box__title { margin: 0; color: #80591c; font-size: 11px; font-weight: 600; }
.next-action {
  display: flex;
  gap: 9px;
  border: 1px solid #eceef6;
  border-radius: 10px;
  background: #fbfcfe;
  padding: 10px 10px;
}
.next-action__icon {
  display: inline-flex;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: #eef0ff;
  color: #5a60c7;
}
.next-action__kind {
  border: 1px solid #dfe2f5;
  border-radius: 999px;
  padding: 1px 6px;
  background: #ffffff;
  color: #5d62a9;
  font-size: 9.5px;
  font-weight: 500;
}
.approval-launcher {
  margin-top: 13px;
  border: 1px solid #e0e3f9;
  border-radius: 11px;
  background: #fafbff;
  padding: 11px 11px 10px;
}
.material-card {
  border: 1px solid #e9ebf4;
  border-radius: 10px;
  background: #ffffff;
  padding: 11px 11px;
}
.material-snapshot {
  margin-top: 9px;
  border: 1px solid #d7efe6;
  border-radius: 8px;
  background: #f5fcfa;
  padding: 9px 10px;
}
.timeline {
  margin: 0;
  padding: 0;
  list-style: none;
}
.timeline__item {
  position: relative;
  display: flex;
  gap: 10px;
  padding-left: 1px;
}
.timeline__item::before {
  content: "";
  position: absolute;
  left: 4px;
  top: 10px;
  bottom: 0;
  width: 1px;
  background: #e1e4f0;
}
.timeline__item:last-child::before { display: none; }
.timeline__dot {
  position: relative;
  z-index: 1;
  display: block;
  width: 9px;
  height: 9px;
  flex-shrink: 0;
  margin-top: 4px;
  border: 2px solid #c9cde8;
  border-radius: 999px;
  background: #ffffff;
}
.timeline__dot.is-status { border-color: #6366f1; background: #eef0ff; }
@media (max-width: 420px) {
  .detail-card { padding: 12px 11px; }
  .snapshot-alert__grid { grid-template-columns: 1fr; }
}
</style>

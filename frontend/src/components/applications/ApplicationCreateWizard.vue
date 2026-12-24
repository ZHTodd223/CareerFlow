<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  Check,
  FileCheck2,
  Layers3,
  LoaderCircle,
  Plus,
  Search,
  ShieldCheck,
  Upload,
  X,
} from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import ManualImportDialog from "@/components/jobs/ManualImportDialog.vue";
import { IS_MOCK_APPLICATIONS } from "@/config/applicationsMode";
import { useMockJobExploration } from "@/composables/useMockJobExploration";
import { useRealJobExploration } from "@/composables/useRealJobExploration";
import {
  formatDateTimeCn,
  jobSourceLabel,
} from "@/lib/applications";
import type { JobExplorationController, JobItem } from "@/types/jobs";
import type { ApplicationRecord, ApplicationsController } from "@/types/applications";

const props = defineProps<{
  open: boolean;
  controller: ApplicationsController;
}>();
const emit = defineEmits<{
  close: [];
  created: [record: ApplicationRecord];
}>();

type WizardStep = 1 | 2 | 3;
type JobTab = "favorites" | "trusted";

const jobController: JobExplorationController = IS_MOCK_APPLICATIONS
  ? useMockJobExploration()
  : useRealJobExploration();

const step = ref<WizardStep>(1);
const jobTab = ref<JobTab>("trusted");
const jobKeyword = ref("");
const trustedJobs = ref<JobItem[]>([]);
const favoriteJobs = ref<JobItem[]>([]);
const jobsLoading = ref(false);
const jobsLoaded = ref(false);
const selectedJob = ref<JobItem | null>(null);
const note = ref("");
const submitting = ref(false);
const showImportDialog = ref(false);
const localError = ref("");
const localNotice = ref("");

function identityOf(item: JobItem): string {
  return `${item.job.source}:${item.job.source_job_id}`;
}

const existingIdentities = computed<Set<string>>(
  () => new Set(props.controller.workspace?.existing_job_identities ?? []),
);

const resume = computed(() => props.controller.activeResume);
const wordCount = computed(() => note.value.length);
const stepLabels = ["选择岗位", "准备信息", "确认创建"] as const;

const currentList = computed<JobItem[]>(() => jobTab.value === "favorites" ? favoriteJobs.value : trustedJobs.value);
const filteredJobs = computed<JobItem[]>(() => {
  const needle = jobKeyword.value.trim().toLowerCase();
  if (!needle) return currentList.value;
  return currentList.value.filter((item) =>
    `${item.job.title} ${item.job.company} ${item.job.cities.join(" ")} ${item.source_label} ${jobSourceLabel(item.job.source)}`
      .toLowerCase()
      .includes(needle),
  );
});

function isExisting(item: JobItem): boolean {
  return existingIdentities.value.has(identityOf(item));
}

function isTrustedCandidate(item: JobItem): boolean {
  return item.trusted === true && Boolean(item.snapshot_hash);
}

function resetWizard(): void {
  step.value = 1;
  jobTab.value = "trusted";
  jobKeyword.value = "";
  selectedJob.value = null;
  note.value = "";
  localError.value = "";
  localNotice.value = "";
  showImportDialog.value = false;
  submitting.value = false;
}

function mergeUnique(base: JobItem[], extra: JobItem[]): JobItem[] {
  const seen = new Set<string>();
  const result: JobItem[] = [];
  for (const item of [...extra, ...base]) {
    const identity = identityOf(item);
    if (seen.has(identity)) continue;
    seen.add(identity);
    result.push(item);
  }
  return result;
}

async function loadCandidates(): Promise<void> {
  jobsLoading.value = true;
  jobsLoaded.value = false;
  localError.value = "";
  localNotice.value = "";
  props.controller.clearFeedback();
  jobController.clearFeedback();
  try {
    const [trusted, favorites] = await Promise.all([
      props.controller.loadTrustedJobs(),
      jobController.loadFavorites(),
    ]);
    trustedJobs.value = mergeUnique(trusted, []);
    favoriteJobs.value = mergeUnique(favorites, []);
    if (!trustedJobs.value.length && favoriteJobs.value.length) jobTab.value = "favorites";
    if (!trustedJobs.value.length && !favoriteJobs.value.length) jobTab.value = "trusted";
    const errors = [props.controller.error, jobController.error].filter(Boolean);
    if (errors.length) localError.value = errors.join("；");
  } catch (err: unknown) {
    localError.value = err instanceof Error ? err.message : "读取可选岗位失败，请重试。";
  } finally {
    jobsLoading.value = false;
    jobsLoaded.value = true;
  }
}

function selectJob(item: JobItem): void {
  if (isExisting(item) || !isTrustedCandidate(item)) return;
  localError.value = "";
  selectedJob.value = item;
}

function goNext(): void {
  localError.value = "";
  if (step.value === 1) {
    if (!selectedJob.value) {
      localError.value = "请先选择一个尚未创建投递记录的岗位。";
      return;
    }
    step.value = 2;
    return;
  }
  if (step.value === 2) {
    step.value = 3;
  }
}

function goBack(): void {
  localError.value = "";
  if (step.value === 3) step.value = 2;
  else if (step.value === 2) step.value = 1;
}

function handleOpenChange(value: boolean): void {
  if (value) return;
  if (submitting.value) return;
  emit("close");
}

function handleImported(item: JobItem): void {
  showImportDialog.value = false;
  jobController.clearFeedback();
  props.controller.registerJobCandidate(item);
  trustedJobs.value = mergeUnique(trustedJobs.value, [item]);
  jobTab.value = "trusted";
  jobKeyword.value = "";
  if (isExisting(item)) {
    localNotice.value = `已确认导入「${item.job.title}」，但该岗位已有投递记录，不能重复创建。`;
    selectedJob.value = null;
  } else {
    selectedJob.value = item;
    localNotice.value = `已确认导入「${item.job.title} · ${item.job.company}」，已选中并登记为服务端可信岗位。`;
  }
}

async function submit(): Promise<void> {
  if (submitting.value) return;
  const job = selectedJob.value;
  if (!job) {
    localError.value = "还没有选定岗位，请返回第一步。";
    return;
  }
  submitting.value = true;
  localError.value = "";
  props.controller.clearFeedback();
  const created = await props.controller.createApplication({
    job_identity: identityOf(job),
    snapshot_hash: job.snapshot_hash,
    note: note.value.trim(),
  });
  submitting.value = false;
  if (!created) {
    localError.value = props.controller.error || "创建投递失败，请检查后重试。";
    return;
  }
  emit("created", created);
  emit("close");
}

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return;
    resetWizard();
    void loadCandidates();
  },
);
</script>

<template>
  <Dialog :open="props.open" @update:open="handleOpenChange">
    <DialogContent class="!max-h-[92vh] !w-[calc(100vw-1.5rem)] !max-w-[780px] overflow-hidden !rounded-[16px]">
      <div class="flex min-h-0 max-h-[92vh] flex-col">
        <header class="shrink-0 border-b border-[#ECEEF6] px-5 pb-4 pt-5 sm:px-6 sm:pt-5">
          <div class="flex items-start justify-between gap-4">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <DialogTitle class="text-[17px] font-semibold leading-tight text-[#242438]">新建投递</DialogTitle>
                <span class="rounded-full bg-[#EEF0FF] px-2 py-0.5 text-[10.5px] font-medium text-[#4F46E5]">三步向导</span>
              </div>
              <DialogDescription class="mt-1 text-[12px] leading-relaxed text-[#7A7F96]">
                只创建本地模拟投递记录，不会向招聘网站投递、发送邮件或调用外部模型。
              </DialogDescription>
            </div>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="关闭新建投递向导"
              :disabled="submitting"
              @click="emit('close')"
            >
              <X :size="16" />
            </Button>
          </div>

          <ol class="mt-4 flex items-center gap-1.5" aria-label="新建投递步骤">
            <li
              v-for="(label, index) in stepLabels"
              :key="label"
              class="flex min-w-0 flex-1 items-center gap-1.5"
            >
              <span
                class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold"
                :class="step > index + 1 ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : step === index + 1 ? 'border-[#6366F1] bg-[#6366F1] text-white' : 'border-[#DDE0EC] bg-white text-[#9397AC]'"
              >
                <Check v-if="step > index + 1" :size="12" :stroke-width="2.2" />
                <template v-else>{{ index + 1 }}</template>
              </span>
              <span
                class="truncate text-[11.5px] font-medium"
                :class="step >= index + 1 ? 'text-[#3D4161]' : 'text-[#969AAF]'"
              >{{ label }}</span>
              <span v-if="index < stepLabels.length - 1" class="h-px min-w-3 flex-1" :class="step > index + 1 ? 'bg-[#B8BDF7]' : 'bg-[#E7E9F2]'" aria-hidden="true" />
            </li>
          </ol>
        </header>

        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-6">
          <div v-if="localError || props.controller.error" class="mb-3 rounded-[9px] border border-[#F3C7C7] bg-[#FFF1F1] px-3 py-2 text-[12px] leading-relaxed text-[#B43B47]" role="alert">
            {{ localError || props.controller.error }}
          </div>
          <div v-if="localNotice" class="mb-3 rounded-[9px] border border-[#BDE8D4] bg-[#EDFBF4] px-3 py-2 text-[12px] leading-relaxed text-[#16855A]" role="status">
            {{ localNotice }}
          </div>

          <!-- 第一步：选择岗位 -->
          <section v-if="step === 1" aria-label="选择岗位">
            <div class="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
              <div class="inline-flex w-fit items-center gap-1 rounded-[9px] bg-[#F3F4FA] p-1">
                <button
                  type="button"
                  class="rounded-[7px] px-3 py-1.5 text-[12px] font-medium transition-colors"
                  :class="jobTab === 'favorites' ? 'bg-white text-[#4F46E5] shadow-sm' : 'text-[#767B93]'"
                  @click="jobTab = 'favorites'"
                >
                  <Bookmark :size="12" class="mr-1 inline" />我的收藏 {{ favoriteJobs.length }}
                </button>
                <button
                  type="button"
                  class="rounded-[7px] px-3 py-1.5 text-[12px] font-medium transition-colors"
                  :class="jobTab === 'trusted' ? 'bg-white text-[#4F46E5] shadow-sm' : 'text-[#767B93]'"
                  @click="jobTab = 'trusted'"
                >
                  <Layers3 :size="12" class="mr-1 inline" />可信岗位 {{ trustedJobs.length }}
                </button>
              </div>
              <Button variant="outline" size="sm" class="!h-8 !text-[12px]" :disabled="jobsLoading" @click="showImportDialog = true">
                <Upload :size="13" class="mr-1.5" />手动添加其他渠道岗位
              </Button>
            </div>

            <div class="relative mt-3">
              <Search :size="14" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#9498AE]" />
              <Input v-model="jobKeyword" placeholder="搜索岗位、公司或城市" class="!h-9 !pl-9 !text-[12.5px]" />
            </div>
            <p class="mt-2 text-[11px] leading-relaxed text-[#8A8EA4]">
              从已收藏或已有可信岗位记录中选择；手动添加会复用“本地草稿 → 人工核验/显式授权 → 确认导入”的现有机制。
              <span v-if="IS_MOCK_APPLICATIONS">Mock 模式全部为合成岗位，不请求真实接口或模型。</span>
            </p>

            <div v-if="jobsLoading" class="mt-4 flex items-center justify-center gap-2 rounded-[11px] border border-dashed border-[#DDE0EC] px-4 py-10 text-[12px] text-[#7A7F96]" role="status">
              <LoaderCircle :size="15" class="animate-spin" /> 正在读取可选岗位…
            </div>
            <div v-else-if="jobsLoaded && !filteredJobs.length" class="mt-4 flex flex-col items-center rounded-[11px] border border-dashed border-[#DDE0EC] px-4 py-9 text-center">
              <span class="flex h-9 w-9 items-center justify-center rounded-[10px] bg-[#F0F2FB] text-[#6E74B6]"><Bookmark :size="16" /></span>
              <p class="mt-2.5 text-[12.5px] font-medium text-[#4F546B]">
                {{ jobKeyword.trim() ? '当前搜索条件下没有可选岗位' : jobTab === 'favorites' ? '我的收藏中还没有岗位' : '暂时没有可信岗位记录' }}
              </p>
              <p class="mt-1 text-[11px] text-[#8A8EA4]">
                {{ jobTab === 'favorites' ? '可以切换到“可信岗位”，或使用下方按钮手动添加其他渠道岗位。' : '请到“岗位探索”搜索并登记可信岗位，或手动添加其他渠道岗位。' }}
              </p>
              <Button variant="outline" size="sm" class="mt-3 !h-8 !text-[11.5px]" @click="showImportDialog = true"><Plus :size="13" class="mr-1" />手动添加岗位</Button>
            </div>
            <div v-else class="mt-3 grid max-h-[300px] grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
              <button
                v-for="item in filteredJobs"
                :key="identityOf(item)"
                type="button"
                class="group flex w-full items-start gap-2.5 rounded-[11px] border px-3 py-3 text-left transition-[border-color,background-color,box-shadow]"
                :class="[
                  (isExisting(item) || !isTrustedCandidate(item)) ? 'cursor-not-allowed border-[#ECEEF6] bg-[#FAFAFD] opacity-70' : 'bg-white hover:border-[#C5C9F5] hover:bg-[#FCFCFF]',
                  selectedJob && identityOf(selectedJob) === identityOf(item) ? '!border-[#6366F1] !bg-[#F6F7FF] shadow-[0_0_0_3px_rgba(99,102,241,0.08)]' : '',
                ]"
                :disabled="isExisting(item) || !isTrustedCandidate(item)"
                :aria-pressed="Boolean(selectedJob && identityOf(selectedJob) === identityOf(item))"
                @click="selectJob(item)"
              >
                <span
                  class="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-[8px] text-[11px] font-semibold"
                  :class="selectedJob && identityOf(selectedJob) === identityOf(item) ? 'bg-[#6366F1] text-white' : 'bg-[#EEF0FF] text-[#575CCB]'"
                >
                  <Check v-if="selectedJob && identityOf(selectedJob) === identityOf(item)" :size="13" :stroke-width="2.4" />
                  <template v-else>{{ item.job.company.slice(0, 1) }}</template>
                </span>
                <span class="min-w-0 flex-1">
                  <span class="block truncate text-[12.5px] font-semibold text-[#30324C]">{{ item.job.title }}</span>
                  <span class="mt-1 block truncate text-[11.5px] text-[#666B82]">{{ item.job.company }}</span>
                  <span class="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-[#8A8EA4]">
                    <span>{{ item.job.cities.join('、') || '城市未提供' }}</span>
                    <span>·</span>
                    <span>{{ item.source_label || jobSourceLabel(item.job.source) }}</span>
                  </span>
                  <span v-if="isExisting(item)" class="mt-1.5 inline-flex rounded-full border border-[#F3D9B1] bg-[#FFF8EC] px-2 py-0.5 text-[10px] font-medium text-[#9A5B0B]">已有投递记录</span>
                  <span v-else-if="!isTrustedCandidate(item)" class="mt-1.5 inline-flex rounded-full border border-[#E3E5F0] bg-[#F5F6FA] px-2 py-0.5 text-[10px] font-medium text-[#6D728A]">缺少可信快照 · 请重新搜索或导入</span>
                </span>
              </button>
            </div>
            <p v-if="selectedJob" class="mt-2 text-[11px] text-[#5F6480]">
              已选择：<strong class="font-medium text-[#3F4463]">{{ selectedJob.job.title }} · {{ selectedJob.job.company }}</strong>
              <span v-if="selectedJob.origin === 'manual_import'">（手动导入并经人工确认）</span>
            </p>
          </section>

          <!-- 第二步：准备信息 -->
          <section v-else-if="step === 2" aria-label="准备信息" class="space-y-3.5">
            <div v-if="selectedJob" class="flex items-center justify-between gap-3 rounded-[11px] border border-[#E8EAF3] bg-[#FAFAFD] px-3.5 py-3">
              <div class="min-w-0">
                <p class="truncate text-[12.5px] font-semibold text-[#30324C]">{{ selectedJob.job.title }}</p>
                <p class="mt-1 truncate text-[11.5px] text-[#70758E]">{{ selectedJob.job.company }} · {{ selectedJob.job.cities.join('、') || '城市未提供' }} · {{ selectedJob.source_label }}</p>
              </div>
              <span class="shrink-0 rounded-full bg-[#EEF0FF] px-2 py-1 text-[10.5px] font-medium text-[#4F46E5]">已选岗位</span>
            </div>

            <div>
              <p class="text-[12px] font-semibold text-[#3E4262]">记录类型</p>
              <div class="mt-1.5 rounded-[11px] border border-[#D4D8F8] bg-[#F8F9FF] px-3.5 py-3" role="radiogroup" aria-label="记录类型">
                <div class="flex items-start gap-2.5" role="radio" aria-checked="true">
                  <span class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border border-[#6366F1] bg-white"><span class="h-2 w-2 rounded-full bg-[#6366F1]" /></span>
                  <div>
                    <p class="text-[12.5px] font-medium text-[#3F4463]">本地模拟投递草稿</p>
                    <p class="mt-0.5 text-[11px] leading-relaxed text-[#7A7F96]">后端当前唯一支持的创建类型：先创建“待投递”记录；不会将外部已投递记录直接写为“已投递”。</p>
                  </div>
                </div>
              </div>
            </div>

            <div>
              <div class="flex items-center justify-between gap-2">
                <p class="text-[12px] font-semibold text-[#3E4262]">当前已确认简历</p>
                <RouterLink to="/resume" class="text-[11px] font-medium text-[#6366F1] hover:underline">管理我的简历</RouterLink>
              </div>
              <div v-if="props.controller.activeResumeError" class="mt-1.5 rounded-[10px] border border-[#F3C7C7] bg-[#FFF1F1] px-3 py-2.5 text-[11.5px] text-[#B43B47]" role="alert">
                {{ props.controller.activeResumeError }}
              </div>
              <div v-else-if="resume" class="mt-1.5 rounded-[11px] border border-[#E8EAF3] bg-white px-3.5 py-3">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="rounded-full bg-[#EDFBF4] px-2 py-0.5 text-[10.5px] font-medium text-[#0A765C]">已确认生效</span>
                  <span class="text-[12px] font-medium text-[#3F4463]">v{{ resume.version_number }}</span>
                  <span class="text-[11px] text-[#8A8EA4]">确认于 {{ formatDateTimeCn(resume.confirmed_at) }}</span>
                </div>
                <p v-if="resume.target_roles.length" class="mt-1.5 text-[11.5px] text-[#666B82]">目标岗位：{{ resume.target_roles.join('、') }}</p>
                <p v-if="resume.target_cities.length" class="mt-1 text-[11.5px] text-[#666B82]">意向城市：{{ resume.target_cities.join('、') }}</p>
                <p class="mt-1.5 text-[10.5px] leading-relaxed text-[#8A8EA4]">服务端将使用此刻已生效的确认快照时间；草稿不会进入投递关联。</p>
              </div>
              <div v-else class="mt-1.5 rounded-[10px] border border-[#F3D9B1] bg-[#FFF9EE] px-3 py-2.5 text-[11.5px] leading-relaxed text-[#8A5A12]">
                尚未确认简历。本次创建的“已确认简历关联”将为空；不会使用未确认草稿冒充已确认简历。你仍可以创建记录，或先前往我的简历完成确认。
              </div>
            </div>

            <div class="rounded-[11px] border border-[#E8EAF3] bg-[#FAFAFD] px-3.5 py-3">
              <div class="flex items-start gap-2.5">
                <FileCheck2 :size="15" class="mt-0.5 shrink-0 text-[#666CC7]" />
                <div>
                  <p class="text-[12px] font-semibold text-[#3E4262]">材料草稿与确认快照</p>
                  <p class="mt-1 text-[11px] leading-relaxed text-[#7A7F96]">
                    现有材料必须绑定在已创建的投递记录下。创建成功后，可在详情「投递材料工作区」中由你明确授权生成草稿、编辑并重新核验，再由你人工确认保存版本快照；创建时不会预置或覆盖历史材料，也不会自动调用模型或创建审批。
                  </p>
                </div>
              </div>
            </div>

            <label class="block">
              <span class="flex items-center justify-between text-[12px] font-semibold text-[#3E4262]">
                备注 <span class="text-[10.5px] font-normal text-[#8A8EA4]">{{ wordCount }}/2000</span>
              </span>
              <textarea
                v-model="note"
                rows="4"
                maxlength="2000"
                placeholder="选填：记录当前进展、下一步想法等；不会作为模型输入自动发送。"
                class="mt-1.5 w-full resize-y rounded-[10px] border border-[#DFE2EE] bg-white px-3 py-2.5 text-[12.5px] leading-relaxed text-[#30324C] outline-none transition-[border-color,box-shadow] placeholder:text-[#9DA1B3] focus:border-[#AEB3F7] focus:ring-4 focus:ring-[#6366F1]/10"
              />
            </label>
          </section>

          <!-- 第三步：确认创建 -->
          <section v-else aria-label="确认创建" class="space-y-3.5">
            <div class="rounded-[12px] border border-[#E3E6F2] bg-white px-4 py-3.5">
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-[10px] font-semibold uppercase tracking-[0.1em] text-[#7076C7]">请最后核对</p>
                  <h3 class="mt-1 truncate text-[15px] font-semibold text-[#2F314E]">{{ selectedJob?.job.title }}</h3>
                  <p class="mt-1 truncate text-[12px] text-[#666B82]">{{ selectedJob?.job.company }} · {{ selectedJob?.job.cities.join('、') || '城市未提供' }}</p>
                </div>
                <span class="shrink-0 rounded-full border border-[#E3E5F0] bg-[#F6F7FB] px-2.5 py-1 text-[10.5px] font-medium text-[#666B82]">待投递 · 初始状态</span>
              </div>

              <dl class="mt-3.5 grid grid-cols-1 gap-x-5 gap-y-3 border-t border-[#F0F1F7] pt-3.5 text-[12px] sm:grid-cols-2">
                <div>
                  <dt class="text-[10.5px] font-medium text-[#8A8EA4]">岗位来源</dt>
                  <dd class="mt-0.5 font-medium text-[#3E4262]">{{ selectedJob?.source_label || jobSourceLabel(selectedJob?.job.source || '') }}</dd>
                </div>
                <div>
                  <dt class="text-[10.5px] font-medium text-[#8A8EA4]">记录类型</dt>
                  <dd class="mt-0.5 font-medium text-[#3E4262]">本地模拟投递草稿</dd>
                </div>
                <div>
                  <dt class="text-[10.5px] font-medium text-[#8A8EA4]">简历关联</dt>
                  <dd class="mt-0.5 font-medium text-[#3E4262]">
                    <template v-if="resume">已确认简历 v{{ resume.version_number }} · {{ formatDateTimeCn(resume.confirmed_at) }}</template>
                    <template v-else>未关联已确认简历（不会使用草稿）</template>
                  </dd>
                </div>
                <div>
                  <dt class="text-[10.5px] font-medium text-[#8A8EA4]">材料关联</dt>
                  <dd class="mt-0.5 font-medium text-[#3E4262]">暂未关联，创建后在详情中单独生成与确认</dd>
                </div>
                <div class="sm:col-span-2">
                  <dt class="text-[10.5px] font-medium text-[#8A8EA4]">备注</dt>
                  <dd class="mt-0.5 whitespace-pre-wrap break-words leading-relaxed text-[#4F546B]">{{ note.trim() || '未填写备注' }}</dd>
                </div>
              </dl>
            </div>

            <div class="rounded-[11px] border border-[#D9DDF8] bg-[#F8F9FF] px-3.5 py-3">
              <div class="flex items-start gap-2.5">
                <ShieldCheck :size="16" class="mt-0.5 shrink-0 text-[#5B61CB]" />
                <div>
                  <p class="text-[12px] font-semibold text-[#3E4262]">本次操作的实际影响</p>
                  <ul class="mt-1.5 list-disc space-y-1 pl-4 text-[11.5px] leading-relaxed text-[#666B82]">
                    <li>将创建一条本地模拟投递记录，初始状态固定为“待投递”。</li>
                    <li>不会向招聘网站投递、不发送真实邮件，也不调用招聘方接口。</li>
                    <li>不会自动创建或批准模拟投递审批；待投递 → 已投递必须由你在详情中选择已确认材料并发起人工审批。</li>
                    <li>服务端会再次校验可信岗位引用、快照摘要和是否重复投递；失败时不创建任何记录。</li>
                  </ul>
                </div>
              </div>
            </div>
            <p class="text-[11px] leading-relaxed text-[#8A8EA4]">
              点击“确认创建投递”即表示你已核对以上信息，并主动提交创建请求。
            </p>
          </section>
        </div>

        <footer class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-[#ECEEF6] bg-[#FCFCFE] px-5 py-3.5 sm:px-6">
          <span class="text-[10.5px] text-[#8A8EA4]">第 {{ step }} / 3 步</span>
          <div class="flex flex-wrap items-center justify-end gap-2">
            <Button v-if="step > 1" variant="outline" size="sm" class="!h-8 !text-[12px]" :disabled="submitting" @click="goBack">
              <ArrowLeft :size="13" class="mr-1" />上一步
            </Button>
            <Button v-if="step < 3" variant="outline" size="sm" class="!h-8 !text-[12px]" :disabled="submitting" @click="emit('close')">取消</Button>
            <Button
              v-if="step < 3"
              size="sm"
              class="!h-8 !bg-[#6366F1] !px-4 !text-[12px] hover:!bg-[#5558E3]"
              :disabled="step === 1 && !selectedJob"
              @click="goNext"
            >
              {{ step === 1 ? '下一步 · 准备信息' : '下一步 · 确认创建' }}<ArrowRight :size="13" class="ml-1" />
            </Button>
            <template v-else>
              <Button variant="outline" size="sm" class="!h-8 !text-[12px]" :disabled="submitting" @click="emit('close')">取消</Button>
              <Button size="sm" class="!h-8 !bg-[#6366F1] !px-4 !text-[12px] hover:!bg-[#5558E3]" :disabled="submitting || !selectedJob" @click="submit">
                <LoaderCircle v-if="submitting" :size="13" class="mr-1 animate-spin" />
                <ShieldCheck v-else :size="13" class="mr-1" />
                {{ submitting ? '创建中…' : '确认创建投递' }}
              </Button>
            </template>
          </div>
        </footer>
      </div>
    </DialogContent>
  </Dialog>

  <ManualImportDialog
    :open="showImportDialog"
    :controller="jobController"
    @close="showImportDialog = false"
    @imported="handleImported"
  />
</template>

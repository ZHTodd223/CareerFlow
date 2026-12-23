<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  ArrowRight,
  BriefcaseBusiness,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Clock3,
  FileText,
  Layers3,
  LoaderCircle,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trophy,
} from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectControl, type SelectOption } from "@/components/ui/select";
import ApplicationCreateWizard from "@/components/applications/ApplicationCreateWizard.vue";
import ApplicationDetailDrawer from "@/components/applications/ApplicationDetailDrawer.vue";
import ApplicationProcessCurve from "@/components/applications/ApplicationProcessCurve.vue";
import { APPLICATIONS_MODE_LABEL, IS_MOCK_APPLICATIONS } from "@/config/applicationsMode";
import { useApplications } from "@/composables/useApplications";
import {
  APPLICATION_STATUS_META,
  APPLICATION_STATUS_ORDER,
  JOURNEY_STAGE_DEFINITIONS,
  companyInitial,
  companyTone,
  formatActionDate,
  formatRecordDate,
  summaryStageCount,
  type JourneyStageKey,
} from "@/lib/applications";
import type {
  ApplicationListItem,
  ApplicationRecord,
  ApplicationResolution,
  ApplicationSort,
  ApplicationStatus,
  ApplicationSummary,
  ApplicationWorkspaceQuery,
} from "@/types/applications";

const controller = useApplications();
const route = useRoute();
const view = ref<"list" | "journey">("list");
const filters = reactive<ApplicationWorkspaceQuery>({
  keyword: "",
  status: "all",
  sort: "updated_desc",
});
const detailOpen = ref(false);
const selectedApplicationId = ref<string | null>(null);
const wizardOpen = ref(false);
const journeyStage = ref<JourneyStageKey>("draft");
let journeyChosen = false;
let searchTimer: ReturnType<typeof setTimeout> | null = null;

const EMPTY_COUNTS: Record<ApplicationStatus, number> = {
  draft: 0, submitted: 0, interviewing: 0, offered: 0, rejected: 0, cancelled: 0,
};
const EMPTY_SUMMARY: ApplicationSummary = { total: 0, counts: { ...EMPTY_COUNTS } };
const summary = computed<ApplicationSummary>(() => controller.workspace?.summary ?? EMPTY_SUMMARY);
const workspaceItems = computed<ApplicationListItem[]>(() => controller.workspace?.items ?? []);
const hasSummary = computed(() => Boolean(controller.workspace));
const initialLoading = computed(() => controller.loading && !controller.workspace);

const statusOptions: SelectOption[] = [
  { value: "all", label: "全部状态" },
  ...APPLICATION_STATUS_ORDER.map((status) => ({
    value: status,
    label: APPLICATION_STATUS_META[status].label,
    dotClass: APPLICATION_STATUS_META[status].dotClass,
  })),
];
const sortOptions: SelectOption[] = [
  { value: "updated_desc", label: "最近更新" },
  { value: "created_desc", label: "最近创建" },
  { value: "created_asc", label: "最早创建" },
];
const statusModel = computed({
  get: () => filters.status,
  set: (value: string) => { filters.status = value as ApplicationResolution; },
});
const sortModel = computed({
  get: () => filters.sort,
  set: (value: string) => { filters.sort = value as ApplicationSort; },
});

const stats = computed(() => [
  {
    key: "total",
    label: "累计记录",
    value: summary.value.total,
    helper: "全部投递记录",
    icon: Layers3,
    iconClass: "bg-[#EEF0FF] text-[#565ACC]",
    accentClass: "text-[#565ACC]",
  },
  {
    key: "draft",
    label: "待投递",
    value: summary.value.counts.draft,
    helper: "本地草稿，尚未模拟投递",
    icon: Clock3,
    iconClass: "bg-[#FFF4DF] text-[#B0781F]",
    accentClass: "text-[#B0781F]",
  },
  {
    key: "interviewing",
    label: "笔试与面试",
    value: summary.value.counts.interviewing,
    helper: "面试阶段；笔试暂未独立统计",
    icon: CalendarDays,
    iconClass: "bg-[#E8F8F3] text-[#0B8874]",
    accentClass: "text-[#0B8874]",
  },
  {
    key: "offered",
    label: "已获 Offer",
    value: summary.value.counts.offered,
    helper: "已记录 Offer 结局",
    icon: Trophy,
    iconClass: "bg-[#EAF8EE] text-[#15935E]",
    accentClass: "text-[#15935E]",
  },
]);

const hasActiveFilters = computed(() =>
  Boolean(filters.keyword.trim()) || filters.status !== "all" || filters.sort !== "updated_desc",
);

function queryForView(): ApplicationWorkspaceQuery {
  if (view.value === "journey") {
    return { keyword: "", status: "all", sort: "updated_desc" };
  }
  return { keyword: filters.keyword, status: filters.status, sort: filters.sort };
}

function refreshCurrentView(): void {
  void controller.loadWorkspace(queryForView());
}

function submitSearchNow(): void {
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
  if (view.value === "list") refreshCurrentView();
}

function clearFiltersNow(): void {
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
  filters.keyword = "";
  filters.status = "all";
  filters.sort = "updated_desc";
}

function changeView(next: "list" | "journey"): void {
  if (view.value === next) return;
  view.value = next;
}

function openCreateWizard(): void {
  controller.clearFeedback();
  wizardOpen.value = true;
}

function openDetail(applicationId: string): void {
  selectedApplicationId.value = applicationId;
  detailOpen.value = true;
}

function closeDetail(): void {
  detailOpen.value = false;
  selectedApplicationId.value = null;
}

let handledApprovalLink = "";
watch(
  [() => route.query.approval_task_id, () => controller.workspace],
  () => {
    const raw = route.query.approval_task_id;
    if (typeof raw !== "string" || !raw) {
      handledApprovalLink = "";
      return;
    }
    if (!controller.workspace || handledApprovalLink === raw) return;
    const match = workspaceItems.value.find((item) => item.next_action?.reference_id === raw);
    if (!match) return;
    handledApprovalLink = raw;
    openDetail(match.application.application_id);
  },
  { immediate: true },
);

function handleDetailChanged(): void {
  refreshCurrentView();
}

function handleCreated(record: ApplicationRecord): void {
  wizardOpen.value = false;
  view.value = "list";
  filters.keyword = "";
  filters.status = "all";
  filters.sort = "updated_desc";
  journeyStage.value = "draft";
  journeyChosen = true;
  controller.notice = `已创建「${record.job.company} · ${record.job.title}」的投递记录。`;
  refreshCurrentView();
}

function selectJourneyStage(stage: JourneyStageKey): void {
  journeyStage.value = stage;
  journeyChosen = true;
}

watch(
  [view, () => filters.status, () => filters.sort],
  () => { refreshCurrentView(); },
);

watch(
  () => filters.keyword,
  () => {
    if (view.value !== "list") return;
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      searchTimer = null;
      if (view.value === "list") refreshCurrentView();
    }, 280);
  },
);

watch(
  [view, () => controller.workspace?.generated_at],
  () => {
    if (view.value !== "journey" || !controller.workspace || journeyChosen) return;
    const first = JOURNEY_STAGE_DEFINITIONS.find(
      (stage) => summaryStageCount(summary.value, stage.key) > 0,
    );
    journeyStage.value = first?.key ?? "draft";
  },
  { immediate: true },
);

onMounted(() => { refreshCurrentView(); });
onBeforeUnmount(() => { if (searchTimer) clearTimeout(searchTimer); });

const currentStage = computed(() => {
  if (journeyStage.value === "closed") {
    return {
      key: "closed" as const,
      label: "结束记录",
      status: null,
      hint: "已拒绝与已撤回",
    };
  }
  return JOURNEY_STAGE_DEFINITIONS.find((stage) => stage.key === journeyStage.value)
    ?? JOURNEY_STAGE_DEFINITIONS[0];
});

const currentStageCount = computed(() => summaryStageCount(summary.value, journeyStage.value));

const stageItems = computed<ApplicationListItem[]>(() => {
  if (journeyStage.value === "written_test") return [];
  if (journeyStage.value === "closed") {
    return workspaceItems.value.filter((item) =>
      item.application.status === "rejected" || item.application.status === "cancelled",
    );
  }
  return workspaceItems.value.filter((item) => item.application.status === journeyStage.value);
});

function stageDescription(stage: JourneyStageKey): string {
  if (stage === "draft") return "当前待投递记录。下一步可准备确认材料并发起模拟投递审批；本页不会自动创建审批。";
  if (stage === "submitted") return "已记录本地模拟投递回执，等待后续招聘进展。";
  if (stage === "written_test") return "现有投递状态机没有独立笔试状态，暂未独立统计，因此不以 0 误报；笔试安排只能作为待核对的招聘邮件候选在详情中查看，不会改写投递状态。";
  if (stage === "interviewing") return "当前处于面试阶段。具体面试时间仅来自已关联日程或招聘事件，不做推断。";
  if (stage === "offered") return "已记录获得 Offer 的投递记录。";
  return "已拒绝和已撤回的结束记录独立保留在此处，不会从页面隐藏或丢失。";
}
</script>

<template>
  <div class="applications-page">
    <div class="applications-inner">
      <section class="page-intro">
        <div class="min-w-0">
          <div class="intro-eyebrow">
            <span class="intro-eyebrow__dot" aria-hidden="true" />
            {{ APPLICATIONS_MODE_LABEL }}
          </div>
          <h2 class="intro-title">每一步，都有迹可循</h2>
          <p class="intro-subtitle">管理求职机会，推进你的申请进程。</p>
        </div>
        <div class="flex shrink-0 items-center gap-2 self-start sm:self-auto">
          <span v-if="IS_MOCK_APPLICATIONS" class="hidden rounded-full border border-[#F3D9B1] bg-[#FFF8EC] px-2.5 py-1 text-[10.5px] font-medium text-[#9A5B0B] sm:inline-flex">合成演示数据</span>
          <Button
            size="default"
            class="!h-9 !rounded-[9px] !bg-[#6366F1] !px-4 !text-[12.5px] hover:!bg-[#5558E3]"
            @click="openCreateWizard"
          >
            <Plus :size="15" :stroke-width="2.1" />新建投递
          </Button>
        </div>
      </section>

      <div v-if="IS_MOCK_APPLICATIONS" class="mode-note" role="status">
        <Sparkles :size="14" class="shrink-0" aria-hidden="true" />
        <span>Mock 合成演示：页面记录、时间线、材料、日程与回执均为虚构，不请求真实后端或模型；切换真实模式后不会沿用这里的任何数据。</span>
      </div>

      <section class="stats-grid" aria-label="投递统计">
        <article v-for="stat in stats" :key="stat.key" class="stat-card">
          <div class="stat-card__head">
            <span class="stat-card__label">{{ stat.label }}</span>
            <span class="stat-card__icon" :class="stat.iconClass" aria-hidden="true">
              <component :is="stat.icon" :size="17" :stroke-width="1.8" />
            </span>
          </div>
          <p class="stat-card__value" :class="stat.accentClass">
            <template v-if="hasSummary">{{ stat.value }}</template>
            <span v-else-if="controller.loading" class="inline-flex items-center"><LoaderCircle :size="18" class="animate-spin" /></span>
            <span v-else aria-label="暂不可用">—</span>
          </p>
          <p class="stat-card__helper">{{ stat.helper }}</p>
        </article>
      </section>

      <div v-if="controller.error" class="feedback-banner is-error" role="alert">
        <CircleAlert :size="15" class="mt-0.5 shrink-0" />
        <span class="min-w-0 flex-1 break-words">{{ controller.error }}</span>
        <Button variant="outline" size="sm" class="!h-7 !shrink-0 !text-[11px]" :disabled="controller.loading" @click="refreshCurrentView">
          <RefreshCw :size="12" :class="{ 'animate-spin': controller.loading }" class="mr-1" />重试
        </Button>
      </div>
      <div v-if="controller.notice" class="feedback-banner is-success" role="status">
        <CheckCircle2 :size="15" class="mt-0.5 shrink-0" />
        <span class="min-w-0 flex-1 break-words">{{ controller.notice }}</span>
      </div>

      <section class="applications-surface">
        <header class="view-toolbar">
          <div class="view-switch" role="tablist" aria-label="投递管理视图">
            <button
              type="button"
              role="tab"
              :aria-selected="view === 'list'"
              class="view-switch__button"
              :class="{ 'is-active': view === 'list' }"
              @click="changeView('list')"
            >
              <FileText :size="14" :stroke-width="1.8" />投递列表
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="view === 'journey'"
              class="view-switch__button"
              :class="{ 'is-active': view === 'journey' }"
              @click="changeView('journey')"
            >
              <Sparkles :size="14" :stroke-width="1.8" />求职进程
            </button>
          </div>
          <span class="view-toolbar__hint">
            {{ !hasSummary
              ? (controller.loading ? '加载中…' : '暂不可用')
              : view === 'list' ? `共 ${summary.total} 条记录` : '当前状态分布 · 不代表历史转化率' }}
          </span>
        </header>

        <!-- 列表视图 -->
        <div v-if="view === 'list'" class="list-view">
          <div class="list-filters">
            <div class="relative min-w-0 flex-1 basis-[220px]">
              <Search :size="14" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#969AAF]" />
              <Input
                v-model="filters.keyword"
                placeholder="搜索公司或岗位"
                aria-label="搜索公司或岗位"
                maxlength="100"
                class="!h-9 !w-full !pl-9 !text-[12.5px]"
                @keyup.enter="submitSearchNow"
              />
            </div>
            <SelectControl
              v-model="statusModel"
              :options="statusOptions"
              aria-label="按投递状态筛选"
              class="!w-[132px] max-w-full"
            />
            <SelectControl
              v-model="sortModel"
              :options="sortOptions"
              aria-label="投递记录排序方式"
              class="!w-[126px] max-w-full"
            />
            <button
              v-if="hasActiveFilters"
              type="button"
              class="clear-filter"
              @click="clearFiltersNow"
            >清除筛选</button>
          </div>

          <div v-if="controller.workspace?.warnings.length && !IS_MOCK_APPLICATIONS" class="inline-warning" role="status">
            <CircleAlert :size="14" class="mt-0.5 shrink-0" />
            <div class="min-w-0">
              <p class="font-medium">部分只读数据源不可用，下一步行动与招聘候选可能不完整：</p>
              <ul class="mt-0.5 list-disc space-y-0.5 pl-4">
                <li v-for="(warning, index) in controller.workspace.warnings" :key="index" class="break-words">{{ warning }}</li>
              </ul>
            </div>
          </div>

          <div v-if="initialLoading" class="list-skeleton" role="status" aria-label="正在加载投递列表">
            <div class="list-skeleton__head"><LoaderCircle :size="14" class="animate-spin" />正在读取真实投递记录…</div>
            <div v-for="index in 4" :key="index" class="list-skeleton__row">
              <span class="h-9 w-9 animate-pulse rounded-[10px] bg-[#EEF0F8]" />
              <span class="flex-1 space-y-2"><span class="block h-3 w-[34%] animate-pulse rounded bg-[#EEF0F8]" /><span class="block h-2.5 w-[24%] animate-pulse rounded bg-[#F2F3F9]" /></span>
              <span class="h-6 w-16 animate-pulse rounded-full bg-[#EEF0F8]" />
            </div>
          </div>

          <div v-else-if="!controller.workspace" class="empty-state" role="alert">
            <span class="empty-state__icon empty-state__icon--error" aria-hidden="true">
              <CircleAlert :size="22" :stroke-width="1.7" />
            </span>
            <h3 class="empty-state__title">投递数据暂不可用</h3>
            <p class="empty-state__copy">未能读取真实投递数据；统计和记录总数暂不显示，不会用 0 冒充成功读取的数据。</p>
            <Button variant="outline" size="sm" class="!h-8 !text-[12px]" :disabled="controller.loading" @click="refreshCurrentView">
              <RefreshCw :size="12" class="mr-1" />重试
            </Button>
          </div>

          <div v-else-if="controller.workspace && !workspaceItems.length" class="empty-state">
            <span class="empty-state__icon" aria-hidden="true">
              <BriefcaseBusiness :size="22" :stroke-width="1.7" />
            </span>
            <template v-if="summary.total === 0">
              <h3 class="empty-state__title">还没有投递记录</h3>
              <p class="empty-state__copy">从已收藏或可信岗位中选一个机会，创建第一条本地模拟投递记录。</p>
              <Button size="sm" class="!h-8 !text-[12px]" @click="openCreateWizard"><Plus :size="13" class="mr-1" />新建投递</Button>
            </template>
            <template v-else>
              <h3 class="empty-state__title">没有符合筛选条件的投递记录</h3>
              <p class="empty-state__copy">可以换一个公司或岗位关键词，或清除当前状态筛选。</p>
              <Button variant="outline" size="sm" class="!h-8 !text-[12px]" @click="clearFiltersNow">清除筛选</Button>
            </template>
          </div>

          <template v-else-if="controller.workspace">
            <div class="list-table" role="table" aria-label="投递记录列表">
              <div class="list-table__head" role="row">
                <span role="columnheader">公司 / 岗位</span>
                <span role="columnheader">当前状态</span>
                <span role="columnheader">下一步行动</span>
                <span role="columnheader">记录日期</span>
                <span aria-hidden="true" />
              </div>
              <button
                v-for="item in workspaceItems"
                :key="item.application.application_id"
                type="button"
                role="row"
                class="list-row"
                :aria-label="`查看 ${item.application.job.company} ${item.application.job.title} 的投递详情`"
                @click="openDetail(item.application.application_id)"
              >
                <span class="list-row__company" role="cell">
                  <span class="list-row__avatar" :class="companyTone(item.application.job.company)" aria-hidden="true">
                    {{ companyInitial(item.application.job.company) }}
                  </span>
                  <span class="min-w-0 flex-1">
                    <span class="list-row__company-name">{{ item.application.job.company }}</span>
                    <span class="list-row__job-title">{{ item.application.job.title }}</span>
                    <span class="list-row__mobile-meta">{{ item.application.job.cities.join('、') || '城市未提供' }} · {{ formatRecordDate(item.application.created_at) }}</span>
                  </span>
                </span>
                <span class="list-row__status" role="cell">
                  <span class="status-pill" :class="APPLICATION_STATUS_META[item.application.status].badgeClass">
                    <span class="h-1.5 w-1.5 rounded-full" :class="APPLICATION_STATUS_META[item.application.status].dotClass" />
                    {{ APPLICATION_STATUS_META[item.application.status].label }}
                  </span>
                </span>
                <span class="list-row__next" role="cell">
                  <span v-if="item.next_action" class="block min-w-0">
                    <span class="block truncate text-[11.5px] text-[#535978]">{{ item.next_action.title }}</span>
                    <span v-if="item.next_action.due_at" class="mt-0.5 block truncate text-[10px] text-[#8A8EA4]">{{ formatActionDate(item.next_action.due_at) }} · {{ item.next_action.source }}</span>
                    <span v-else class="mt-0.5 block truncate text-[10px] text-[#8A8EA4]">{{ item.next_action.source }}</span>
                  </span>
                  <span v-else class="text-[11px] text-[#9A9EB2]">暂无已关联安排</span>
                  <span v-if="item.recruitment_candidate_count" class="mt-1 block text-[10px] leading-relaxed text-[#9A5B0B]">
                    另有 {{ item.recruitment_candidate_count }} 条招聘事件候选待核对（不计入行动）
                  </span>
                </span>
                <span class="list-row__date" role="cell">{{ formatRecordDate(item.application.created_at) }}</span>
                <span class="list-row__chevron" aria-hidden="true"><ChevronRight :size="15" /></span>
              </button>
            </div>
            <div class="list-footer">
              <span>共 {{ summary.total }} 条投递记录</span>
              <span v-if="workspaceItems.length !== summary.total">当前筛选显示 {{ workspaceItems.length }} 条</span>
              <span class="ml-auto">点击任意一行查看详情</span>
            </div>
          </template>
        </div>

        <!-- 求职进程视图 -->
        <div v-else class="journey-view">
          <div v-if="initialLoading" class="flex items-center justify-center gap-2 rounded-[12px] border border-dashed border-[#DDE0EC] bg-[#FCFCFE] px-4 py-14 text-[12px] text-[#7A7F96]">
            <LoaderCircle :size="15" class="animate-spin" />正在读取真实阶段分布…
          </div>
          <template v-else-if="controller.workspace">
            <ApplicationProcessCurve
              :summary="summary"
              :active-stage="journeyStage"
              @select="selectJourneyStage"
            />

            <section class="stage-panel" aria-live="polite">
              <header class="stage-panel__head">
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <h3 class="stage-panel__title">{{ currentStage.label }} · 行动清单</h3>
                    <span v-if="journeyStage === 'written_test'" class="stage-panel__count">暂未独立统计</span>
                    <span v-else class="stage-panel__count">{{ currentStageCount }} 条记录</span>
                  </div>
                  <p class="mt-1.5 max-w-[760px] text-[11.5px] leading-relaxed text-[#7A7F96]">{{ stageDescription(journeyStage) }}</p>
                </div>
                <Button variant="outline" size="sm" class="!h-8 !shrink-0 !text-[11.5px]" @click="changeView('list')">
                  返回列表<ArrowRight :size="13" class="ml-1" />
                </Button>
              </header>

              <div v-if="journeyStage === 'written_test'" class="stage-empty">
                <CircleAlert :size="18" class="text-[#B0781F]" />
                <p>当前后端状态机没有“笔试”状态，该阶段暂未独立统计，因此显示“—”而不是 0；招聘邮件中的笔试事件可在对应投递详情中作为待核对候选查看。</p>
              </div>
              <div v-else-if="!stageItems.length" class="stage-empty">
                <CheckCircle2 :size="18" class="text-[#8A8EA4]" />
                <p>这个阶段当前没有投递记录。可以点选曲线上的其他阶段查看行动清单。</p>
              </div>
              <div v-else class="stage-grid">
                <button
                  v-for="item in stageItems"
                  :key="item.application.application_id"
                  type="button"
                  class="stage-card"
                  :aria-label="`查看 ${item.application.job.company} ${item.application.job.title} 的投递详情`"
                  @click="openDetail(item.application.application_id)"
                >
                  <div class="flex items-start gap-2.5">
                    <span class="list-row__avatar" :class="companyTone(item.application.job.company)" aria-hidden="true">
                      {{ companyInitial(item.application.job.company) }}
                    </span>
                    <div class="min-w-0 flex-1">
                      <p class="truncate text-[12px] font-semibold text-[#30324C]">{{ item.application.job.company }}</p>
                      <p class="mt-1 break-words text-[12.5px] font-medium leading-snug text-[#424665]">{{ item.application.job.title }}</p>
                    </div>
                    <span v-if="journeyStage === 'closed'" class="shrink-0">
                      <span class="status-pill" :class="APPLICATION_STATUS_META[item.application.status].badgeClass">
                        <span class="h-1.5 w-1.5 rounded-full" :class="APPLICATION_STATUS_META[item.application.status].dotClass" />
                        {{ APPLICATION_STATUS_META[item.application.status].label }}
                      </span>
                    </span>
                  </div>
                  <div class="mt-3 rounded-[9px] border border-[#ECEEF6] bg-[#FAFAFD] px-3 py-2.5">
                    <p class="text-[10px] font-medium uppercase tracking-[0.08em] text-[#8A8EA4]">下一步行动</p>
                    <p v-if="item.next_action" class="mt-1 break-words text-[11.5px] font-medium leading-snug text-[#4E5372]">{{ item.next_action.title }}</p>
                    <p v-else class="mt-1 text-[11.5px] text-[#9599AE]">暂无已关联安排</p>
                    <p v-if="item.recruitment_candidate_count" class="mt-1 text-[10.5px] leading-relaxed text-[#9A5B0B]">
                      待核对候选 {{ item.recruitment_candidate_count }} 条（不计入行动）
                    </p>
                    <p v-if="item.next_action?.due_at" class="mt-1 text-[10.5px] text-[#8A8EA4]">{{ formatActionDate(item.next_action.due_at) }} · {{ item.next_action.source }}</p>
                  </div>
                  <div class="mt-3 flex items-center justify-between gap-2 text-[10.5px] text-[#8A8EA4]">
                    <span class="truncate">{{ item.application.job.cities.join('、') || '城市未提供' }} · 记录于 {{ formatRecordDate(item.application.created_at) }}</span>
                    <span class="inline-flex shrink-0 items-center gap-0.5 font-medium text-[#6366F1]">查看详情<ChevronRight :size="12" /></span>
                  </div>
                </button>
              </div>
            </section>
          </template>
          <div v-else class="stage-empty">
            <CircleAlert :size="18" class="text-[#B0781F]" />
            <p>阶段分布暂不可用；读取失败时不把统计显示为 0。请稍后重试。</p>
          </div>
        </div>
      </section>

      <p class="page-footnote">
        投递记录仅用于本地管理；所有模拟投递都需要人工审批，不会向招聘网站自动投递或发送真实邮件。
      </p>
    </div>

    <ApplicationCreateWizard
      :open="wizardOpen"
      :controller="controller"
      @close="wizardOpen = false"
      @created="handleCreated"
    />

    <ApplicationDetailDrawer
      :open="detailOpen"
      :application-id="selectedApplicationId"
      :controller="controller"
      @close="closeDetail"
      @changed="handleDetailChanged"
    />
  </div>
</template>

<style scoped>
.applications-page {
  flex: 1 1 0%;
  min-width: 0;
  overflow-x: clip;
  background: #f6f7fb;
}
.applications-inner {
  width: 100%;
  max-width: 1500px;
  margin: 0 auto;
  padding: 22px 28px 38px;
}
.page-intro {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
}
.intro-eyebrow {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #6d72b8;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.09em;
}
.intro-eyebrow__dot { width: 5px; height: 5px; border-radius: 999px; background: #6366f1; }
.intro-title {
  margin: 5px 0 0;
  color: #242438;
  font-size: clamp(24px, 2.3vw, 31px);
  font-weight: 650;
  line-height: 1.25;
  letter-spacing: -0.035em;
}
.intro-subtitle { margin: 7px 0 0; color: #686c83; font-size: 13px; line-height: 1.6; }
.mode-note {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin-top: 14px;
  border: 1px solid #eee0c9;
  border-radius: 10px;
  background: #fffaf1;
  padding: 9px 11px;
  color: #865f24;
  font-size: 11.5px;
  line-height: 1.6;
}
.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-top: 18px;
}
.stat-card {
  min-width: 0;
  border: 1px solid #e7e9f2;
  border-radius: 14px;
  background: #ffffff;
  padding: 14px 15px 13px;
  box-shadow: 0 8px 24px rgba(49, 50, 88, 0.03);
}
.stat-card__head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.stat-card__label { color: #5e637d; font-size: 11.5px; font-weight: 500; line-height: 1.4; }
.stat-card__icon { display: inline-flex; width: 31px; height: 31px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 9px; }
.stat-card__value { margin: 9px 0 0; font-size: 27px; font-weight: 650; line-height: 1; letter-spacing: -0.04em; font-variant-numeric: tabular-nums; }
.stat-card__helper { margin: 7px 0 0; overflow: hidden; text-overflow: ellipsis; color: #8a8ea4; font-size: 10.5px; line-height: 1.5; white-space: nowrap; }
.feedback-banner { display: flex; align-items: flex-start; gap: 8px; margin-top: 12px; border-radius: 10px; padding: 9px 11px; border: 1px solid; font-size: 12px; line-height: 1.6; }
.feedback-banner.is-error { border-color: #f3c7c7; background: #fff1f1; color: #b43b47; }
.feedback-banner.is-success { border-color: #bde8d4; background: #edfbf4; color: #16855a; }
.applications-surface { margin-top: 17px; border: 1px solid #e7e9f2; border-radius: 14px; background: #ffffff; box-shadow: 0 8px 26px rgba(49, 50, 88, 0.035); overflow: hidden; }
.view-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 16px; border-bottom: 1px solid #eef0f6; }
.view-switch { display: inline-flex; align-items: center; gap: 2px; border-radius: 10px; background: #f4f5fa; padding: 3px; }
.view-switch__button { display: inline-flex; align-items: center; gap: 5px; border: 0; border-radius: 8px; padding: 7px 12px; background: transparent; color: #7a7f96; font-size: 12px; font-weight: 500; line-height: 1.2; transition: background-color 150ms ease, color 150ms ease, box-shadow 150ms ease; }
.view-switch__button.is-active { background: #ffffff; color: #4f46e5; box-shadow: 0 1px 4px rgba(50, 51, 92, 0.1); }
.view-switch__button:focus-visible { outline: none; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.18); }
.view-toolbar__hint { color: #8a8ea4; font-size: 11px; white-space: nowrap; }
.list-view { padding: 14px 16px 13px; }
.list-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.clear-filter { border: 0; border-radius: 7px; padding: 5px 7px; background: transparent; color: #6366f1; font-size: 11.5px; white-space: nowrap; }
.clear-filter:hover { background: #f4f5ff; }
.inline-warning { display: flex; align-items: flex-start; gap: 8px; margin-top: 10px; border: 1px solid #f3d9b1; border-radius: 9px; background: #fff9ee; padding: 9px 11px; color: #8a5a12; font-size: 11.5px; line-height: 1.6; }
.list-skeleton { margin-top: 12px; border: 1px solid #eef0f6; border-radius: 12px; overflow: hidden; }
.list-skeleton__head { display: flex; align-items: center; gap: 7px; padding: 11px 13px; border-bottom: 1px solid #f0f1f7; color: #7a7f96; font-size: 11.5px; }
.list-skeleton__row { display: flex; align-items: center; gap: 11px; padding: 13px; border-bottom: 1px solid #f2f3f8; }
.list-skeleton__row:last-child { border-bottom: 0; }
.empty-state { display: flex; flex-direction: column; align-items: center; padding: 48px 16px 42px; text-align: center; }
.empty-state__icon { display: flex; width: 48px; height: 48px; align-items: center; justify-content: center; border-radius: 14px; background: #eef0ff; color: #6366f1; }
.empty-state__icon--error { background: #fff1f1; color: #b43b47; }
.empty-state__title { margin: 12px 0 0; color: #3f4462; font-size: 14px; font-weight: 600; }
.empty-state__copy { max-width: 390px; margin: 5px 0 13px; color: #8a8ea4; font-size: 12px; line-height: 1.7; }
.list-table { margin-top: 12px; border: 1px solid #eceef6; border-radius: 11px; overflow: hidden; }
.list-table__head { display: grid; grid-template-columns: minmax(220px, 1.5fr) 122px minmax(160px, 1.15fr) 88px 22px; gap: 12px; align-items: center; padding: 9px 12px; background: #fafbfe; color: #8a8ea4; font-size: 10.5px; font-weight: 500; }
.list-row { display: grid; width: 100%; grid-template-columns: minmax(220px, 1.5fr) 122px minmax(160px, 1.15fr) 88px 22px; gap: 12px; align-items: center; border: 0; border-top: 1px solid #f0f1f7; padding: 12px; background: #ffffff; color: inherit; text-align: left; transition: background-color 150ms ease; }
.list-row:hover { background: #fafbff; }
.list-row:focus-visible { position: relative; z-index: 1; outline: none; box-shadow: inset 0 0 0 2px rgba(99, 102, 241, 0.32); }
.list-row__company { display: flex; min-width: 0; align-items: center; gap: 10px; }
.list-row__avatar { display: inline-flex; width: 37px; height: 37px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 11px; font-size: 13px; font-weight: 650; }
.list-row__company-name { display: block; overflow: hidden; text-overflow: ellipsis; color: #2f314e; font-size: 12.5px; font-weight: 600; line-height: 1.35; white-space: nowrap; }
.list-row__job-title { display: block; margin-top: 3px; overflow: hidden; text-overflow: ellipsis; color: #6e738b; font-size: 11.5px; line-height: 1.4; white-space: nowrap; }
.list-row__mobile-meta { display: none; }
.list-row__status { display: flex; min-width: 0; align-items: center; }
.status-pill { display: inline-flex; max-width: 100%; align-items: center; gap: 5px; border: 1px solid; border-radius: 999px; padding: 4px 8px; font-size: 10.5px; font-weight: 500; line-height: 1.1; white-space: nowrap; }
.list-row__next { display: block; min-width: 0; line-height: 1.45; }
.list-row__date { color: #6e738b; font-size: 11.5px; white-space: nowrap; }
.list-row__chevron { display: flex; align-items: center; justify-content: flex-end; color: #a2a6b9; }
.list-row:hover .list-row__chevron { color: #6366f1; }
.list-footer { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 12px; padding: 11px 3px 0; color: #8a8ea4; font-size: 10.5px; }
.journey-view { padding: 14px 16px 16px; }
.stage-panel { margin-top: 14px; border: 1px solid #e7e9f2; border-radius: 14px; background: #ffffff; padding: 15px 16px 16px; }
.stage-panel__head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px; }
.stage-panel__title { margin: 0; color: #2f314e; font-size: 14px; font-weight: 600; letter-spacing: -0.01em; }
.stage-panel__count { display: inline-flex; align-items: center; border: 1px solid #e3e5f3; border-radius: 999px; padding: 2px 7px; background: #fafbff; color: #6b70a5; font-size: 10px; white-space: nowrap; }
.stage-empty { display: flex; align-items: flex-start; gap: 8px; margin-top: 13px; border: 1px dashed #dfe2ee; border-radius: 10px; background: #fbfcff; padding: 13px; color: #7a7f96; font-size: 11.5px; line-height: 1.65; }
.stage-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 11px; margin-top: 13px; }
.stage-card { display: block; width: 100%; min-width: 0; border: 1px solid #e8eaf4; border-radius: 12px; background: #ffffff; padding: 12px; text-align: left; transition: border-color 150ms ease, box-shadow 150ms ease, transform 150ms ease; }
.stage-card:hover { border-color: #c8ccf4; box-shadow: 0 8px 20px rgba(50, 52, 101, 0.07); transform: translateY(-1px); }
.stage-card:focus-visible { outline: none; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.2); }
.page-footnote { margin: 14px 0 0; color: #9599ae; font-size: 10.5px; line-height: 1.6; text-align: center; }
@media (max-width: 1179px) { .applications-inner { padding: 20px 24px 32px; } .stage-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 899px) {
  .stats-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .list-table__head { display: none; }
  .list-table { border: 0; border-radius: 0; overflow: visible; }
  .list-row { grid-template-columns: minmax(0, 1fr) auto; gap: 9px 10px; border: 1px solid #e9ebf4; border-radius: 11px; margin-top: 9px; padding: 11px; }
  .list-row__company { grid-column: 1 / 2; grid-row: 1; }
  .list-row__status { grid-column: 2 / 3; grid-row: 1; align-items: flex-start; justify-content: flex-end; }
  .list-row__next { grid-column: 1 / 3; grid-row: 2; border-radius: 8px; background: #fafbfe; padding: 7px 9px; }
  .list-row__date { display: none; }
  .list-row__chevron { grid-column: 2 / 3; grid-row: 3; justify-content: flex-end; }
  .list-row__mobile-meta { display: block; margin-top: 3px; color: #8a8ea4; font-size: 10.5px; line-height: 1.45; }
  .list-row__company-name { white-space: normal; }
  .list-row__job-title { white-space: normal; }
}
@media (max-width: 639px) {
  .applications-inner { padding: 16px 16px 26px; }
  .page-intro { gap: 10px; }
  .intro-title { font-size: 24px; }
  .intro-subtitle { font-size: 12px; }
  .stats-grid { gap: 9px; margin-top: 14px; }
  .stat-card { padding: 11px 11px 10px; border-radius: 12px; }
  .stat-card__label { font-size: 10.5px; }
  .stat-card__icon { width: 27px; height: 27px; border-radius: 8px; }
  .stat-card__value { margin-top: 7px; font-size: 23px; }
  .stat-card__helper { margin-top: 5px; font-size: 9.5px; }
  .stat-card__helper { white-space: normal; min-height: 28px; }
  .applications-surface { margin-top: 13px; border-radius: 12px; }
  .view-toolbar { padding: 10px 11px; }
  .view-switch__button { padding: 7px 9px; font-size: 11.5px; }
  .view-toolbar__hint { display: none; }
  .list-view, .journey-view { padding: 11px 10px 12px; }
  .list-filters { gap: 7px; }
  .list-filters > .relative { flex-basis: 100%; }
  .list-filters :deep(button[aria-label="按投递状态筛选"]), .list-filters :deep(button[aria-label="投递记录排序方式"] ) { width: auto; flex: 1 1 0%; }
  .stage-grid { grid-template-columns: 1fr; }
  .stage-panel { padding: 13px 12px; }
  .page-footnote { font-size: 10px; text-align: left; }
}
@media (max-width: 380px) {
  .applications-inner { padding-left: 12px; padding-right: 12px; }
  .stat-card__helper { min-height: 0; }
}
@media (prefers-reduced-motion: reduce) {
  .view-switch__button, .list-row, .stage-card { transition: none; }
}
</style>

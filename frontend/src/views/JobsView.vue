<script setup lang="ts">
/** 岗位探索页面：真实搜索、引用收藏、批量规则匹配、匹配复用与精确助手交接。 */
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { RouterLink, useRouter } from "vue-router";
import {
  Bookmark,
  ChevronDown,
  Compass,
  Filter,
  MapPin,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Upload,
} from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import CityPickerDialog from "@/components/jobs/CityPickerDialog.vue";
import JobDetailPanel from "@/components/jobs/JobDetailPanel.vue";
import ManualImportDialog from "@/components/jobs/ManualImportDialog.vue";
import { setPendingAssistantContext } from "@/composables/useAssistantHandoff";
import { takePendingJobSearchPrefill } from "@/composables/useJobSearchPrefill";
import { useJobExploration } from "@/composables/useJobExploration";
import { assistantApi } from "@/services/assistantApi";
import { jobIdentity } from "@/services/jobsApi";
import {
  formatDateTime,
  MATCH_CATEGORY_META,
  MATCH_CATEGORY_ORDER,
  matchCounts,
  RECRUIT_TYPE_LABELS,
  sortJobItems,
} from "@/lib/jobs";
import type {
  JobItem,
  JobMatchItem,
  JobQueryState,
  JobSourceKey,
  MatchBatchResponse,
  MatchCategory,
  ResultTab,
  SortMode,
  RecruitType,
} from "@/types/jobs";

const FILTER_STORAGE_KEY = "offerpilot:jobs:filters:v1";
const RECRUIT_OPTIONS: RecruitType[] = ["intern", "campus", "social", "full_time", "part_time", "other"];
const SOURCE_OPTIONS: { key: JobSourceKey; label: string }[] = [
  { key: "job_radar", label: "Job Radar" },
  { key: "offerdao", label: "OfferDao" },
];

const router = useRouter();
const controller = useJobExploration();

const query = ref<JobQueryState>({ keyword: "", cities: [], recruit_types: [], sources: ["job_radar", "offerdao"], limit: 30 });
const lastSearchedQuery = ref<JobQueryState | null>(null);
const tab = ref<ResultTab>("search");
const sortMode = ref<SortMode>("match_priority");
const matchFilter = ref<MatchCategory | "all">("all");
const selectedIdentity = ref<string | null>(null);
const showCityPicker = ref(false);
const showImportDialog = ref(false);
const showAllCities = ref(false);
const filtersCollapsed = ref(true);
const favorites = ref<JobItem[]>([]);
const favoriteSet = ref<Set<string>>(new Set());
const matchBatch = ref<MatchBatchResponse | null>(null);
const matchNotice = ref("");
const mobilePane = ref<"list" | "detail">("list");
const showAllWarnings = ref(false);
const handoffBusy = ref(false);
const prefillNotice = ref("");
let suppressFilterPersist = false;
let searchSeq = 0;
let matchSeq = 0;
let viewSeq = 0;

function loadPersistedFilters() {
  try {
    const raw = localStorage.getItem(FILTER_STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw) as Partial<JobQueryState & { sortMode: SortMode; matchFilter: MatchCategory | "all" }>;
    query.value = {
      keyword: typeof saved.keyword === "string" ? saved.keyword : "",
      cities: Array.isArray(saved.cities) ? saved.cities.filter((c): c is string => typeof c === "string") : [],
      recruit_types: Array.isArray(saved.recruit_types) ? saved.recruit_types : [],
      sources: Array.isArray(saved.sources) && saved.sources.length ? saved.sources : ["job_radar", "offerdao"],
      limit: typeof saved.limit === "number" ? Math.min(100, Math.max(1, saved.limit)) : 30,
    };
    if (saved.sortMode === "match_priority" || saved.sortMode === "original") sortMode.value = saved.sortMode;
    if (saved.matchFilter && (saved.matchFilter === "all" || MATCH_CATEGORY_ORDER.includes(saved.matchFilter))) {
      matchFilter.value = saved.matchFilter;
    }
  } catch {
    // 忽略损坏的本地筛选缓存。
  }
}

function persistFilters() {
  // 来自求职复盘的一次性预填不写入 localStorage（不写长期偏好）。
  if (suppressFilterPersist) return;
  try {
    localStorage.setItem(FILTER_STORAGE_KEY, JSON.stringify({
      ...query.value, sortMode: sortMode.value, matchFilter: matchFilter.value,
    }));
  } catch {
    // 无痕模式或存储不可用时仅保留内存状态。
  }
}

watch([query, sortMode, matchFilter], persistFilters, { deep: true });

onMounted(() => {
  const pendingPrefill = takePendingJobSearchPrefill();
  loadPersistedFilters();
  if (pendingPrefill) {
    suppressFilterPersist = true;
    query.value = {
      ...query.value,
      keyword: pendingPrefill.keyword,
      cities: [...pendingPrefill.cities],
      recruit_types: [...pendingPrefill.recruit_types],
    };
    prefillNotice.value = "已填入求职复盘的岗位搜索建议；未自动发起搜索。请确认条件后手动点击“搜索岗位”。";
    void nextTick(() => {
      suppressFilterPersist = false;
    });
  }
  void refreshFavorites();
});

const queryChanged = computed(() => {
  if (!lastSearchedQuery.value) return false;
  return JSON.stringify(query.value) !== JSON.stringify(lastSearchedQuery.value);
});

const lastSearchFailed = computed(() => controller.error.startsWith("岗位搜索失败"));

const baseItems = computed<JobItem[]>(() => tab.value === "search" ? (controller.searchResult?.jobs ?? []) : favorites.value);

/** 仅对 identity 与 snapshot_hash 完全一致且批次有效的岗位复用匹配结果。 */
const matchByRef = computed(() => {
  const map = new Map<string, JobMatchItem>();
  if (matchBatch.value?.is_current) {
    for (const match of matchBatch.value.matches) map.set(jobIdentity(match.item), match);
  }
  return map;
});

/** 仅复用 identity 与 snapshot_hash 都完全一致的有效批次结论。 */
function reusableMatch(item: JobItem): JobMatchItem | null {
  const match = matchByRef.value.get(jobIdentity(item));
  if (!match || match.item.snapshot_hash !== item.snapshot_hash) return null;
  return match;
}

const itemsWithMatch = computed<JobItem[]>(() => baseItems.value.map((item) => {
  const match = reusableMatch(item);
  if (!match) return item;
  return { ...item, match_category: match.category, match_label: match.label, risk_flags: match.risk_flags };
}));

const priorityOrder = computed(() => matchBatch.value?.is_current ? matchBatch.value.matches.map((m) => jobIdentity(m.item)) : undefined);

const filteredItems = computed(() => {
  const list = itemsWithMatch.value.filter((item) => matchFilter.value === "all" || item.match_category === matchFilter.value);
  return sortJobItems(list, sortMode.value, priorityOrder.value);
});

const counts = computed(() => matchCounts(itemsWithMatch.value));
const selectedItem = computed(() => filteredItems.value.find((item) => jobIdentity(item) === selectedIdentity.value) ?? null);
const selectedMatch = computed<JobMatchItem | null>(() => selectedItem.value ? reusableMatch(selectedItem.value) : null);
const visibleCities = computed(() => showAllCities.value ? query.value.cities : query.value.cities.slice(0, 6));
const warnings = computed(() => controller.searchResult?.warnings ?? []);
const trustedScopeCount = computed(() => itemsWithMatch.value.filter((item) => item.trusted).length);

const scopeMatchNotice = computed(() => {
  if (!matchBatch.value || !matchBatch.value.is_current) return "";
  const matched = itemsWithMatch.value.filter((item) => reusableMatch(item) !== null).length;
  if (!matched) return "";
  return `当前范围已完成 ${matched} 个可信岗位的确定性规则匹配（未调用大模型），默认按匹配优先排序。`;
});

async function refreshFavorites() {
  const seq = ++viewSeq;
  const items = await controller.loadFavorites();
  if (seq !== viewSeq) return;
  favorites.value = items;
  favoriteSet.value = controller.favoriteIdentities();
}

async function validateCurrentMatch(): Promise<boolean> {
  if (!matchBatch.value) return true;
  const batchId = matchBatch.value.batch_id;
  const checked = await controller.validateMatchBatch(batchId);
  if (matchBatch.value?.batch_id !== batchId) return false;
  if (!checked || !checked.is_current) {
    matchBatch.value = null;
    matchFilter.value = "all";
    matchNotice.value = checked?.stale_reason || "匹配结果已失效或批次不存在，请重新匹配。";
    controller.error = "";
    return false;
  }
  matchBatch.value = checked;
  return true;
}

async function handleSearch() {
  const seq = ++searchSeq;
  prefillNotice.value = "";
  controller.clearFeedback();
  matchNotice.value = "";
  matchBatch.value = null;
  matchFilter.value = "all";
  tab.value = "search";
  const result = await controller.searchJobs(query.value);
  if (seq !== searchSeq) return;
  if (result) {
    // 只有成功搜索才更新“当前结果对应条件”；失败时旧结果保留并明确标为上一次。
    lastSearchedQuery.value = JSON.parse(JSON.stringify(query.value)) as JobQueryState;
  }
  if (result?.jobs.length) {
    selectedIdentity.value = jobIdentity(result.jobs[0]);
    mobilePane.value = "list";
  } else if (!result) {
    // 搜索失败时保留上次搜索结果，并明确标注为上次结果。
    selectedIdentity.value = controller.searchResult?.jobs.length ? jobIdentity(controller.searchResult.jobs[0]) : null;
  }
  await refreshFavorites();
  await validateCurrentMatch();
}

async function switchTab(next: ResultTab) {
  if (tab.value === next) return;
  const seq = ++viewSeq;
  tab.value = next;
  await validateCurrentMatch();
  matchFilter.value = "all";
  selectedIdentity.value = null;
  if (next === "favorites") {
    const items = await controller.loadFavorites();
    if (seq !== viewSeq) return;
    favorites.value = items;
    favoriteSet.value = controller.favoriteIdentities();
    if (favorites.value.length) selectedIdentity.value = jobIdentity(favorites.value[0]);
  } else if (controller.searchResult?.jobs.length) {
    selectedIdentity.value = jobIdentity(controller.searchResult.jobs[0]);
  }
}

async function handleToggleFavorite(item: JobItem) {
  await controller.toggleFavorite(item);
  favoriteSet.value = controller.favoriteIdentities();
  if (tab.value === "favorites") await refreshFavorites();
}

async function handleMatch() {
  const seq = ++matchSeq;
  matchNotice.value = "";
  const valid = await validateCurrentMatch();
  if (seq !== matchSeq || !valid) return;
  const items = itemsWithMatch.value.filter((item) => item.trusted && item.snapshot_hash);
  if (!items.length) {
    controller.notice = "当前范围没有可信岗位可匹配，请重新搜索或人工核验导入。";
    return;
  }
  if (!controller.activeResume) {
    controller.error = "尚未确认简历，请先前往「我的简历」页面确认后再匹配。";
    return;
  }
  const batch = await controller.matchBatch(tab.value, items, true);
  if (seq !== matchSeq) return;
  if (batch) {
    matchBatch.value = batch;
    sortMode.value = "match_priority";
    matchFilter.value = "all";
    if (selectedIdentity.value && !items.some((i) => jobIdentity(i) === selectedIdentity.value)) {
      selectedIdentity.value = items.length ? jobIdentity(items[0]) : null;
    }
  }
}

function selectItem(item: JobItem) {
  selectedIdentity.value = jobIdentity(item);
  mobilePane.value = "detail";
}

function toggleArrayValue<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

async function resolveAssistantSession(title: string): Promise<string | null> {
  if (controller.isMock) return "mock-session";
  try {
    const created = await assistantApi.createSession(title);
    return created.id;
  } catch (err: unknown) {
    controller.error = `无法创建独立岗位分析会话：${err instanceof Error ? err.message : "未知错误"}`;
    return null;
  }
}

async function handoffToAssistant(purpose: "analysis" | "materials") {
  const item = selectedItem.value;
  if (!item || handoffBusy.value) return;
  if (!item.trusted || !item.snapshot_hash) {
    controller.error = "该岗位缺少可信来源记录，请重新搜索或人工核验导入后再交接。";
    return;
  }
  handoffBusy.value = true;
  controller.clearFeedback();
  await validateCurrentMatch();
  const sessionTitle = `岗位分析 · ${item.job.company} · ${item.job.title}`.slice(0, 40);
  const sessionId = await resolveAssistantSession(sessionTitle);
  if (sessionId) {
    const handoff = await controller.handoffToAssistant(sessionId, item);
    if (handoff) {
      // 输入框只写自然语言；目标岗位与快照由服务端可信上下文保存和校验。
      const prompt = purpose === "analysis"
        ? `请结合我的简历，深入分析${item.job.company}的${item.job.title}岗位，说明匹配条件、技能差距和需要核实的信息。`
        : `请结合我的简历和${item.job.company}的${item.job.title}岗位，准备一份求职信草稿；仅生成草稿，不要自动发送或投递。`;
      setPendingAssistantContext({
        sessionId,
        jobIdentity: handoff.job_identity,
        snapshotHash: handoff.snapshot_hash,
        prompt: prompt.slice(0, 300),
        title: item.job.title,
        company: item.job.company,
      });
      await router.push({ name: "assistant" });
    }
  }
  handoffBusy.value = false;
}

function cityButtonText() {
  if (!query.value.cities.length) return "不限城市";
  if (query.value.cities.length === 1) return query.value.cities[0];
  return `已选 ${query.value.cities.length} 个城市`;
}
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-[#F6F7FB] px-4 pb-4 pt-3 lg:px-6">
    <div class="mx-auto flex h-full min-h-0 w-full max-w-[1640px] flex-col gap-2.5">
      <!-- 搜索区域（移动端可折叠筛选） -->
      <section class="shrink-0 rounded-[14px] border border-[#E7E9F2] bg-white p-3.5 shadow-[0_2px_12px_rgba(35,36,70,0.04)]">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <h1 class="flex items-center gap-1.5 text-[14px] font-semibold text-[#242438]"><Compass :size="15" class="text-[#6366F1]" />发现适合你的机会</h1>
            <button type="button" class="text-[11px] text-[#6366F1] lg:hidden" @click="filtersCollapsed = !filtersCollapsed">{{ filtersCollapsed ? "展开筛选" : "收起筛选" }}</button>
          </div>
          <div class="flex items-center gap-2">
            <span v-if="controller.isMock" class="rounded-full bg-[#EEF0FF] px-2 py-0.5 text-[10px] text-[#4F46E5]">Mock 合成模式</span>
            <Button variant="outline" size="sm" class="!h-7 !text-[11px]" @click="showImportDialog = true"><Upload :size="12" class="mr-1" />手动导入</Button>
          </div>
        </div>

        <div class="mt-2.5 flex flex-wrap items-center gap-2">
          <div class="relative min-w-[180px] flex-1">
            <Search :size="13" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#9398AD]" />
            <Input v-model="query.keyword" placeholder="搜索岗位、公司或技能" class="!h-8 !pl-8 !text-[12px]" @keyup.enter="handleSearch" />
          </div>
          <Button variant="outline" size="sm" class="!h-8 !min-w-[120px] !justify-between !text-[11px]" @click="showCityPicker = true">
            <span class="inline-flex items-center gap-1"><MapPin :size="12" class="text-[#6366F1]" />{{ cityButtonText() }}</span>
            <ChevronDown :size="12" />
          </Button>
          <select v-model.number="query.limit" aria-label="单次结果上限" class="hidden h-8 rounded-[8px] border border-[#E3E5F0] bg-white px-2 text-[11px] text-[#5B6078] outline-none focus:border-[#6366F1] sm:block">
            <option :value="20">每源 20 条</option><option :value="30">每源 30 条</option><option :value="50">每源 50 条</option><option :value="100">每源 100 条</option>
          </select>
          <Button size="sm" class="!h-8 !bg-[#6366F1] !px-4 !text-[11px] hover:!bg-[#5558E3]" :disabled="controller.loading" @click="handleSearch">{{ controller.loading ? "搜索中..." : "搜索岗位" }}</Button>
        </div>

        <div v-if="prefillNotice" class="mt-2 flex items-start justify-between gap-2 rounded-[8px] border border-[#D9DDF4] bg-[#F6F7FF] px-2.5 py-1.5 text-[10.5px] leading-relaxed text-[#4F46E5]" role="status" data-testid="jobs-prefill-notice">
          <span>{{ prefillNotice }}</span>
          <button type="button" class="shrink-0 text-[#8A8EA4]" aria-label="关闭预填提示" @click="prefillNotice = ''">关闭</button>
        </div>

        <div class="mt-2 hidden flex-wrap items-center gap-1.5 text-[11px] lg:flex">
          <span class="mr-1 text-[#8A8EA4]">招聘类型</span>
          <button v-for="type in RECRUIT_OPTIONS" :key="type" type="button"
            class="rounded-[6px] border px-2 py-0.5 transition-colors"
            :class="query.recruit_types.includes(type) ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E7E9F2] text-[#7A7F96]'"
            @click="query.recruit_types = toggleArrayValue(query.recruit_types, type)">{{ RECRUIT_TYPE_LABELS[type] }}</button>
          <span class="mx-1 text-[#D8DCEC]">|</span>
          <span class="mr-1 text-[#8A8EA4]">数据来源</span>
          <button v-for="source in SOURCE_OPTIONS" :key="source.key" type="button"
            class="rounded-[6px] border px-2 py-0.5 transition-colors"
            :class="query.sources.includes(source.key) ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E7E9F2] text-[#7A7F96]'"
            @click="query.sources = toggleArrayValue(query.sources, source.key)">{{ source.label }}</button>
        </div>

        <div v-if="!filtersCollapsed" class="mt-2 space-y-2 lg:hidden">
          <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span class="mr-1 text-[#8A8EA4]">招聘类型</span>
            <button v-for="type in RECRUIT_OPTIONS" :key="type" type="button" class="rounded-[6px] border px-2 py-0.5"
              :class="query.recruit_types.includes(type) ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E7E9F2] text-[#7A7F96]'"
              @click="query.recruit_types = toggleArrayValue(query.recruit_types, type)">{{ RECRUIT_TYPE_LABELS[type] }}</button>
          </div>
          <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span class="mr-1 text-[#8A8EA4]">数据来源</span>
            <button v-for="source in SOURCE_OPTIONS" :key="source.key" type="button" class="rounded-[6px] border px-2 py-0.5"
              :class="query.sources.includes(source.key) ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E7E9F2] text-[#7A7F96]'"
              @click="query.sources = toggleArrayValue(query.sources, source.key)">{{ source.label }}</button>
          </div>
        </div>

        <div v-if="query.cities.length" class="mt-2 flex flex-wrap items-center gap-1.5">
          <span class="text-[10px] text-[#8A8EA4]">已选城市</span>
          <span v-for="city in visibleCities" :key="city" class="inline-flex items-center gap-1 rounded-full border border-[#D9DDF4] bg-[#F6F7FF] px-1.5 py-0.5 text-[10px] text-[#4F46E5]">
            {{ city }}<button type="button" :aria-label="`移除 ${city}`" class="text-[#8A8EA4]" @click="query.cities = query.cities.filter((c) => c !== city)">×</button>
          </span>
          <button v-if="query.cities.length > 6" type="button" class="text-[10px] text-[#6366F1]" @click="showAllCities = !showAllCities">{{ showAllCities ? "收起" : `另 ${query.cities.length - 6} 个` }}</button>
          <button type="button" class="text-[10px] text-[#8A8EA4]" @click="query.cities = []">清空</button>
        </div>
      </section>

      <!-- 结果切换与批量匹配（压缩提示） -->
      <section class="shrink-0 rounded-[14px] border border-[#E7E9F2] bg-white p-2.5 shadow-[0_2px_12px_rgba(35,36,70,0.04)]">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1 rounded-[8px] bg-[#F4F5FA] p-0.5">
            <button type="button" class="rounded-[6px] px-2.5 py-1 text-[11px] font-medium" :class="tab === 'search' ? 'bg-white text-[#4F46E5]' : 'text-[#7A7F96]'" @click="switchTab('search')">搜索结果 {{ controller.searchResult?.jobs.length ?? 0 }}</button>
            <button type="button" class="rounded-[6px] px-2.5 py-1 text-[11px] font-medium" :class="tab === 'favorites' ? 'bg-white text-[#4F46E5]' : 'text-[#7A7F96]'" @click="switchTab('favorites')">我的收藏 {{ favorites.length }}</button>
          </div>
          <span v-if="queryChanged || lastSearchFailed" class="rounded-full bg-[#FFF8EC] px-2 py-0.5 text-[10px] text-[#B26A16]">{{ lastSearchFailed ? "搜索失败 · 下方仍为上次搜索结果" : "条件已修改 · 下方为上次搜索结果" }}</span>
          <span v-else-if="controller.searchResult" class="text-[10px] text-[#8A8EA4]">搜索 {{ formatDateTime(controller.searchResult.searched_at) }}<template v-if="controller.searchResult.snapshot_time"> · 快照 {{ formatDateTime(controller.searchResult.snapshot_time) }}</template></span>
        </div>

        <div class="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#ECEEF6] bg-[#FAFAFD] px-2.5 py-1.5 text-[11px]">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="font-medium text-[#242438]">批量简历匹配</span>
            <template v-if="controller.activeResume">
              <span class="text-[#6B7088]">生效简历 v{{ controller.activeResume.version_number }}（{{ formatDateTime(controller.activeResume.confirmed_at) }}）</span>
              <RouterLink to="/resume" class="text-[#6366F1] hover:underline">查看</RouterLink>
            </template>
            <span v-else class="text-[#B26A16]">未确认简历，请前往 <RouterLink to="/resume" class="text-[#6366F1] hover:underline">我的简历</RouterLink></span>
          </div>
          <Button size="sm" class="!h-7 !bg-[#6366F1] !text-[11px] hover:!bg-[#5558E3]" :disabled="controller.matching || !trustedScopeCount" @click="handleMatch">
            <RefreshCw :size="11" class="mr-1" />{{ controller.matching ? "匹配中..." : matchBatch ? "重新匹配" : "批量匹配" }}
          </Button>
        </div>

        <p v-if="scopeMatchNotice" class="mt-1.5 truncate text-[10px] text-[#16855A]" :title="scopeMatchNotice">{{ scopeMatchNotice }}</p>
        <p v-if="matchNotice" class="mt-1.5 text-[10px] text-[#C53B3B]">{{ matchNotice }}</p>
        <p v-if="controller.error" class="mt-1.5 text-[10px] text-[#C53B3B]">{{ controller.error }}</p>
        <p v-if="controller.notice" class="mt-1.5 text-[10px] text-[#16855A]">{{ controller.notice }}</p>

        <div class="mt-1.5 flex flex-wrap items-center gap-1">
          <span class="mr-1 inline-flex items-center gap-1 text-[10px] text-[#8A8EA4]"><Filter :size="11" />匹配筛选</span>
          <button type="button" class="rounded-full border px-2 py-0.5 text-[10px]" :class="matchFilter === 'all' ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E7E9F2] text-[#7A7F96]'" @click="matchFilter = 'all'">全部 {{ baseItems.length }}</button>
          <button v-for="category in MATCH_CATEGORY_ORDER" :key="category" type="button"
            class="rounded-full border px-2 py-0.5 text-[10px]"
            :class="[matchFilter === category ? 'ring-1 ring-[#6366F1]' : '', MATCH_CATEGORY_META[category].className]"
            @click="matchFilter = matchFilter === category ? 'all' : category">{{ MATCH_CATEGORY_META[category].label }} {{ counts[category] }}</button>
          <div class="ml-auto flex items-center gap-0.5 rounded-[7px] border border-[#E7E9F2] p-0.5 text-[10px]">
            <SlidersHorizontal :size="11" class="mx-1 text-[#9398AD]" />
            <button type="button" class="rounded-[5px] px-1.5 py-0.5" :class="sortMode === 'match_priority' ? 'bg-[#EEF0FF] font-medium text-[#4F46E5]' : 'text-[#7A7F96]'" @click="sortMode = 'match_priority'">匹配优先</button>
            <button type="button" class="rounded-[5px] px-1.5 py-0.5" :class="sortMode === 'original' ? 'bg-[#EEF0FF] font-medium text-[#4F46E5]' : 'text-[#7A7F96]'" @click="sortMode = 'original'">原始顺序</button>
          </div>
        </div>
      </section>

      <!-- 数据源状态与异常 -->
      <section v-if="warnings.length || (tab === 'search' && controller.searchResult?.source_statuses.length)" class="shrink-0 rounded-[8px] border border-[#ECEEF6] bg-white px-2.5 py-1.5 text-[10px] text-[#6B7088]">
        <div class="flex flex-wrap items-center gap-x-3 gap-y-0.5">
          <span v-for="status in controller.searchResult?.source_statuses ?? []" :key="status.source">
            {{ status.source_label }}：<strong :class="status.status === 'ok' ? 'text-[#16855A]' : status.status === 'empty' ? 'text-[#7A7F96]' : 'text-[#C53B3B]'">
              {{ status.status === "ok" ? `成功 ${status.result_count} 条` : status.status === "empty" ? "无结果" : "失败/不可用" }}
            </strong>
          </span>
          <button v-if="warnings.length > 1" type="button" class="text-[#6366F1]" @click="showAllWarnings = !showAllWarnings">{{ showAllWarnings ? "收起提示" : `展开 ${warnings.length} 条提示` }}</button>
        </div>
        <ul v-if="warnings.length" class="mt-0.5 list-disc space-y-0.5 pl-4" :class="showAllWarnings || warnings.length === 1 ? '' : 'hidden'">
          <li v-for="(warning, index) in warnings" :key="index" :class="warning.includes('失败') || warning.includes('未查询') ? 'text-[#B26A16]' : ''">{{ warning }}</li>
        </ul>
      </section>

      <!-- 左右分栏 -->
      <div class="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[14px] border border-[#E7E9F2] bg-white shadow-[0_2px_12px_rgba(35,36,70,0.04)]">
        <div class="flex shrink-0 items-center justify-between border-b border-[#ECEEF6] px-3 py-1.5 lg:hidden">
          <div class="flex gap-1 rounded-[7px] bg-[#F4F5FA] p-0.5 text-[11px]">
            <button type="button" class="rounded-[5px] px-2.5 py-1" :class="mobilePane === 'list' ? 'bg-white text-[#4F46E5]' : 'text-[#7A7F96]'" @click="mobilePane = 'list'">岗位列表</button>
            <button type="button" class="rounded-[5px] px-2.5 py-1" :class="mobilePane === 'detail' ? 'bg-white text-[#4F46E5]' : 'text-[#7A7F96]'" @click="mobilePane = 'detail'">岗位详情</button>
          </div>
          <span class="text-[10px] text-[#8A8EA4]">{{ filteredItems.length }} 个岗位</span>
        </div>

        <div class="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[2fr_3fr]">
          <div class="min-h-0 overflow-y-auto border-r border-[#ECEEF6]" :class="mobilePane === 'detail' ? 'hidden lg:block' : ''">
            <div class="flex items-center justify-between border-b border-[#ECEEF6] px-3 py-1.5">
              <span class="text-[11px] font-semibold text-[#242438]">岗位列表</span>
              <span class="text-[10px] text-[#8A8EA4]">{{ filteredItems.length }} 个结果</span>
            </div>
            <div v-if="!filteredItems.length" class="flex flex-col items-center justify-center px-6 py-12 text-center">
              <p class="text-[12px] font-medium text-[#5B6078]">{{ tab === 'search' ? '尚未搜索或当前条件下无岗位' : '暂无收藏岗位' }}</p>
              <p class="mt-1 text-[11px] text-[#9AA0B4]">{{ tab === 'search' ? '设置筛选条件后点击「搜索岗位」发起真实查询。' : '点击岗位卡片收藏图标即可保存可信岗位。' }}</p>
            </div>
            <button v-for="item in filteredItems" :key="jobIdentity(item)" type="button"
              class="block w-full border-b border-[#F0F1F7] px-3 py-2.5 text-left transition-colors"
              :class="selectedIdentity === jobIdentity(item) ? 'border-l-[3px] border-l-[#6366F1] bg-[#F6F7FF]' : 'hover:bg-[#FAFAFD]'"
              @click="selectItem(item)">
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0 flex-1">
                  <span class="block truncate text-[12px] font-semibold text-[#242438]">{{ item.job.title }}</span>
                  <p class="mt-0.5 truncate text-[10px] text-[#7A7F96]">{{ item.job.company }} · {{ item.job.cities.join("、") || "城市未提供" }}</p>
                </div>
                <span role="button" tabindex="0" class="shrink-0 rounded p-0.5 text-[#9398AD] hover:text-[#6366F1]"
                  :aria-label="favoriteSet.has(jobIdentity(item)) ? '取消收藏' : '收藏'"
                  @click.stop="handleToggleFavorite(item)" @keydown.enter.stop="handleToggleFavorite(item)">
                  <Bookmark :size="13" :fill="favoriteSet.has(jobIdentity(item)) ? 'currentColor' : 'none'" :class="favoriteSet.has(jobIdentity(item)) ? 'text-[#FFB020]' : ''" />
                </span>
              </div>
              <p class="mt-1 text-[11px] font-normal text-[#8A8EA4]">{{ item.job.description?.match(/薪资[:：]\s*([^\n]{1,40})/)?.[1]?.trim() || "薪资：来源未提供" }}</p>
              <div class="mt-1 flex flex-wrap gap-1">
                <span v-for="skill in item.skill_tags.slice(0, 3)" :key="skill" class="rounded-[5px] bg-[#F1F2F8] px-1.5 py-0.5 text-[10px] text-[#6B7088]">{{ skill }}</span>
              </div>
              <div class="mt-1.5 flex flex-wrap items-center justify-between gap-1 text-[10px] text-[#8A8EA4]">
                <span>{{ item.source_label }} · {{ item.origin === "manual_import" ? "手动导入" : item.snapshot_kind === "historical_snapshot" ? "历史快照" : "实时搜索" }}</span>
                <span class="rounded-full border px-1.5 py-0.5 font-medium" :class="MATCH_CATEGORY_META[item.match_category].className">{{ MATCH_CATEGORY_META[item.match_category].label }}</span>
              </div>
              <p v-if="!item.trusted" class="mt-1 text-[10px] text-[#B26A16]">{{ item.source_message || "缺少可信来源记录，请重新搜索或人工核验导入" }}</p>
            </button>
          </div>

          <div class="min-h-0 overflow-hidden" :class="mobilePane === 'list' ? 'hidden lg:block' : ''">
            <JobDetailPanel
              :item="selectedItem"
              :match="selectedMatch"
              :favorite="selectedItem ? favoriteSet.has(jobIdentity(selectedItem)) : false"
              :busy="handoffBusy"
              :is-mock="controller.isMock"
              @toggle-favorite="selectedItem && handleToggleFavorite(selectedItem)"
              @ai-analysis="handoffToAssistant('analysis')"
              @prepare-materials="handoffToAssistant('materials')"
            />
          </div>
        </div>
      </div>
    </div>

    <CityPickerDialog
      :open="showCityPicker"
      :selected="query.cities"
      :resume-cities="controller.activeResume?.target_cities ?? []"
      @close="showCityPicker = false"
      @confirm="(cities: string[]) => { query.cities = cities; showCityPicker = false; }"
    />
    <ManualImportDialog
      :open="showImportDialog"
      :controller="controller"
      @close="showImportDialog = false"
      @imported="async () => { await refreshFavorites(); await handleSearch(); showImportDialog = false; }"
    />
  </div>
</template>
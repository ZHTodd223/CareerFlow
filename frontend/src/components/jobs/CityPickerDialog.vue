<script setup lang="ts">
/** 独立城市选择弹窗：取消不改筛选、确认不自动搜索；全量地级行政区与直辖市。 */
import { computed, ref, watch } from "vue";
import { Search, X } from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { HOT_CITIES, PROVINCE_CITIES, TOTAL_CITY_COUNT } from "@/data/cities";

const props = defineProps<{
  open: boolean;
  selected: string[];
  resumeCities: string[];
}>();
const emit = defineEmits<{
  close: [];
  confirm: [cities: string[]];
}>();

const draft = ref<string[]>([]);
const keyword = ref("");
const activeProvince = ref(PROVINCE_CITIES[0].province);
const showAllSelected = ref(false);

watch(() => props.open, (open) => {
  if (open) {
    draft.value = [...props.selected];
    keyword.value = "";
    activeProvince.value = PROVINCE_CITIES[0].province;
    showAllSelected.value = false;
  }
});

const normalizedKeyword = computed(() => keyword.value.trim().toLowerCase());
const filteredProvinces = computed(() => {
  if (!normalizedKeyword.value) return PROVINCE_CITIES;
  return PROVINCE_CITIES.filter((entry) => (
    entry.province.toLowerCase().includes(normalizedKeyword.value)
    || entry.cities.some((city) => city.toLowerCase().includes(normalizedKeyword.value))
  ));
});

const visibleProvince = computed(() => {
  const exists = filteredProvinces.value.some((entry) => entry.province === activeProvince.value);
  return exists ? activeProvince.value : (filteredProvinces.value[0]?.province ?? "");
});

const currentCities = computed(() => {
  const entry = filteredProvinces.value.find((item) => item.province === visibleProvince.value);
  if (!entry) return [];
  if (!normalizedKeyword.value || entry.province.toLowerCase().includes(normalizedKeyword.value)) return entry.cities;
  return entry.cities.filter((city) => city.toLowerCase().includes(normalizedKeyword.value));
});

const selectedSet = computed(() => new Set(draft.value));
const visibleSelected = computed(() => showAllSelected.value ? draft.value : draft.value.slice(0, 12));

function toggleCity(city: string) {
  const next = new Set(draft.value);
  if (next.has(city)) next.delete(city);
  else next.add(city);
  draft.value = [...next];
}

function selectProvinceAll() {
  const next = new Set(draft.value);
  for (const city of currentCities.value) next.add(city);
  draft.value = [...next];
}

function clearProvince() {
  const remove = new Set(currentCities.value);
  draft.value = draft.value.filter((city) => !remove.has(city));
}

function useResumeCities() {
  const next = new Set(draft.value);
  for (const city of props.resumeCities) next.add(city);
  draft.value = [...next];
}

function close() {
  emit("close");
}

function confirm() {
  emit("confirm", [...draft.value]);
}
</script>

<template>
  <Dialog :open="open" @update:open="(value: boolean) => { if (!value) close(); }">
    <DialogContent class="!max-w-[920px] !max-h-[88vh] overflow-hidden !rounded-[16px]">
      <div class="flex items-center justify-between border-b border-[#ECEEF6] px-5 py-4">
        <div>
          <DialogTitle class="text-[16px] font-semibold text-[#242438]">选择城市</DialogTitle>
          <DialogDescription class="mt-1 text-[12px] text-[#7A7F96]">
            覆盖 {{ TOTAL_CITY_COUNT }} 个地级行政区、直辖市及港澳台城市；未选择表示不限城市。取消不修改原筛选，确认后也不会自动搜索。
          </DialogDescription>
        </div>
        <Button variant="ghost" size="sm" class="h-8 w-8 p-0" aria-label="关闭" @click="close">
          <X :size="16" />
        </Button>
      </div>

      <div class="px-5 pt-4">
        <div class="flex flex-wrap items-center gap-2">
          <div class="relative min-w-[220px] flex-1">
            <Search :size="14" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#9398AD]" />
            <Input v-model="keyword" placeholder="搜索城市或省份名称" class="!h-9 !pl-9 !text-[13px]" />
          </div>
          <Button
            v-if="resumeCities.length"
            variant="outline"
            size="sm"
            class="!h-9 !text-[12px]"
            @click="useResumeCities"
          >
            使用简历意向城市（{{ resumeCities.join("、") }}）
          </Button>
          <Button variant="ghost" size="sm" class="!h-9 !text-[12px]" @click="draft = []">清空全部</Button>
        </div>

        <div class="mt-3 flex flex-wrap items-center gap-1.5">
          <span class="mr-1 text-[12px] font-medium text-[#7A7F96]">热门</span>
          <button
            v-for="city in HOT_CITIES"
            :key="city"
            type="button"
            class="rounded-full border px-2.5 py-1 text-[12px] transition-colors"
            :class="selectedSet.has(city) ? 'border-[#6366F1] bg-[#EEF0FF] text-[#4F46E5]' : 'border-[#E7E9F2] bg-white text-[#5B6078] hover:border-[#C7CBEA]'"
            @click="toggleCity(city)"
          >{{ city }}</button>
        </div>
      </div>

      <div class="grid min-h-[300px] flex-1 grid-cols-1 gap-0 overflow-hidden px-5 py-4 md:grid-cols-[190px_1fr] md:gap-4">
        <div class="max-h-[210px] overflow-y-auto rounded-[10px] border border-[#ECEEF6] bg-[#FAFAFD] md:max-h-[300px]">
          <button
            v-for="entry in filteredProvinces"
            :key="entry.province"
            type="button"
            class="flex w-full items-center justify-between px-3 py-2 text-left text-[12px] transition-colors"
            :class="entry.province === visibleProvince ? 'bg-[#EEF0FF] font-medium text-[#4F46E5]' : 'text-[#5B6078] hover:bg-[#F1F2F8]'"
            @click="activeProvince = entry.province"
          >
            <span class="truncate">{{ entry.province }}</span>
            <span class="text-[11px] opacity-70">{{ entry.cities.length }}</span>
          </button>
          <p v-if="!filteredProvinces.length" class="px-3 py-4 text-center text-[12px] text-[#9AA0B4]">无匹配省份</p>
        </div>

        <div class="flex min-h-0 flex-col rounded-[10px] border border-[#ECEEF6]">
          <div class="flex items-center justify-between border-b border-[#ECEEF6] px-3 py-2">
            <span class="text-[12px] font-medium text-[#242438]">{{ visibleProvince || "无结果" }}</span>
            <div class="flex items-center gap-2 text-[11px]">
              <button type="button" class="text-[#6366F1] hover:underline" @click="selectProvinceAll">本省全选</button>
              <span class="text-[#CBD0E0]">|</span>
              <button type="button" class="text-[#7A7F96] hover:underline" @click="clearProvince">取消本省</button>
            </div>
          </div>
          <div class="grid max-h-[210px] grid-cols-2 gap-1 overflow-y-auto p-2 md:max-h-[300px] md:grid-cols-3">
            <button
              v-for="city in currentCities"
              :key="city"
              type="button"
              class="flex items-center gap-1.5 rounded-[8px] px-2 py-1.5 text-left text-[12px] transition-colors"
              :class="selectedSet.has(city) ? 'bg-[#EEF0FF] text-[#4F46E5]' : 'text-[#4F546B] hover:bg-[#F5F6FB]'"
              @click="toggleCity(city)"
            >
              <span
                class="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[4px] border text-[10px]"
                :class="selectedSet.has(city) ? 'border-[#6366F1] bg-[#6366F1] text-white' : 'border-[#C9CDE0]'"
              >{{ selectedSet.has(city) ? "✓" : "" }}</span>
              <span class="truncate">{{ city }}</span>
            </button>
            <p v-if="!currentCities.length" class="col-span-full py-6 text-center text-[12px] text-[#9AA0B4]">该省份下无匹配城市</p>
          </div>
        </div>
      </div>

      <div class="border-t border-[#ECEEF6] bg-[#FAFAFD] px-5 py-3">
        <div class="flex items-center justify-between text-[12px]">
          <span class="font-medium text-[#5B6078]">已选城市（{{ draft.length }}）<span v-if="!draft.length" class="font-normal text-[#9AA0B4]"> · 不限城市</span></span>
          <button v-if="draft.length > 12" type="button" class="text-[#6366F1] hover:underline" @click="showAllSelected = !showAllSelected">
            {{ showAllSelected ? "收起" : "展开全部" }}
          </button>
        </div>
        <div class="mt-2 flex max-h-[76px] flex-wrap gap-1.5 overflow-y-auto">
          <span
            v-for="city in visibleSelected"
            :key="city"
            class="inline-flex items-center gap-1 rounded-full border border-[#D9DDF4] bg-white px-2 py-0.5 text-[11px] text-[#4F46E5]"
          >
            {{ city }}
            <button type="button" class="text-[#8A8EA4] hover:text-[#242438]" :aria-label="`移除 ${city}`" @click="toggleCity(city)">×</button>
          </span>
          <span v-if="draft.length > 12 && !showAllSelected" class="self-center text-[11px] text-[#9398AD]">…另 {{ draft.length - 12 }} 个</span>
        </div>
        <div class="mt-3 flex justify-end gap-2">
          <Button variant="outline" size="sm" @click="close">取消</Button>
          <Button size="sm" @click="confirm">确认城市</Button>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>
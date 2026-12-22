<script setup lang="ts">
/** 右侧岗位详情：来源事实、匹配依据与原始描述；不编造证据与评分。 */
import { computed } from "vue";
import { Bookmark, ExternalLink, Sparkles, FileText } from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import {
  displaySalary,
  formatDate,
  formatDateTime,
  freshnessLabel,
  MATCH_CATEGORY_META,
  RECRUIT_TYPE_LABELS,
  snapshotKindLabel,
} from "@/lib/jobs";
import type { JobItem, JobMatchItem } from "@/types/jobs";

const props = defineProps<{
  item: JobItem | null;
  match: JobMatchItem | null;
  favorite: boolean;
  busy: boolean;
  isMock: boolean;
}>();
const emit = defineEmits<{
  "toggle-favorite": [];
  "ai-analysis": [];
  "prepare-materials": [];
}>();

const salary = computed(() => props.item ? displaySalary(props.item.job) : null);
const matchMeta = computed(() => props.item ? MATCH_CATEGORY_META[props.item.match_category] : null);
const sourceLink = computed(() => {
  const job = props.item?.job;
  return job?.detail_url || job?.source_url || null;
});
const sourceLinkLabel = computed(() => {
  const job = props.item?.job;
  return job?.detail_url ? "岗位详情页" : job?.source_url ? "原始来源链接" : "来源未提供链接";
});
const requirementText = computed(() => props.item?.job.requirements?.trim() || "来源未提供招聘要求");
const descriptionText = computed(() => props.item?.job.description?.trim() || "来源未提供岗位描述");
const hardCriteria = computed(() => props.match?.criteria ?? []);
const preferences = computed(() => props.match?.preference_mismatches ?? []);
const unknownGaps = computed(() => (props.match?.gaps ?? []).filter((gap) => gap.startsWith("[待确认]") || gap.startsWith("[数据时效]")));
const failGaps = computed(() => (props.match?.gaps ?? []).filter((gap) => gap.startsWith("[明确不符合]")));
</script>

<template>
  <section class="flex h-full flex-col overflow-hidden rounded-[14px] border border-[#E7E9F2] bg-white shadow-[0_2px_12px_rgba(35,36,70,0.04)]">
    <div v-if="!item" class="flex flex-1 flex-col items-center justify-center px-6 text-center">
      <div class="flex h-12 w-12 items-center justify-center rounded-[12px] bg-[#F1F2FB] text-[#6366F1]">
        <FileText :size="22" />
      </div>
      <p class="mt-3 text-[14px] font-medium text-[#242438]">选择左侧岗位查看完整详情</p>
      <p class="mt-1 text-[12px] text-[#8A8EA4]">真实来源、匹配依据与原始招聘要求将在此展示。</p>
    </div>

    <template v-else>
      <div class="border-b border-[#ECEEF6] px-5 py-4">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="rounded-[6px] bg-[#EEF0FF] px-2 py-0.5 text-[11px] font-medium text-[#4F46E5]">{{ item.source_label }}</span>
              <span class="rounded-[6px] border border-[#E7E9F2] px-2 py-0.5 text-[11px] text-[#7A7F96]">{{ snapshotKindLabel(item.snapshot_kind) }}</span>
              <span v-if="matchMeta" class="rounded-full border px-2 py-0.5 text-[11px] font-medium" :class="matchMeta.className">{{ matchMeta.label }}</span>
            </div>
            <h2 class="mt-2 text-[18px] font-semibold leading-snug text-[#242438]">{{ item.job.title }}</h2>
            <p class="mt-1 text-[13px] text-[#6B7088]">{{ item.job.company }} · {{ item.job.cities.join("、") || "城市未提供" }}</p>
          </div>
          <Button variant="outline" size="sm" :class="favorite ? 'border-[#F3D9B1] bg-[#FFF8EC] text-[#B26A16]' : ''" @click="emit('toggle-favorite')">
            <Bookmark :size="14" :fill="favorite ? 'currentColor' : 'none'" class="mr-1.5" />
            {{ favorite ? "已收藏" : "收藏" }}
          </Button>
        </div>
        <p class="mt-3 text-[17px] font-semibold text-[#4F46E5]">{{ salary ?? "来源未提供薪资" }}</p>
        <div class="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-[#8A8EA4]">
          <span v-for="type in item.job.recruit_types" :key="type" class="rounded-[6px] bg-[#F3F4FA] px-2 py-0.5">{{ RECRUIT_TYPE_LABELS[type] ?? type }}</span>
          <span v-for="label in item.job.recruit_labels" :key="label" class="rounded-[6px] bg-[#F3F4FA] px-2 py-0.5">{{ label }}</span>
          <span>发布：{{ formatDate(item.job.published_at) }}</span>
          <span>观测：{{ formatDateTime(item.job.observed_at) }}</span>
          <span>快照登记：{{ formatDateTime(item.recorded_at) }}</span>
          <span>时效：{{ freshnessLabel(item.job.freshness) }}</span>
        </div>
        <p v-if="item.source_message" class="mt-2 text-[11px] text-[#B26A16]">{{ item.source_message }}</p>
      </div>

      <div class="flex-1 space-y-5 overflow-y-auto px-5 py-4">
        <div class="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[#ECEEF6] bg-[#FAFAFD] px-3 py-2 text-[12px]">
          <span class="text-[#5B6078]">原始链接：<a v-if="sourceLink" :href="sourceLink" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 text-[#6366F1] hover:underline">{{ sourceLinkLabel }} <ExternalLink :size="12" /></a><span v-else class="text-[#9AA0B4]">{{ sourceLinkLabel }}</span></span>
          <span class="text-[#8A8EA4]">截止：{{ formatDate(item.job.deadline) }}<template v-if="item.job.validity_note"> · {{ item.job.validity_note }}</template></span>
        </div>

        <div>
          <h3 class="text-[13px] font-semibold text-[#242438]">简历匹配结论</h3>
          <p v-if="!match" class="mt-2 rounded-[10px] border border-dashed border-[#D8DCEC] px-3 py-3 text-[12px] text-[#8A8EA4]">
            尚未对该岗位执行批量规则匹配。点击上方「重新匹配」后查看逐项判断依据；规则匹配不调用大模型。
          </p>
          <template v-else>
            <div class="mt-2 rounded-[10px] border border-[#ECEEF6] bg-[#FAFAFD] p-3 text-[12px] text-[#5B6078]">
              <p>后端判定：<span class="font-medium text-[#242438]">{{ match.label }}</span> · {{ match.hard_pass ? "未发现明确硬性不符" : "存在明确硬性条件不符" }}</p>
              <p class="mt-1 text-[11px] text-[#8A8EA4]">规则匹配时间：{{ formatDateTime(match.matched_at) }} · 结果绑定当前简历版本与岗位快照</p>
            </div>

            <div v-if="hardCriteria.length" class="mt-3">
              <h4 class="text-[12px] font-medium text-[#5B6078]">硬性条件逐项判断</h4>
              <div class="mt-1.5 space-y-1.5">
                <div v-for="(criterion, index) in hardCriteria" :key="index" class="rounded-[8px] border border-[#ECEEF6] px-3 py-2 text-[12px]">
                  <div class="flex items-center justify-between gap-2">
                    <span class="font-medium text-[#242438]">{{ criterion.kind }}</span>
                    <span
                      class="rounded-full px-2 py-0.5 text-[11px]"
                      :class="criterion.verdict === 'fail' ? 'bg-[#FFF1F1] text-[#C53B3B]' : criterion.verdict === 'pass' ? 'bg-[#EDFBF4] text-[#16855A]' : 'bg-[#FFF8EC] text-[#B26A16]'"
                    >{{ criterion.verdict === "fail" ? "明确不符" : criterion.verdict === "pass" ? "满足" : "未知待确认" }}</span>
                  </div>
                  <p class="mt-1 text-[#5B6078]">{{ criterion.reason }}</p>
                  <p v-if="criterion.requirement" class="mt-0.5 text-[11px] text-[#8A8EA4]">岗位要求：{{ criterion.requirement }}<template v-if="criterion.candidate"> · 简历事实：{{ criterion.candidate }}</template></p>
                </div>
              </div>
            </div>

            <div v-if="preferences.length" class="mt-3">
              <h4 class="text-[12px] font-medium text-[#5B6078]">求职偏好差异（不判定为硬性不符）</h4>
              <ul class="mt-1.5 space-y-1 text-[12px] text-[#8C5A16]">
                <li v-for="(pref, index) in preferences" :key="index" class="rounded-[8px] bg-[#FFF8EC] px-3 py-2">
                  {{ pref.kind === "city" ? "意向城市" : "目标岗位" }}：简历偏好「{{ pref.preference }}」，岗位为「{{ pref.actual }}」
                </li>
              </ul>
            </div>

            <div v-if="failGaps.length || unknownGaps.length" class="mt-3">
              <h4 class="text-[12px] font-medium text-[#5B6078]">待补充与待核对事项</h4>
              <ul class="mt-1.5 list-disc space-y-1 pl-5 text-[12px] text-[#6B7088]">
                <li v-for="(gap, index) in [...failGaps, ...unknownGaps]" :key="index">{{ gap }}</li>
              </ul>
            </div>

            <div v-if="item.skill_tags.length" class="mt-3">
              <h4 class="text-[12px] font-medium text-[#5B6078]">原文技能关键词（逐字提取，不代表已具备或必会）</h4>
              <div class="mt-1.5 flex flex-wrap gap-1.5">
                <span v-for="tag in item.skill_tags" :key="tag" class="rounded-[6px] border border-[#E3E5F0] bg-white px-2 py-0.5 text-[11px] text-[#5B6078]">{{ tag }}</span>
              </div>
            </div>
          </template>
        </div>

        <div>
          <h3 class="text-[13px] font-semibold text-[#242438]">原始岗位描述</h3>
          <p class="mt-1.5 whitespace-pre-wrap text-[12px] leading-relaxed text-[#4F546B]">{{ descriptionText }}</p>
        </div>

        <div>
          <h3 class="text-[13px] font-semibold text-[#242438]">原始招聘要求</h3>
          <p class="mt-1.5 whitespace-pre-wrap text-[12px] leading-relaxed text-[#4F546B]">{{ requirementText }}</p>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2 border-t border-[#ECEEF6] bg-[#FAFAFD] px-5 py-3">
        <Button size="sm" :disabled="busy" class="!bg-[#6366F1] hover:!bg-[#5558E3]" @click="emit('ai-analysis')">
          <Sparkles :size="14" class="mr-1.5" />AI 深度分析
        </Button>
        <Button variant="outline" size="sm" :disabled="busy" @click="emit('prepare-materials')">准备投递材料</Button>
        <span class="ml-auto text-[11px] text-[#9AA0B4]">{{ isMock ? "Mock 合成岗位" : "跳转助手后需用户主动发送并授权" }}</span>
      </div>
    </template>
  </section>
</template>
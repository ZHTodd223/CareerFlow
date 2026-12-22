<script setup lang="ts">
/** 右侧岗位详情：压缩固定头部，突出匹配结论与逐项证据，所有枚举转中文用户文案。 */
import { computed } from "vue";
import { Bookmark, ExternalLink, Sparkles, FileText, ShieldAlert } from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import {
  CRITERION_KIND_LABELS,
  displayRecruitLabels,
  displaySalary,
  formatDate,
  formatDateTime,
  freshnessLabel,
  JOB_STATUS_LABELS,
  MATCH_CATEGORY_META,
  RECRUIT_TYPE_LABELS,
  snapshotKindLabel,
} from "@/lib/jobs";
import type { CriterionResult, JobItem, JobMatchItem } from "@/types/jobs";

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
const sourceLink = computed(() => props.item?.job.detail_url || props.item?.job.source_url || null);
const sourceLinkLabel = computed(() => props.item?.job.detail_url ? "岗位详情页" : "原始来源链接");
const requirementText = computed(() => props.item?.job.requirements?.trim() || "来源未提供招聘要求");
const descriptionText = computed(() => props.item?.job.description?.trim() || "来源未提供岗位描述");
const hardCriteria = computed(() => props.match?.criteria ?? []);
const preferences = computed(() => props.match?.preference_mismatches ?? []);
const unknownGaps = computed(() => (props.match?.gaps ?? []).filter((gap) => gap.startsWith("[待确认]") || gap.startsWith("[数据时效]")));
const failGaps = computed(() => (props.match?.gaps ?? []).filter((gap) => gap.startsWith("[明确不符合]")));
const riskFlags = computed(() => props.match?.risk_flags ?? props.item?.risk_flags ?? []);
const recruitLabels = computed(() => props.item ? displayRecruitLabels(props.item.job) : []);

/** 招聘类型的来源值是枚举，展示时译成用户文案；其余要求保留岗位原文。 */
function displayCriterionRequirement(criterion: CriterionResult): string {
  if (criterion.kind !== "recruit_type") return criterion.requirement;
  return criterion.requirement
    .split(/[、,，]/)
    .map((part) => RECRUIT_TYPE_LABELS[part.trim()] ?? part.trim())
    .filter(Boolean)
    .join("、");
}
</script>

<template>
  <section class="flex h-full flex-col overflow-hidden rounded-[14px] border border-[#E7E9F2] bg-white shadow-[0_2px_12px_rgba(35,36,70,0.04)]">
    <div v-if="!item" class="flex flex-1 flex-col items-center justify-center px-6 text-center">
      <div class="flex h-12 w-12 items-center justify-center rounded-[12px] bg-[#F1F2FB] text-[#6366F1]"><FileText :size="22" /></div>
      <p class="mt-3 text-[14px] font-medium text-[#242438]">选择左侧岗位查看完整详情</p>
      <p class="mt-1 text-[12px] text-[#8A8EA4]">真实来源、匹配依据与原始招聘要求将在此展示。</p>
    </div>

    <template v-else>
      <!-- 压缩固定头部 -->
      <div class="shrink-0 border-b border-[#ECEEF6] px-4 py-2.5">
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="rounded-[5px] bg-[#EEF0FF] px-1.5 py-0.5 text-[10px] font-medium text-[#4F46E5]">{{ item.source_label }}</span>
              <span class="rounded-[5px] border border-[#E7E9F2] px-1.5 py-0.5 text-[10px] text-[#7A7F96]">{{ snapshotKindLabel(item.snapshot_kind) }}</span>
              <span v-for="label in recruitLabels" :key="label" class="rounded-[5px] bg-[#F3F4FA] px-1.5 py-0.5 text-[10px] text-[#6B7088]">{{ label }}</span>
              <span v-if="matchMeta" class="rounded-full border px-2 py-0.5 text-[10px] font-medium" :class="matchMeta.className">{{ matchMeta.label }}</span>
            </div>
            <h2 class="mt-1 truncate text-[15px] font-semibold text-[#242438]">{{ item.job.title }}</h2>
            <div class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[#7A7F96]">
              <span>{{ item.job.company }} · {{ item.job.cities.join("、") || "城市未提供" }}</span>
              <span class="font-normal text-[#8A8EA4]">{{ salary ? `薪资：${salary}` : "薪资：来源未提供" }}</span>
            </div>
          </div>
          <div class="flex shrink-0 items-center gap-1.5">
            <Button variant="outline" size="sm" class="!h-7 !px-2 !text-[11px]" :class="favorite ? 'border-[#F3D9B1] bg-[#FFF8EC] text-[#B26A16]' : ''" @click="emit('toggle-favorite')">
              <Bookmark :size="12" :fill="favorite ? 'currentColor' : 'none'" class="mr-1" />{{ favorite ? "已收藏" : "收藏" }}
            </Button>
          </div>
        </div>
        <div class="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] text-[#8A8EA4]">
          <span>发布：{{ formatDate(item.job.published_at) }}</span>
          <span>观测：{{ formatDateTime(item.job.observed_at) }}</span>
          <span>{{ JOB_STATUS_LABELS[item.job.status] ?? item.job.status }} · {{ freshnessLabel(item.job.freshness) }}</span>
          <span v-if="sourceLink">原始链接：<a :href="sourceLink" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-0.5 text-[#6366F1] hover:underline">{{ sourceLinkLabel }} <ExternalLink :size="10" /></a></span>
          <span v-else>原始链接：来源未提供</span>
        </div>
        <p v-if="item.source_message" class="mt-1 text-[10px] text-[#B26A16]">{{ item.source_message }}</p>
        <div v-if="riskFlags.length" class="mt-1 flex flex-wrap gap-1">
          <span v-for="flag in riskFlags" :key="flag" class="inline-flex items-center gap-1 rounded-[5px] bg-[#FFF8EC] px-1.5 py-0.5 text-[10px] text-[#B26A16]"><ShieldAlert :size="10" />{{ flag }}</span>
        </div>
      </div>

      <!-- 正文阅读区 -->
      <div class="flex-1 space-y-3 overflow-y-auto px-4 py-3">
        <div>
          <div class="flex items-center justify-between">
            <h3 class="text-[12px] font-semibold text-[#242438]">简历匹配结论</h3>
            <span v-if="match" class="text-[10px] text-[#9AA0B4]">规则匹配 · 匹配时间 {{ formatDateTime(match.matched_at) }}</span>
          </div>
          <p v-if="!item.trusted" class="mt-1.5 rounded-[8px] border border-[#F3D9B1] bg-[#FFF8EC] px-2.5 py-2 text-[11px] text-[#B26A16]">{{ item.source_message }}</p>
          <p v-else-if="!match" class="mt-1.5 rounded-[8px] border border-dashed border-[#D8DCEC] px-2.5 py-2 text-[11px] text-[#8A8EA4]">尚未执行批量规则匹配；点击上方「重新匹配」查看逐项依据（不调用大模型）。</p>
          <template v-else>
            <div class="mt-1.5 rounded-[8px] border border-[#ECEEF6] bg-[#FAFAFD] px-2.5 py-1.5 text-[11px] text-[#5B6078]">
              <p>{{ match.label }} · {{ match.hard_pass ? "未发现明确硬性不符" : "存在明确硬性条件不符" }} · 偏好符合 {{ match.preference_alignment }} / 2 项 · 原文技能依据 {{ match.skill_evidence_count }} 项</p>
              <p v-if="match.classification_note" class="mt-0.5 text-[10px] text-[#8A8EA4]">{{ match.classification_note }}</p>
            </div>

            <div v-if="hardCriteria.length" class="mt-2">
              <h4 class="text-[11px] font-medium text-[#5B6078]">硬性条件逐项判断</h4>
              <div class="mt-1 space-y-1">
                <div v-for="(criterion, index) in hardCriteria" :key="index" class="rounded-[7px] border border-[#ECEEF6] px-2.5 py-1.5 text-[11px]">
                  <div class="flex items-center justify-between gap-2">
                    <span class="font-medium text-[#242438]">{{ CRITERION_KIND_LABELS[criterion.kind] ?? criterion.kind }}</span>
                    <span class="rounded-full px-1.5 py-0.5 text-[10px]"
                      :class="criterion.verdict === 'fail' ? 'bg-[#FFF1F1] text-[#C53B3B]' : criterion.verdict === 'pass' ? 'bg-[#EDFBF4] text-[#16855A]' : 'bg-[#FFF8EC] text-[#B26A16]'"
                    >{{ criterion.verdict === "fail" ? "明确不符" : criterion.verdict === "pass" ? "满足" : "信息不足，待核实" }}</span>
                  </div>
                  <p class="mt-0.5 text-[#5B6078]">{{ criterion.reason }}</p>
                  <p v-if="criterion.requirement" class="mt-0.5 text-[10px] text-[#8A8EA4]">岗位要求：{{ displayCriterionRequirement(criterion) }}<template v-if="criterion.candidate"> · 简历事实：{{ criterion.candidate }}</template></p>
                </div>
              </div>
            </div>

            <div v-if="preferences.length" class="mt-2">
              <h4 class="text-[11px] font-medium text-[#5B6078]">求职偏好差异（不判定为硬性不符）</h4>
              <ul class="mt-1 space-y-1 text-[11px] text-[#8C5A16]">
                <li v-for="(pref, index) in preferences" :key="index" class="rounded-[7px] bg-[#FFF8EC] px-2.5 py-1.5">
                  {{ pref.kind === "city" ? "意向城市" : "目标岗位" }}：简历偏好「{{ pref.preference }}」，岗位为「{{ pref.actual }}」
                </li>
              </ul>
            </div>

            <div v-if="failGaps.length || unknownGaps.length" class="mt-2">
              <h4 class="text-[11px] font-medium text-[#5B6078]">待补充与待核对事项</h4>
              <ul class="mt-1 list-disc space-y-0.5 pl-4 text-[11px] text-[#6B7088]">
                <li v-for="(gap, index) in [...failGaps, ...unknownGaps]" :key="index">{{ gap }}</li>
              </ul>
            </div>

            <div v-if="item.skill_tags.length" class="mt-2">
              <h4 class="text-[11px] font-medium text-[#5B6078]">原文技能关键词（逐字提取，不代表已具备或必会）</h4>
              <div class="mt-1 flex flex-wrap gap-1">
                <span v-for="tag in item.skill_tags" :key="tag" class="rounded-[5px] border border-[#E3E5F0] bg-white px-1.5 py-0.5 text-[10px] text-[#5B6078]">{{ tag }}</span>
              </div>
            </div>
          </template>
        </div>

        <div>
          <h3 class="text-[12px] font-semibold text-[#242438]">原始岗位描述</h3>
          <p class="mt-1 whitespace-pre-wrap text-[11px] leading-relaxed text-[#4F546B]">{{ descriptionText }}</p>
        </div>

        <div>
          <h3 class="text-[12px] font-semibold text-[#242438]">原始招聘要求</h3>
          <p class="mt-1 whitespace-pre-wrap text-[11px] leading-relaxed text-[#4F546B]">{{ requirementText }}</p>
        </div>
      </div>

      <div class="flex shrink-0 flex-wrap items-center gap-2 border-t border-[#ECEEF6] bg-[#FAFAFD] px-4 py-2">
        <Button size="sm" class="!h-8 !bg-[#6366F1] !text-[11px] hover:!bg-[#5558E3]" :disabled="busy || !item.trusted" @click="emit('ai-analysis')">
          <Sparkles :size="12" class="mr-1" />AI 深度分析
        </Button>
        <Button variant="outline" size="sm" class="!h-8 !text-[11px]" :disabled="busy || !item.trusted" @click="emit('prepare-materials')">准备投递材料</Button>
        <span class="ml-auto text-[10px] text-[#9AA0B4]">{{ isMock ? "Mock 合成岗位" : "跳转助手后需用户主动发送并授权" }}</span>
      </div>
    </template>
  </section>
</template>
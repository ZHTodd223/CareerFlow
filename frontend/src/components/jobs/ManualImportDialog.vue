<script setup lang="ts">
/** 手动导入：同一弹窗内「录入原文 → 核验确认」两步，固定底部操作，授权提取与返回修改。 */
import { computed, ref, watch } from "vue";
import { ArrowLeft, ArrowRight, X } from "lucide-vue-next";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { JobExplorationController, JobItem, ManualDraftPayload, ManualImportRecord } from "@/types/jobs";

const props = defineProps<{
  open: boolean;
  controller: JobExplorationController;
}>();
const emit = defineEmits<{
  close: [];
  imported: [item: JobItem];
}>();

const step = ref<1 | 2>(1);
const rawText = ref("");
const title = ref("");
const company = ref("");
const origin = ref("");
const sourceUrl = ref("");
const record = ref<ManualImportRecord | null>(null);
const draft = ref<ManualDraftPayload | null>(null);
const citiesText = ref("");
const consentToModel = ref(false);
const acknowledged = ref(false);
const busy = ref(false);

watch(() => props.open, (open) => {
  if (open) reset();
});

function reset() {
  step.value = 1;
  rawText.value = "";
  title.value = "";
  company.value = "";
  origin.value = "";
  sourceUrl.value = "";
  record.value = null;
  draft.value = null;
  citiesText.value = "";
  consentToModel.value = false;
  acknowledged.value = false;
  busy.value = false;
  props.controller.clearFeedback();
}

function parseCityList(text: string): string[] {
  return text.split(/[、,，\s]+/).map((s) => s.trim()).filter(Boolean);
}

function toDraftPayload(): ManualDraftPayload {
  const base = draft.value;
  return {
    title: title.value.trim() || base?.title || "",
    company: company.value.trim() || base?.company || "",
    cities: parseCityList(citiesText.value),
    recruit_types: base?.recruit_types ?? [],
    recruit_labels: base?.recruit_labels ?? [],
    description: base?.description ?? null,
    requirements: base?.requirements ?? null,
    degree_min: base?.degree_min ?? null,
    grad_year: base?.grad_year ?? null,
    published_at: base?.published_at ?? null,
    deadline: base?.deadline ?? null,
    validity_note: base?.validity_note ?? null,
    source_url: sourceUrl.value.trim() || base?.source_url || null,
    origin: origin.value.trim() || base?.origin || "手动导入",
    evidence: base?.evidence ?? {},
    evidence_fields: base?.evidence_fields ?? [],
  };
}

function applyRecord(next: ManualImportRecord | null) {
  if (!next) return;
  record.value = next;
  draft.value = { ...next.draft };
  if (!title.value) title.value = next.draft.title;
  if (!company.value) company.value = next.draft.company;
  if (!origin.value) origin.value = next.draft.origin ?? "";
  if (!sourceUrl.value) sourceUrl.value = next.draft.source_url ?? "";
  citiesText.value = next.draft.cities.join("、");
  acknowledged.value = false;
  consentToModel.value = false;
}

async function nextStep() {
  busy.value = true;
  const next = await props.controller.prepareImport({
    raw_text: rawText.value,
    title: title.value.trim(),
    company: company.value.trim(),
    origin: origin.value.trim(),
    source_url: sourceUrl.value.trim(),
  });
  busy.value = false;
  if (next) {
    applyRecord(next);
    step.value = 2;
  }
}

async function saveLocalDraft() {
  if (!record.value) return;
  busy.value = true;
  const next = await props.controller.saveLocalDraft(
    record.value.record_id,
    toDraftPayload(),
    record.value.revision,
  );
  busy.value = false;
  applyRecord(next);
}

async function extractWithConsent() {
  if (!record.value || !consentToModel.value) return;
  busy.value = true;
  const next = await props.controller.extractImport(
    record.value.record_id,
    true,
    record.value.revision,
  );
  busy.value = false;
  applyRecord(next);
}

async function confirm() {
  if (!record.value || !acknowledged.value) return;
  busy.value = true;
  const next = await props.controller.confirmImport({
    record_id: record.value.record_id,
    draft: toDraftPayload(),
    title: title.value.trim(),
    company: company.value.trim(),
    origin: origin.value.trim(),
    source_url: sourceUrl.value.trim() || null,
    acknowledged: true,
    expected_revision: record.value.revision,
  });
  busy.value = false;
  applyRecord(next);
  if (next?.confirmed_item) emit("imported", next.confirmed_item);
}

const canConfirm = computed(() => Boolean(
  record.value && draft.value && acknowledged.value &&
  (title.value.trim() || draft.value.title) && (company.value.trim() || draft.value.company),
));

function close() {
  emit("close");
}
</script>

<template>
  <Dialog :open="open" @update:open="(value: boolean) => { if (!value) close(); }">
    <DialogContent class="!flex !max-h-[88vh] !max-w-[760px] !flex-col !overflow-hidden !p-0">
      <div class="flex shrink-0 items-center justify-between border-b border-[#ECEEF6] px-5 py-3.5">
        <div>
          <DialogTitle class="text-[15px] font-semibold text-[#242438]">手动导入招聘信息 · {{ step === 1 ? "1/2 录入原文" : "2/2 核验确认" }}</DialogTitle>
          <DialogDescription class="mt-0.5 text-[11px] text-[#7A7F96]">粘贴 JD → 人工核验 → 确认导入；仅明确勾选授权后才调用模型，导入结果标为「手动导入」。</DialogDescription>
        </div>
        <Button variant="ghost" size="sm" class="h-7 w-7 p-0" aria-label="关闭" @click="close"><X :size="15" /></Button>
      </div>

      <div class="flex-1 space-y-3 overflow-y-auto px-5 py-4">
        <p v-if="controller.error" class="rounded-[8px] border border-[#F3C7C7] bg-[#FFF1F1] px-3 py-2 text-[12px] text-[#C53B3B]" role="alert">
          {{ controller.error }}
        </p>
        <p v-if="controller.notice" class="rounded-[8px] border border-[#BDE8D4] bg-[#EDFBF4] px-3 py-2 text-[12px] text-[#16855A]">
          {{ controller.notice }}
        </p>
        <template v-if="step === 1">
          <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label class="text-[12px] text-[#5B6078]">岗位名称<Input v-model="title" placeholder="选填，例如：Java 后端实习生" class="!mt-1 !h-9 !text-[12px]" /></label>
            <label class="text-[12px] text-[#5B6078]">公司<Input v-model="company" placeholder="选填，例如：星河科技" class="!mt-1 !h-9 !text-[12px]" /></label>
            <label class="text-[12px] text-[#5B6078]">招聘来源名称<Input v-model="origin" placeholder="选填，例如：官网" class="!mt-1 !h-9 !text-[12px]" /></label>
            <label class="text-[12px] text-[#5B6078]">原始招聘链接<Input v-model="sourceUrl" placeholder="选填，https://..." class="!mt-1 !h-9 !text-[12px]" /></label>
          </div>
          <label class="block text-[12px] text-[#5B6078]">招聘原文（JD，最多 30000 字）
            <textarea
              v-model="rawText"
              rows="8"
              placeholder="粘贴完整招聘信息；打开弹窗与粘贴文本都不会调用模型。"
              class="mt-1 w-full rounded-[10px] border border-[#E3E5F0] bg-white p-3 text-[12px] text-[#242438] outline-none focus:border-[#6366F1]"
            />
          </label>
        </template>

        <template v-else-if="record && draft">
          <div class="rounded-[10px] border border-[#E3E5F0] bg-[#FAFAFD] p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-[12px] font-medium text-[#242438]">原文证据与草稿生成方式</span>
              <div class="flex flex-wrap gap-1.5">
                <Button variant="outline" size="sm" class="!h-7 !text-[11px]" :disabled="busy" @click="saveLocalDraft">人工填写草稿</Button>
                <Button variant="outline" size="sm" class="!h-7 !text-[11px]" :disabled="busy || !consentToModel" @click="extractWithConsent">AI 提取（需授权）</Button>
              </div>
            </div>
            <label class="mt-2 flex items-start gap-2 text-[11px] text-[#5B6078]">
              <input v-model="consentToModel" type="checkbox" class="mt-0.5 accent-[#6366F1]" />
              <span>我同意将 JD 文本发送给外部模型做结构化提取（仅在点击「AI 提取」后调用一次）</span>
            </label>
            <p v-if="record.used_model" class="mt-1.5 text-[10px] text-[#4F46E5]">已使用一次经授权的模型提取；全部字段仍需人工核验。</p>
          </div>

          <div v-if="record.issues.length" class="rounded-[10px] border border-[#F3D9B1] bg-[#FFF9EE] p-2.5 text-[11px] text-[#8C5A16]">
            <p class="font-medium">证据提示（{{ record.issues.length }}）</p>
            <ul class="mt-1 list-disc pl-4">
              <li v-for="(issue, index) in record.issues.slice(0, 6)" :key="index">{{ issue.field }}：{{ issue.message }}</li>
            </ul>
          </div>

          <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label class="text-[12px] text-[#5B6078]">岗位名称<Input v-model="title" class="!mt-1 !h-9 !text-[12px]" /></label>
            <label class="text-[12px] text-[#5B6078]">公司<Input v-model="company" class="!mt-1 !h-9 !text-[12px]" /></label>
            <label class="text-[12px] text-[#5B6078]">城市（顿号或逗号分隔）<Input v-model="citiesText" placeholder="杭州、上海" class="!mt-1 !h-9 !text-[12px]" /></label>
            <label class="text-[12px] text-[#5B6078]">学历要求<Input :model-value="draft.degree_min ?? ''" placeholder="仅填写来源明确标注" class="!mt-1 !h-9 !text-[12px]" @update:model-value="draft.degree_min = ($event as string) || null" /></label>
          </div>
          <label class="block text-[12px] text-[#5B6078]">岗位描述原文
            <textarea v-model="draft.description" rows="3" class="mt-1 w-full rounded-[10px] border border-[#E3E5F0] p-2 text-[12px]" />
          </label>
          <label class="block text-[12px] text-[#5B6078]">任职要求原文
            <textarea v-model="draft.requirements" rows="3" class="mt-1 w-full rounded-[10px] border border-[#E3E5F0] p-2 text-[12px]" />
          </label>

          <label class="flex items-start gap-2 rounded-[10px] border border-[#E3E5F0] bg-white p-2.5 text-[11px] text-[#5B6078]">
            <input v-model="acknowledged" type="checkbox" class="mt-0.5 accent-[#6366F1]" />
            <span>我已人工核验 JD 原文、字段与提示，确认导入为独立手动岗位（不冒充实时招聘数据）</span>
          </label>
          <p v-if="record.confirmed_item" class="text-[11px] text-[#16855A]">已确认导入：{{ record.confirmed_item.job.title }} · {{ record.confirmed_item.job.company }}</p>
        </template>
      </div>

      <!-- 固定底部操作 -->
      <div class="flex shrink-0 items-center justify-between gap-2 border-t border-[#ECEEF6] bg-[#FAFAFD] px-5 py-3">
        <Button v-if="step === 2" variant="outline" size="sm" class="!h-8 !text-[12px]" @click="step = 1"><ArrowLeft :size="13" class="mr-1" />返回修改原文</Button>
        <span v-else class="text-[11px] text-[#9AA0B4]">本地生成草稿，不会自动调用模型</span>
        <div class="flex gap-2">
          <Button variant="outline" size="sm" class="!h-8 !text-[12px]" @click="close">取消</Button>
          <Button v-if="step === 1" size="sm" class="!h-8 !text-[12px]" :disabled="busy || !rawText.trim()" @click="nextStep">下一步：核验草稿<ArrowRight :size="13" class="ml-1" /></Button>
          <Button v-else size="sm" class="!h-8 !text-[12px]" :disabled="busy || !canConfirm" @click="confirm">确认导入</Button>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { CheckCheck, CircleAlert, FileCheck2, LoaderCircle, RefreshCw, Search, UserRound } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { APPLICATION_STATUS_META, APPLICATION_STATUS_ORDER, formatDateTimeCn, formatRecordDate } from '@/lib/applications'
import { formatResumeVersion, sameIdSet } from '@/lib/review'
import type { ApplicationStatus } from '@/types/applications'
import type { ReviewApplicationOption, ReviewPreparation, ReviewResumeSummary } from '@/types/review'

const props = defineProps<{
  applications: ReviewApplicationOption[]
  modelValue: string[]
  activeResume: ReviewResumeSummary | null
  preparation: ReviewPreparation | null
  preparationLoading: boolean
  preparationError: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: string[]]
  'retry-prepare': []
}>()

const keyword = ref('')
const statusFilter = ref<'all' | ApplicationStatus>('all')
const evidenceOnly = ref(false)

const selectedSet = computed(() => new Set(props.modelValue))
const filtered = computed(() => {
  const needle = keyword.value.trim().toLowerCase()
  return props.applications.filter((item) => {
    if (statusFilter.value !== 'all' && item.status !== statusFilter.value) return false
    if (evidenceOnly.value && !item.has_usable_evidence) return false
    if (!needle) return true
    const haystack = `${item.job_title} ${item.company} ${item.cities.join(' ')}`.toLowerCase()
    return haystack.includes(needle)
  })
})
const allFilteredSelected = computed(
  () => filtered.value.length > 0 && filtered.value.every((item) => selectedSet.value.has(item.application_id)),
)
const preparationFresh = computed(
  () => Boolean(props.preparation) && sameIdSet(props.preparation!.application_ids, props.modelValue),
)

function toggle(applicationId: string): void {
  if (selectedSet.value.has(applicationId)) {
    emit('update:modelValue', props.modelValue.filter((id) => id !== applicationId))
  } else {
    emit('update:modelValue', [...props.modelValue, applicationId])
  }
}

function selectFiltered(): void {
  const next = [...props.modelValue]
  for (const item of filtered.value) {
    if (!selectedSet.value.has(item.application_id)) next.push(item.application_id)
  }
  emit('update:modelValue', next)
}

function clearSelection(): void {
  emit('update:modelValue', [])
}
</script>

<template>
  <div class="selection-panel" data-testid="review-selection-panel">
    <div class="resume-strip" :class="{ 'is-empty': !activeResume }">
      <span class="resume-icon"><FileCheck2 v-if="activeResume" :size="17" /><CircleAlert v-else :size="17" /></span>
      <div v-if="activeResume" class="resume-copy">
        <div class="resume-line">
          <strong>当前已确认简历 {{ formatResumeVersion(activeResume) }}</strong>
          <span class="resume-file">{{ activeResume.filename || '已确认简历' }}</span>
        </div>
        <p>确认于 {{ formatDateTimeCn(activeResume.confirmed_at) }} · 技能 {{ activeResume.skill_count }} 项 · 项目 {{ activeResume.project_count }} 项</p>
        <p class="resume-hint">本次复盘只使用当前已确认简历；它不是历史投递时的简历快照，历史投递的确认时间会在结果中逐条说明。</p>
      </div>
      <div v-else class="resume-copy">
        <div class="resume-line"><strong>当前没有已确认简历</strong></div>
        <p>仍可基于所选投递记录、反馈与状态历史复盘；不会发送任何简历字段。</p>
        <p class="resume-hint"><RouterLink to="/resume" class="resume-link">前往“我的简历”确认当前版本 →</RouterLink></p>
      </div>
    </div>

    <div class="selection-head">
      <div>
        <h3 class="selection-title">选择本次复盘涉及的投递记录</h3>
        <p class="selection-sub" data-testid="review-selection-scope">可选复盘记录来自服务端已读取的全部投递（达到读取上限时会明确提示），不随上方统计时间范围筛选；可搜索、按状态筛选，未选中的投递不会发送给模型。</p>
      </div>
      <span class="selected-count" data-testid="review-selection-count">已选择 {{ modelValue.length }} 条</span>
    </div>

    <div class="selection-controls">
      <div class="search-box">
        <Search :size="13" class="search-icon" />
        <Input v-model="keyword" placeholder="搜索岗位、企业或城市" class="!h-8 !pl-8 !text-[11.5px]" aria-label="搜索投递记录" data-testid="review-selection-search" />
      </div>
      <select v-model="statusFilter" class="status-select" aria-label="按当前状态筛选">
        <option value="all">全部当前状态</option>
        <option v-for="status in APPLICATION_STATUS_ORDER" :key="status" :value="status">
          {{ APPLICATION_STATUS_META[status].label }}
        </option>
      </select>
      <label class="evidence-toggle">
        <input v-model="evidenceOnly" type="checkbox" />
        <span>仅看有可分析素材</span>
      </label>
      <div class="selection-actions">
        <Button
          variant="outline"
          size="sm"
          class="!h-8 !text-[11px]"
          :disabled="!filtered.length || allFilteredSelected"
          data-testid="review-select-all"
          @click="selectFiltered"
        >
          <CheckCheck :size="13" /> 全选当前筛选（{{ filtered.length }}）
        </Button>
        <Button
          variant="outline"
          size="sm"
          class="!h-8 !text-[11px]"
          :disabled="!modelValue.length"
          data-testid="review-clear-selection"
          @click="clearSelection"
        >
          取消选择
        </Button>
      </div>
    </div>

    <div v-if="!applications.length" class="selection-empty">
      <UserRound :size="18" />
      <span>还没有投递记录。请先在「投递管理」创建投递，再回来复盘。</span>
    </div>
    <div v-else-if="!filtered.length" class="selection-empty">
      <span>没有符合当前搜索/筛选条件的投递记录。</span>
    </div>
    <div v-else class="application-list" role="group" aria-label="可选择的投递记录" data-testid="review-application-list">
      <label
        v-for="item in filtered"
        :key="item.application_id"
        class="application-row"
        :class="{ 'is-selected': selectedSet.has(item.application_id) }"
        :data-testid="`review-application-${item.application_id}`"
      >
        <input
          type="checkbox"
          :checked="selectedSet.has(item.application_id)"
          :aria-label="`选择 ${item.company} ${item.job_title}`"
          @change="toggle(item.application_id)"
        />
        <span class="application-main">
          <span class="application-line">
            <strong>{{ item.company }} · {{ item.job_title }}</strong>
            <span class="application-status" :class="APPLICATION_STATUS_META[item.status].badgeClass">
              {{ APPLICATION_STATUS_META[item.status].label }}
            </span>
          </span>
          <span class="application-meta">
            创建 {{ formatRecordDate(item.created_at) }} · 反馈 {{ item.feedback_count }} 条 · 状态历史 {{ item.status_event_count }} 条
            <template v-if="item.cities.length"> · {{ item.cities.join('、') }}</template>
          </span>
          <span class="application-evidence" :class="{ 'is-usable': item.has_usable_evidence }">
            <template v-if="item.has_usable_evidence">有可分析的真实反馈 / 个人总结 / 备注</template>
            <template v-else>暂无可用素材：只有系统流程记录或无记录，单独选择会提示数据不足</template>
          </span>
        </span>
      </label>
    </div>

    <div v-if="preparationLoading" class="prep-state" role="status" data-testid="review-preparation-loading">
      <LoaderCircle :size="14" class="spin" /> 正在核对所选记录、反馈、状态历史与当前已确认简历…
    </div>
    <div v-else-if="preparationError" class="prep-error" role="alert" data-testid="review-preparation-error">
      <CircleAlert :size="14" />
      <span>{{ preparationError }}</span>
      <button type="button" class="retry-link" @click="emit('retry-prepare')"><RefreshCw :size="11" /> 重试</button>
    </div>
    <template v-else-if="preparation && preparationFresh">
      <div v-if="preparation.insufficient_data" class="prep-insufficient" role="status" data-testid="review-insufficient-state">
        <CircleAlert :size="15" />
        <div>
          <strong>数据不足，已禁止生成复盘（不会调用模型）</strong>
          <p>{{ preparation.insufficient_reason }}</p>
        </div>
      </div>
      <div v-else class="prep-ready" role="status">
        <span>本次授权将发送：</span>
        <strong>{{ preparation.application_count }} 条投递</strong>
        <span>· {{ preparation.feedback_count }} 条反馈 · {{ preparation.status_history_count }} 条状态历史</span>
        <span v-if="preparation.note_count">· {{ preparation.note_count }} 条备注</span>
        <span>· 当前已确认简历 {{ formatResumeVersion(preparation.active_resume) }}</span>
      </div>
    </template>
    <p v-else-if="!modelValue.length" class="selection-foot-hint">
      请至少选择一条投递记录。没有真实反馈时不要编造原因；可以只在右侧记录你自己的总结。
    </p>
  </div>
</template>

<style scoped>
.selection-panel { display: grid; gap: 10px; }
.resume-strip { display: flex; align-items: flex-start; gap: 9px; border: 1px solid #e3e6f8; border-radius: 10px; background: #f8f9ff; padding: 10px 11px; }
.resume-strip.is-empty { border-color: #efe0c5; background: #fffaf1; }
.resume-icon { display: flex; width: 32px; height: 32px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 9px; background: #eef0ff; color: #6366f1; }
.resume-strip.is-empty .resume-icon { background: #fff1d8; color: #a77520; }
.resume-copy { display: grid; min-width: 0; gap: 2px; }
.resume-line { display: flex; flex-wrap: wrap; align-items: baseline; gap: 5px 8px; }
.resume-line strong { color: #333758; font-size: 12px; font-weight: 600; }
.resume-file { color: #8589a0; font-size: 10px; overflow-wrap: anywhere; }
.resume-copy p { margin: 0; color: #6b7090; font-size: 10.5px; line-height: 1.65; }
.resume-copy .resume-hint { color: #868aa6; font-size: 10px; }
.resume-link { color: #5558c9; text-decoration: none; }
.resume-link:hover { text-decoration: underline; }
.selection-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.selection-title { margin: 0; color: #30344f; font-size: 12.5px; font-weight: 600; }
.selection-sub { margin: 2px 0 0; color: #8589a0; font-size: 10.5px; line-height: 1.65; }
.selected-count { flex: 0 0 auto; border-radius: 999px; background: #eef0ff; padding: 3px 10px; color: #4f46e5; font-size: 11px; font-weight: 600; line-height: 1.5; }
.selection-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.search-box { position: relative; min-width: 190px; flex: 1 1 220px; }
.search-icon { position: absolute; left: 10px; top: 50%; z-index: 1; transform: translateY(-50%); color: #9398ad; }
.status-select { height: 32px; border: 1px solid #dfe2ee; border-radius: 9px; background: #ffffff; padding: 0 8px; color: #4f546b; font-family: inherit; font-size: 11px; outline: none; }
.status-select:focus { border-color: #aeb3f7; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.12); }
.evidence-toggle { display: inline-flex; align-items: center; gap: 5px; color: #6b7088; font-size: 10.5px; cursor: pointer; white-space: nowrap; }
.evidence-toggle input { width: 13px; height: 13px; accent-color: #6366f1; }
.selection-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-left: auto; }
.application-list { display: grid; max-height: 316px; gap: 6px; overflow-y: auto; padding-right: 2px; scrollbar-width: thin; scrollbar-color: #dfe2ee transparent; }
.application-row { display: flex; align-items: flex-start; gap: 9px; border: 1px solid #e9ebf4; border-radius: 10px; background: #ffffff; padding: 8px 10px; cursor: pointer; transition: border-color 150ms ease, background-color 150ms ease; }
.application-row:hover { border-color: #cdd1f0; background: #fbfbff; }
.application-row.is-selected { border-color: #b7bbf5; background: #f7f8ff; }
.application-row > input { width: 15px; height: 15px; flex: 0 0 auto; margin: 2px 0 0; accent-color: #6366f1; }
.application-main { display: grid; min-width: 0; gap: 2px; }
.application-line { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 7px; }
.application-line strong { color: #363a57; font-size: 11.5px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.application-status { display: inline-flex; border: 1px solid; border-radius: 999px; padding: 0 6px; font-size: 9.5px; font-weight: 500; line-height: 1.65; white-space: nowrap; }
.application-meta { color: #8488a0; font-size: 10px; line-height: 1.6; }
.application-evidence { color: #a0742a; font-size: 9.5px; line-height: 1.55; }
.application-evidence.is-usable { color: #2a7a55; }
.selection-empty { display: flex; align-items: center; justify-content: center; gap: 7px; min-height: 78px; border: 1px dashed #dfe2ee; border-radius: 10px; color: #8589a0; font-size: 11px; text-align: center; }
.prep-state { display: flex; align-items: center; gap: 7px; border-radius: 8px; background: #f7f8fc; padding: 8px 10px; color: #73778e; font-size: 10.5px; line-height: 1.6; }
.spin { animation: review-selection-spin 850ms linear infinite; }
@keyframes review-selection-spin { to { transform: rotate(360deg); } }
.prep-error { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 6px; border: 1px solid #f0cdcb; border-radius: 8px; background: #fff5f4; padding: 8px 10px; color: #a74646; font-size: 10.5px; line-height: 1.65; }
.retry-link { display: inline-flex; align-items: center; gap: 3px; border: 0; background: transparent; padding: 0; color: #6366f1; font-size: 10.5px; text-decoration: underline; }
.prep-insufficient { display: flex; align-items: flex-start; gap: 8px; border: 1px solid #efdfc0; border-radius: 9px; background: #fffaf1; padding: 9px 11px; color: #7b5c2e; font-size: 10.5px; line-height: 1.7; }
.prep-insufficient strong { display: block; font-size: 11px; font-weight: 600; }
.prep-insufficient p { margin: 2px 0 0; }
.prep-ready { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 6px; border: 1px solid #d4dcf5; border-radius: 8px; background: #f6f8ff; padding: 8px 10px; color: #62678d; font-size: 10.5px; line-height: 1.6; }
.prep-ready strong { color: #4a4f9f; font-weight: 600; }
.selection-foot-hint { margin: 0; color: #8589a0; font-size: 10.5px; line-height: 1.65; }
@media (max-width: 639px) {
  .application-list { max-height: 280px; }
  .selection-actions { width: 100%; margin-left: 0; }
  .selection-actions :deep(button) { flex: 1 1 auto; }
}
</style>

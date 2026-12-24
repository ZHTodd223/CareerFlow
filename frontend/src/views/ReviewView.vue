<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowRight,
  Award,
  Briefcase,
  CheckCircle2,
  CircleAlert,
  FileText,
  LoaderCircle,
  MessageSquarePlus,
  MessageSquareText,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  X,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import ReviewConsentDialog from '@/components/review/ReviewConsentDialog.vue'
import ReviewFeedbackDialog from '@/components/review/ReviewFeedbackDialog.vue'
import ReviewResultPanel from '@/components/review/ReviewResultPanel.vue'
import ReviewSelectionPanel from '@/components/review/ReviewSelectionPanel.vue'
import { setPendingAssistantPrompt } from '@/composables/useAssistantHandoff'
import { setPendingJobSearchPrefill } from '@/composables/useJobSearchPrefill'
import { useReviewWorkspace } from '@/composables/useReviewWorkspace'
import { REVIEW_MODE_LABEL } from '@/config/reviewMode'
import {
  APPLICATION_STATUS_META,
  APPLICATION_STATUS_ORDER,
  formatDateTimeCn,
} from '@/lib/applications'
import { RECRUIT_TYPE_LABELS } from '@/lib/jobs'
import {
  buildAssistantPlanPrompt,
  REVIEW_FEEDBACK_SOURCE_BADGE,
  REVIEW_FEEDBACK_SOURCE_LABELS,
  REVIEW_RANGE_OPTIONS,
  reviewScopeKey,
  sameIdSet,
} from '@/lib/review'
import type {
  FeedbackCreatePayload,
  ReviewFeedbackItem,
  ReviewPreparation,
  ReviewRange,
  SearchSuggestion,
} from '@/types/review'

const router = useRouter()
const controller = useReviewWorkspace()
const activeRange = ref<ReviewRange>('7d')
const selectedIds = ref<string[]>([])
const consentOpen = ref(false)
const consentPreparation = ref<ReviewPreparation | null>(null)
const consentError = ref('')
const feedbackDialogOpen = ref(false)
const feedbackInitialApplicationId = ref<string | null>(null)
const showAllFeedbacks = ref(false)

const stats = computed(() => controller.overview?.statistics ?? null)
const applications = computed(() => controller.overview?.applications ?? [])
const feedbackList = computed(() => controller.overview?.feedbacks ?? [])
const visibleFeedbacks = computed(() =>
  showAllFeedbacks.value ? feedbackList.value : feedbackList.value.slice(0, 5),
)
const hasMoreFeedbacks = computed(() => feedbackList.value.length > 5)

const rangeDetail = computed(() => {
  const current = controller.overview
  if (!current) return ''
  const end = formatDateTimeCn(current.range_end)
  if (current.range_start) return `${formatDateTimeCn(current.range_start)} 至 ${end}`
  return `全部已创建记录（截至 ${end}）`
})

const statusRows = computed(() => {
  const current = controller.overview
  const total = current?.statistics.application_count ?? 0
  const counts = current?.statistics.status_counts ?? {}
  return APPLICATION_STATUS_ORDER.map((status) => {
    const count = counts[status] ?? 0
    return {
      status,
      label: APPLICATION_STATUS_META[status].label,
      dotClass: APPLICATION_STATUS_META[status].dotClass,
      count,
      width: total > 0 ? Math.round((count / total) * 1000) / 10 : 0,
      percent: total > 0 ? Math.round((count / total) * 100) : 0,
    }
  })
})

const selectedFreshPreparation = computed<ReviewPreparation | null>(() => {
  const prep = controller.preparation
  if (!prep || !sameIdSet(prep.application_ids, selectedIds.value)) return null
  return prep
})
const canOpenConsent = computed(
  () =>
    selectedIds.value.length > 0 &&
    !controller.preparationLoading &&
    !controller.generating &&
    Boolean(selectedFreshPreparation.value) &&
    !selectedFreshPreparation.value?.insufficient_data,
)

const visibleResult = computed(() => {
  const result = controller.reviewResult
  if (!result) return null
  if (reviewScopeKey(result.review.application_ids) !== reviewScopeKey(selectedIds.value)) return null
  return result
})
const analysis = computed(() => visibleResult.value?.review.analysis ?? null)
const searchSuggestions = computed(() => analysis.value?.search_suggestions ?? [])
const assistantActions = computed(() => {
  const value = analysis.value
  if (!value) return []
  if (value.resume_advice.length) {
    return value.resume_advice.map((advice, index) => ({
      key: `advice-${index}`,
      adviceIndex: index as number | undefined,
      title: advice.advice,
      detail: advice.reason || '根据本次复盘生成一份可执行的提升计划',
    }))
  }
  if (value.hypotheses.length) {
    return [
      {
        key: 'hypothesis-0',
        adviceIndex: undefined as number | undefined,
        title: value.hypotheses[0].statement,
        detail: `验证方式：${value.hypotheses[0].how_to_verify}`,
      },
    ]
  }
  return []
})
const hasActionableItems = computed(
  () => searchSuggestions.value.length > 0 || assistantActions.value.length > 0,
)

function feedbackTimeLabel(item: ReviewFeedbackItem): string {
  const occurred = formatDateTimeCn(item.occurred_at)
  const created = formatDateTimeCn(item.created_at)
  return occurred === created ? `记录于 ${occurred}` : `发生/记录于 ${occurred} · 保存于 ${created}`
}

function suggestionSummary(suggestion: SearchSuggestion): string {
  const parts: string[] = []
  if (suggestion.keyword) parts.push(`关键词「${suggestion.keyword}」`)
  if (suggestion.cities.length) parts.push(`城市：${suggestion.cities.join('、')}`)
  if (suggestion.recruit_types.length) {
    parts.push(suggestion.recruit_types.map((type) => RECRUIT_TYPE_LABELS[type] ?? type).join('、'))
  }
  return parts.join(' · ') || '无可用搜索条件'
}

async function changeRange(range: ReviewRange): Promise<void> {
  if (range === activeRange.value && controller.overview) return
  activeRange.value = range
  showAllFeedbacks.value = false
  controller.clearFeedback()
  const ok = await controller.loadOverview(range)
  if (ok && selectedIds.value.length) await controller.prepareReview(selectedIds.value)
}

async function refreshOverview(): Promise<void> {
  controller.clearFeedback()
  const ok = await controller.loadOverview(activeRange.value)
  if (ok && selectedIds.value.length) await controller.prepareReview(selectedIds.value)
}

async function retryPrepare(): Promise<void> {
  if (!selectedIds.value.length) return
  await controller.prepareReview(selectedIds.value)
}

function openFeedbackDialog(applicationId?: string): void {
  controller.error = ''
  controller.errorCode = ''
  feedbackInitialApplicationId.value =
    applicationId ?? selectedIds.value[0] ?? applications.value[0]?.application_id ?? null
  feedbackDialogOpen.value = true
}

function handleFeedbackDialogOpen(open: boolean): void {
  if (!open && controller.submittingFeedback) return
  feedbackDialogOpen.value = open
  if (!open) {
    controller.error = ''
    controller.errorCode = ''
  }
}

async function handleFeedbackSubmit(payload: FeedbackCreatePayload): Promise<void> {
  const ok = await controller.recordFeedback(payload)
  if (!ok) return
  feedbackDialogOpen.value = false
  controller.clearReviewResult()
  const loaded = await controller.loadOverview(activeRange.value)
  if (loaded && selectedIds.value.length) await controller.prepareReview(selectedIds.value)
}

function openConsent(): void {
  const prep = selectedFreshPreparation.value
  if (!prep || prep.insufficient_data || controller.generating) return
  controller.error = ''
  controller.errorCode = ''
  consentError.value = ''
  consentPreparation.value = prep
  consentOpen.value = true
}

function handleConsentDialogOpen(open: boolean): void {
  if (!open && controller.generating) return
  consentOpen.value = open
  if (!open) {
    consentPreparation.value = null
    consentError.value = ''
  }
}

async function confirmConsent(): Promise<void> {
  const prep = consentPreparation.value
  if (!prep || controller.generating) return
  consentError.value = ''
  const response = await controller.generateReview([...prep.application_ids], prep.consent_digest)
  if (response) {
    consentOpen.value = false
    consentPreparation.value = null
    return
  }
  if (controller.errorCode === 'review_input_changed') {
    consentOpen.value = false
    consentPreparation.value = null
    controller.clearReviewResult()
    controller.error = ''
    controller.errorCode = ''
    controller.notice = '授权后所选记录或当前已确认简历已变化，已刷新数据范围；请重新核对并授权。'
    await controller.loadOverview(activeRange.value)
    await controller.prepareReview(selectedIds.value)
    return
  }
  consentError.value = controller.error || '生成复盘失败，请稍后重试。'
}

function applySearchSuggestion(suggestion: SearchSuggestion): void {
  const result = visibleResult.value
  if (!result || !result.is_current) return
  const accepted = setPendingJobSearchPrefill({
    keyword: suggestion.keyword,
    cities: suggestion.cities,
    recruit_types: suggestion.recruit_types,
    suggestion_id: suggestion.suggestion_id,
    rationale: suggestion.rationale,
  })
  if (!accepted) {
    controller.error = '这条搜索建议没有可预填的条件，未执行跳转。'
    return
  }
  void router.push({ name: 'jobs' })
}

function askAssistant(adviceIndex?: number): void {
  const result = visibleResult.value
  if (!result || !result.is_current) return
  const prompt = buildAssistantPlanPrompt(result, adviceIndex)
  if (!prompt) {
    controller.error = '当前复盘结果没有可用于预填的提升建议。'
    return
  }
  setPendingAssistantPrompt(prompt)
  void router.push({ name: 'assistant' })
}

watch(selectedIds, async (ids) => {
  consentOpen.value = false
  consentPreparation.value = null
  consentError.value = ''
  controller.error = ''
  controller.errorCode = ''
  controller.clearReviewResult()
  controller.clearPreparation()
  if (ids.length) await controller.prepareReview(ids)
}, { deep: true })

watch(
  () => controller.preparation?.consent_digest ?? '',
  (digest) => {
    const result = controller.reviewResult
    const prep = controller.preparation
    if (!result || !digest || !prep || !sameIdSet(prep.application_ids, selectedIds.value)) return
    if (prep.consent_digest === result.consent_digest) return
    controller.clearReviewResult()
    controller.notice = '所选记录或当前已确认简历已变化，旧复盘结果已失效，请重新授权生成。'
  },
)

onMounted(() => {
  void changeRange('7d')
})
</script>

<template>
  <main class="review-page" data-testid="review-page">
    <div v-if="controller.isMock" class="mock-mode-banner" role="status" data-testid="review-mock-banner">
      <span class="mock-pill">{{ REVIEW_MODE_LABEL }}</span>
      <span>当前使用合成数据，所有操作仅保存在本页面内存，不代表任何真实经历；不调用模型或请求真实业务接口。</span>
    </div>

    <header class="review-hero">
      <div>
        <h1 class="review-hero__title">每一次经历，都有价值。</h1>
        <p class="review-hero__subtitle">从求职记录中发现问题，让下一次尝试更有方向。</p>
      </div>
      <div class="hero-meta">
        <span class="hero-pill"><ShieldCheck :size="12" /> 事实、推测与证据分开</span>
        <span class="hero-pill"><FileText :size="12" /> 复盘只读，不自动改动记录</span>
      </div>
    </header>

    <div v-if="controller.error || controller.notice" class="feedback-stack">
      <div v-if="controller.error" class="feedback-banner is-error" role="alert" data-testid="review-error-banner">
        <CircleAlert :size="15" /><span>{{ controller.error }}</span>
        <button type="button" aria-label="关闭错误提示" @click="controller.error = ''; controller.errorCode = ''"><X :size="13" /></button>
      </div>
      <div v-if="controller.notice" class="feedback-banner is-success" role="status" data-testid="review-notice-banner">
        <CheckCircle2 :size="15" /><span>{{ controller.notice }}</span>
        <button type="button" aria-label="关闭成功提示" @click="controller.notice = ''"><X :size="13" /></button>
      </div>
    </div>

    <section class="overview-section" aria-labelledby="review-overview-title">
      <div class="section-head">
        <div>
          <span class="eyebrow">01 · DATA OVERVIEW</span>
          <h2 id="review-overview-title" class="section-heading">求职数据概览</h2>
        </div>
        <div class="range-tabs" role="group" aria-label="统计时间范围（仅影响统计与当前阶段分布）">
          <button
            v-for="option in REVIEW_RANGE_OPTIONS"
            :key="option.value"
            type="button"
            class="range-tab"
            :class="{ 'is-active': activeRange === option.value }"
            :aria-pressed="activeRange === option.value"
            :data-testid="`review-range-${option.value}`"
            @click="changeRange(option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </div>
      <div class="scope-line">
        <p class="scope-note" data-testid="review-scope-note">
          按<strong>投递创建时间</strong>统计（{{ activeRange === '7d' ? '最近 7 天' : activeRange === '30d' ? '最近 30 天' : '全部记录' }}<template v-if="rangeDetail"> · {{ rangeDetail }}</template>）
        </p>
        <details class="scope-details" data-testid="review-all-scope-note">
          <summary>统计口径</summary>
          <p>时间范围仅影响上方统计卡与当前阶段分布；状态分布是当前状态，不是历史转化率。下方反馈与可选复盘记录不受时间范围限制，达到读取上限时会提示。</p>
        </details>
      </div>

      <div class="stat-grid" aria-label="求职数据统计">
        <article class="stat-card surface-card" data-testid="review-stat-total">
          <span class="stat-icon is-brand"><Send :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">累计投递记录</span>
            <strong class="stat-value" data-testid="review-stat-total-value">{{ stats ? stats.application_count : '—' }}</strong>
            <span class="stat-sub">{{ controller.overviewError ? '暂不可用' : controller.overviewLoading || !stats ? '加载中…' : '所选范围内创建' }}</span>
          </div>
        </article>
        <article class="stat-card surface-card" data-testid="review-stat-interviewing">
          <span class="stat-icon is-indigo"><Briefcase :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">面试中</span>
            <strong class="stat-value" data-testid="review-stat-interviewing-value">{{ stats ? stats.interviewing_count : '—' }}</strong>
            <span class="stat-sub">{{ controller.overviewError ? '暂不可用' : '当前状态' }}</span>
          </div>
        </article>
        <article class="stat-card surface-card" data-testid="review-stat-offered">
          <span class="stat-icon is-amber"><Award :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">已获 Offer</span>
            <strong class="stat-value" data-testid="review-stat-offered-value">{{ stats ? stats.offered_count : '—' }}</strong>
            <span class="stat-sub">{{ controller.overviewError ? '暂不可用' : '当前状态' }}</span>
          </div>
        </article>
        <article class="stat-card surface-card" data-testid="review-stat-feedback">
          <span class="stat-icon is-rose"><MessageSquareText :size="17" /></span>
          <div class="stat-copy">
            <span class="stat-label">招聘方反馈</span>
            <strong class="stat-value" data-testid="review-stat-feedback-value">{{ stats ? stats.recruiter_feedback_count : '—' }}</strong>
            <span class="stat-sub">{{ controller.overviewError ? '暂不可用' : `另有其他来源 ${stats ? stats.feedback_count - stats.recruiter_feedback_count : '—'} 条` }}</span>
          </div>
        </article>
      </div>

      <div v-if="controller.overviewError" class="overview-error surface-card" role="alert" data-testid="review-overview-error">
        <CircleAlert :size="18" />
        <div class="overview-error__copy">
          <strong>概览数据暂不可用</strong>
          <p>{{ controller.overviewError }}</p>
        </div>
        <Button variant="outline" size="sm" :disabled="controller.overviewLoading" @click="refreshOverview">
          <RefreshCw :size="13" /> 重试
        </Button>
      </div>
      <ul v-if="controller.overview?.warnings.length" class="overview-warnings">
        <li v-for="warning in controller.overview.warnings" :key="warning"><TriangleAlert :size="12" /> {{ warning }}</li>
      </ul>
    </section>

    <section aria-labelledby="review-distribution-title" class="review-section">
      <div class="section-head">
        <div>
          <span class="eyebrow">02 · STAGES &amp; FEEDBACK</span>
          <h2 id="review-distribution-title" class="section-heading">求职阶段分布与反馈记录</h2>
        </div>
        <p class="section-side-note">当前状态分布 ≠ 历史转化率</p>
      </div>
      <div class="two-col">
        <article class="surface-card chart-card" data-testid="review-status-chart">
          <div class="card-head">
            <div>
              <h3 class="card-title">当前求职阶段分布</h3>
              <p class="card-sub">所选统计范围内 · 当前状态</p>
            </div>
            <span class="card-tag">当前状态</span>
          </div>
          <div v-if="!controller.overview && controller.overviewLoading" class="card-loading"><LoaderCircle :size="16" class="spin" /> 正在加载阶段分布…</div>
          <div v-else-if="!controller.overview" class="card-empty">阶段分布暂不可用</div>
          <template v-else>
            <div v-if="!controller.overview.statistics.application_count" class="card-empty">所选统计范围内暂无投递记录。</div>
            <ul v-else class="status-bars">
              <li v-for="row in statusRows" :key="row.status" class="status-row" :data-testid="`review-status-${row.status}`">
                <span class="status-name"><i class="status-dot" :class="row.dotClass" />{{ row.label }}</span>
                <span class="bar-track" aria-hidden="true"><span class="bar-fill" :class="row.dotClass" :style="{ width: `${row.width}%` }" /></span>
                <span class="status-count"><strong>{{ row.count }}</strong><small>占 {{ row.percent }}%</small></span>
              </li>
            </ul>
            <p class="chart-note">仅展示当前状态的数量，不代表历史转化率。</p>
          </template>
        </article>

        <article class="surface-card feedback-card" data-testid="review-feedback-panel">
          <div class="card-head">
            <div>
              <h3 class="card-title">反馈与经验记录 <span class="card-count">{{ controller.overview?.feedbacks_truncated ? '最近' : '全部' }} {{ feedbackList.length }} 条</span></h3>
              <p class="card-sub" data-testid="review-feedback-scope">{{ controller.overview?.feedbacks_truncated ? '最近已加载的反馈' : '全部投递的反馈' }} · 不受时间范围影响</p>
            </div>
            <Button
              size="sm"
              class="!h-8 !text-[11px] !bg-[#6366F1] hover:!bg-[#5558E3]"
              :disabled="!applications.length || controller.submittingFeedback"
              data-testid="review-feedback-add"
              @click="openFeedbackDialog()"
            >
              <MessageSquarePlus :size="13" /> 新增反馈
            </Button>
          </div>
          <p class="feedback-note">反馈仅作复盘素材，不改变投递状态或状态历史。</p>
          <div v-if="!controller.overview && controller.overviewLoading" class="card-loading"><LoaderCircle :size="16" class="spin" /> 正在加载反馈记录…</div>
          <div v-else-if="!controller.overview" class="card-empty">反馈记录暂不可用</div>
          <div v-else-if="!feedbackList.length" class="feedback-empty" data-testid="review-feedback-empty">
            <MessageSquareText :size="22" />
            <p>还没有反馈记录。</p>
            <span>真实反馈能让复盘更有依据；没有真实反馈时可以不填。</span>
          </div>
          <template v-else>
            <ul class="feedback-list" data-testid="review-feedback-list">
              <li v-for="item in visibleFeedbacks" :key="item.feedback_id" class="feedback-item" data-testid="review-feedback-item">
                <div class="feedback-meta">
                  <span class="feedback-source" :class="REVIEW_FEEDBACK_SOURCE_BADGE[item.source]">
                    {{ REVIEW_FEEDBACK_SOURCE_LABELS[item.source] }}
                  </span>
                  <span class="feedback-job">{{ item.company }} · {{ item.job_title }}</span>
                  <span class="feedback-app-status">{{ APPLICATION_STATUS_META[item.application_status].label }}</span>
                </div>
                <p class="feedback-content">{{ item.content }}</p>
                <div class="feedback-foot">
                  <span>{{ feedbackTimeLabel(item) }}</span>
                  <span v-if="item.related_status">关联状态：{{ APPLICATION_STATUS_META[item.related_status].label }}</span>
                </div>
              </li>
            </ul>
            <button v-if="hasMoreFeedbacks" type="button" class="show-more" @click="showAllFeedbacks = !showAllFeedbacks">
              {{ showAllFeedbacks ? '收起记录' : `显示${controller.overview?.feedbacks_truncated ? '已加载' : '全部'} ${feedbackList.length} 条` }}
            </button>
          </template>
        </article>
      </div>
    </section>

    <section class="surface-card ai-card" aria-labelledby="review-ai-title" data-testid="review-ai-card">
      <div class="section-head ai-head">
        <div class="ai-title-wrap">
          <span class="ai-icon"><Sparkles :size="17" /></span>
          <div>
            <span class="eyebrow">03 · AI REVIEW</span>
            <h2 id="review-ai-title" class="section-heading">AI 求职复盘</h2>
          </div>
        </div>
        <p class="ai-head-note">明确授权后生成 · 事实、推测与证据分开呈现</p>
      </div>

      <template v-if="controller.overview">
        <ReviewSelectionPanel
          :applications="applications"
          :model-value="selectedIds"
          :active-resume="controller.overview.active_resume"
          :preparation="selectedFreshPreparation"
          :preparation-loading="controller.preparationLoading"
          :preparation-error="controller.preparationError"
          @update:model-value="selectedIds = $event"
          @retry-prepare="retryPrepare"
        />
        <div class="ai-generate-row">
          <div class="ai-generate-copy">
            <template v-if="!selectedIds.length">先选择要分析的投递记录。</template>
            <template v-else-if="controller.preparationLoading">正在核对所选记录与当前简历…</template>
            <template v-else-if="controller.preparationError">数据范围核对失败，请重试后再授权。</template>
            <template v-else-if="selectedFreshPreparation?.insufficient_data">数据不足，无法生成复盘。</template>
            <template v-else-if="selectedFreshPreparation">已选择 {{ selectedIds.length }} 条记录；点击后需在弹窗中明确授权。</template>
            <template v-else>正在准备本次数据范围…</template>
          </div>
          <Button
            size="sm"
            class="!h-9 !text-[11.5px] !bg-[#6366F1] hover:!bg-[#5558E3]"
            :disabled="!canOpenConsent || controller.generating"
            data-testid="review-open-consent"
            @click="openConsent"
          >
            <LoaderCircle v-if="controller.generating" :size="14" class="spin" />
            <ShieldCheck v-else :size="14" />
            {{ controller.generating ? '正在生成复盘…' : '明确授权并生成复盘' }}
          </Button>
        </div>
        <div v-if="controller.generating" class="generating-state" role="status" data-testid="review-generating">
          <LoaderCircle :size="16" class="spin" />
          <div>
            <strong>模型请求进行中…</strong>
            <p>完成前不会重复调用模型；期间修改选择会丢弃旧结果。</p>
          </div>
        </div>
        <div v-if="visibleResult" class="result-wrap">
          <ReviewResultPanel :response="visibleResult" />
        </div>
        <div v-else-if="!controller.generating" class="ai-empty-hint">
          <Sparkles :size="15" />
          生成后在这里查看复盘摘要、发现、推测、建议与证据。
        </div>
      </template>
      <div v-else-if="controller.overviewLoading" class="card-loading"><LoaderCircle :size="16" class="spin" /> 正在加载复盘所需数据…</div>
      <div v-else class="card-empty">概览数据暂不可用，无法读取投递记录与当前已确认简历。</div>
    </section>

    <section class="surface-card actions-card" aria-labelledby="review-actions-title" data-testid="review-actions">
      <div class="section-head">
        <div>
          <span class="eyebrow">04 · NEXT ACTIONS</span>
          <h2 id="review-actions-title" class="section-heading">下一步行动</h2>
        </div>
        <p class="actions-safety">仅来自本次复盘结果，不自动执行任何操作</p>
      </div>
      <template v-if="visibleResult && analysis">
        <div v-if="!visibleResult.is_current" class="actions-stale">
          <TriangleAlert :size="15" /> 当前结果已过期，不能应用其中的建议；请重新选择并明确授权生成。
        </div>
        <template v-else>
          <div v-if="!hasActionableItems" class="actions-empty">本次复盘没有可执行的建议；可补充真实反馈后重新生成。</div>
          <div v-if="searchSuggestions.length" class="action-group">
            <h3 class="action-title">应用岗位搜索建议</h3>
            <p class="action-hint">只预填到岗位探索，不自动搜索，也不写长期偏好。</p>
            <div class="action-list">
              <article v-for="(suggestion, index) in searchSuggestions" :key="suggestion.suggestion_id || index" class="action-item">
                <div class="action-item__copy">
                  <strong>{{ suggestionSummary(suggestion) }}</strong>
                  <span v-if="suggestion.rationale">{{ suggestion.rationale }}</span>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  class="!h-8 !text-[11px]"
                  :data-testid="`review-apply-search-${index}`"
                  @click="applySearchSuggestion(suggestion)"
                >
                  <Search :size="13" /> 填入岗位探索 <ArrowRight :size="12" />
                </Button>
              </article>
            </div>
          </div>
          <div v-if="assistantActions.length" class="action-group">
            <h3 class="action-title">让 AI 助手协助制定提升计划</h3>
            <p class="action-hint">只预填提示词到 AI 助手，由你检查后手动发送，不自动授权。</p>
            <div class="action-list">
              <article v-for="action in assistantActions" :key="action.key" class="action-item">
                <div class="action-item__copy">
                  <strong>{{ action.title }}</strong>
                  <span>{{ action.detail }}</span>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  class="!h-8 !text-[11px]"
                  :data-testid="`review-ask-assistant-${action.key}`"
                  @click="askAssistant(action.adviceIndex)"
                >
                  <Sparkles :size="13" /> 让 AI 助手协助制定提升计划
                </Button>
              </article>
            </div>
          </div>
        </template>
      </template>
      <div v-else class="actions-empty">完成一次 AI 复盘后，这里会列出可执行动作。</div>
    </section>

    <ReviewFeedbackDialog
      v-if="feedbackDialogOpen"
      :open="true"
      :applications="applications"
      :initial-application-id="feedbackInitialApplicationId"
      :busy="controller.submittingFeedback"
      :error="controller.error"
      :is-mock="controller.isMock"
      @update:open="handleFeedbackDialogOpen"
      @submit="handleFeedbackSubmit"
    />
    <ReviewConsentDialog
      v-if="consentOpen && consentPreparation"
      :open="true"
      :preparation="consentPreparation"
      :busy="controller.generating"
      :error="consentError"
      :is-mock="controller.isMock"
      @update:open="handleConsentDialogOpen"
      @confirm="confirmConsent"
    />
  </main>
</template>

<style scoped>
.review-page { display: grid; width: 100%; max-width: 1500px; margin: 0 auto; align-content: start; gap: 14px; padding: 16px 26px 48px; }
.mock-mode-banner { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; border: 1px solid #d9d1fb; border-radius: 10px; background: #f5f2ff; padding: 8px 11px; color: #61578e; font-size: 11px; line-height: 1.65; }
.mock-pill { flex: 0 0 auto; border-radius: 999px; background: #6366f1; padding: 2px 7px; color: #ffffff; font-size: 9.5px; font-weight: 600; }
.review-hero { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 10px 18px; padding: 4px 2px 2px; }
.review-hero__title { margin: 0; color: #242438; font-size: clamp(24px, 2.2vw, 30px); font-weight: 650; line-height: 1.25; letter-spacing: -0.025em; }
.review-hero__subtitle { margin: 5px 0 0; color: #6b7088; font-size: 12.5px; line-height: 1.65; }
.hero-meta { display: flex; flex-wrap: wrap; gap: 6px; }
.hero-pill { display: inline-flex; align-items: center; gap: 4px; border-radius: 999px; background: #eef0f7; padding: 3px 9px; color: #6a6f89; font-size: 10px; line-height: 1.6; }
.feedback-stack { display: grid; gap: 7px; }
.feedback-banner { display: flex; align-items: flex-start; gap: 8px; border: 1px solid #e7e9f2; border-radius: 9px; padding: 8px 11px; font-size: 11.5px; line-height: 1.65; }
.feedback-banner span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.feedback-banner button { display: inline-flex; width: 22px; height: 22px; flex: 0 0 auto; align-items: center; justify-content: center; border: 0; border-radius: 5px; background: transparent; color: inherit; opacity: 0.7; }
.feedback-banner button:hover { background: rgba(0, 0, 0, 0.05); opacity: 1; }
.feedback-banner.is-error { border-color: #f0cdcb; background: #fff5f4; color: #a74646; }
.feedback-banner.is-success { border-color: #cae8d8; background: #f1fbf5; color: #22784d; }
.section-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 9px 16px; }
.eyebrow { display: block; color: #8b8fa8; font-size: 9.5px; font-weight: 600; line-height: 1.5; letter-spacing: 0.08em; }
.section-heading { margin: 1px 0 0; color: #242438; font-size: 16px; font-weight: 600; line-height: 1.4; letter-spacing: -0.015em; }
.range-tabs { display: inline-flex; flex: 0 0 auto; align-items: center; gap: 2px; border: 1px solid #e2e5f0; border-radius: 9px; background: #ffffff; padding: 2px; }
.range-tab { height: 28px; border: 0; border-radius: 7px; background: transparent; padding: 0 11px; color: #71758e; font-family: inherit; font-size: 11px; font-weight: 500; white-space: nowrap; transition: background-color 150ms ease, color 150ms ease; }
.range-tab:hover { color: #4f46e5; }
.range-tab.is-active { background: #eef0ff; color: #4f46e5; font-weight: 600; }
.range-tab:focus-visible { outline: 2px solid rgba(99, 102, 241, 0.4); outline-offset: 1px; }
.scope-line { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; margin-top: 6px; }
.scope-note { margin: 0; color: #7f839a; font-size: 10.5px; line-height: 1.7; }
.scope-note strong { color: #5a5f80; font-weight: 600; }
.scope-details { color: #8a8ea4; font-size: 10px; line-height: 1.7; }
.scope-details summary { cursor: pointer; color: #6366f1; font-size: 10px; list-style: none; }
.scope-details summary::-webkit-details-marker { display: none; }
.scope-details summary::before { content: 'ⓘ '; }
.scope-details p { margin: 3px 0 0; max-width: 720px; }
.stat-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 10px; }
.stat-card { display: flex; align-items: center; gap: 10px; min-width: 0; padding: 13px 14px; }
.stat-icon { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; }
.stat-icon.is-brand { background: #eef0ff; color: #6366f1; }
.stat-icon.is-indigo { background: #e9eaff; color: #5558d6; }
.stat-icon.is-amber { background: #fff2df; color: #b47720; }
.stat-icon.is-rose { background: #fff0ef; color: #b45353; }
.stat-copy { display: grid; min-width: 0; gap: 1px; }
.stat-label { color: #73778e; font-size: 10.5px; line-height: 1.45; }
.stat-value { color: #242438; font-size: 25px; font-weight: 600; line-height: 1.2; letter-spacing: -0.02em; }
.stat-sub { overflow: hidden; color: #8a8ea4; font-size: 9.5px; line-height: 1.55; text-overflow: ellipsis; white-space: nowrap; }
.overview-error { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 10px; margin-top: 10px; border-color: #f0cdcb; background: #fff7f6; padding: 12px 14px; color: #a74646; }
.overview-error__copy { min-width: 0; flex: 1 1 260px; }
.overview-error__copy strong { font-size: 12px; font-weight: 600; }
.overview-error__copy p { margin: 2px 0 0; font-size: 11px; line-height: 1.65; overflow-wrap: anywhere; }
.overview-error__copy .overview-error__hint { color: #9b6d6d; font-size: 10px; }
.overview-warnings { display: grid; gap: 3px; margin: 7px 0 0; padding: 0; list-style: none; }
.overview-warnings li { display: flex; align-items: flex-start; gap: 5px; color: #8a6a35; font-size: 10px; line-height: 1.65; }
.two-col { display: grid; grid-template-columns: minmax(0, 0.95fr) minmax(0, 1.05fr); align-items: start; gap: 12px; margin-top: 10px; }
.two-col > * { min-width: 0; }
.chart-card, .feedback-card { padding: 15px 16px; }
.card-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 8px; }
.card-title { margin: 0; color: #30344f; font-size: 13px; font-weight: 600; line-height: 1.45; }
.card-count { margin-left: 3px; color: #8a8ea4; font-size: 10px; font-weight: 400; }
.card-sub { margin: 2px 0 0; color: #8589a0; font-size: 10px; line-height: 1.6; }
.card-tag { flex: 0 0 auto; border-radius: 999px; background: #eef0ff; padding: 2px 8px; color: #4f46e5; font-size: 9.5px; font-weight: 500; line-height: 1.6; }
.card-loading, .card-empty { display: flex; min-height: 112px; align-items: center; justify-content: center; gap: 7px; color: #8a8ea4; font-size: 11px; text-align: center; }
.status-bars { display: grid; gap: 9px; margin: 13px 0 0; padding: 0; list-style: none; }
.status-row { display: grid; grid-template-columns: 74px minmax(0, 1fr) 68px; align-items: center; gap: 9px; }
.status-name { display: inline-flex; align-items: center; gap: 5px; color: #555a78; font-size: 11px; white-space: nowrap; }
.status-dot { width: 7px; height: 7px; flex: 0 0 auto; border-radius: 999px; }
.bar-track { display: block; height: 9px; overflow: hidden; border-radius: 999px; background: #f0f2f9; }
.bar-fill { display: block; height: 100%; border-radius: 999px; opacity: 0.8; transition: width 250ms ease; }
.status-count { display: flex; align-items: baseline; justify-content: flex-end; gap: 4px; }
.status-count strong { color: #30344f; font-size: 12px; font-weight: 600; }
.status-count small { color: #8a8ea4; font-size: 9.5px; }
.chart-note { margin: 12px 0 0; border-radius: 8px; background: #f7f8fc; padding: 8px 10px; color: #8589a0; font-size: 10px; line-height: 1.7; }
.feedback-note { margin: 5px 0 9px; color: #8589a0; font-size: 10px; line-height: 1.65; }
.feedback-list { display: grid; max-height: 430px; gap: 7px; overflow-y: auto; margin: 0; padding: 0 2px 0 0; list-style: none; scrollbar-width: thin; scrollbar-color: #dfe2ee transparent; }
.feedback-item { display: grid; gap: 5px; border: 1px solid #edf0f7; border-radius: 10px; background: #fcfcfe; padding: 9px 10px; }
.feedback-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 7px; }
.feedback-source { display: inline-flex; border: 1px solid; border-radius: 999px; padding: 1px 7px; font-size: 9.5px; font-weight: 500; line-height: 1.6; white-space: nowrap; }
.feedback-job { color: #404463; font-size: 11px; font-weight: 500; line-height: 1.6; overflow-wrap: anywhere; }
.feedback-app-status { color: #8a8ea4; font-size: 9.5px; white-space: nowrap; }
.feedback-content { margin: 0; color: #4d516c; font-size: 11px; line-height: 1.75; white-space: pre-wrap; overflow-wrap: anywhere; }
.feedback-foot { display: flex; flex-wrap: wrap; gap: 4px 10px; color: #8a8ea4; font-size: 9.5px; line-height: 1.6; }
.feedback-empty { display: flex; min-height: 150px; flex-direction: column; align-items: center; justify-content: center; gap: 4px; padding: 16px; color: #7f839a; font-size: 11px; text-align: center; }
.feedback-empty p { margin: 0; font-weight: 600; color: #5c607c; }
.feedback-empty span { max-width: 330px; line-height: 1.7; }
.show-more { display: block; margin: 8px auto 0; border: 0; background: transparent; padding: 2px 6px; color: #6366f1; font-family: inherit; font-size: 10.5px; }
.show-more:hover { text-decoration: underline; }
.ai-card { display: grid; gap: 13px; padding: 17px 18px 18px; }
.ai-head { align-items: center; }
.ai-title-wrap { display: flex; align-items: center; gap: 9px; }
.ai-icon { display: flex; width: 37px; height: 37px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; background: #eef0ff; color: #6366f1; }
.ai-head-note { margin: 0; color: #8589a0; font-size: 10.5px; line-height: 1.6; }
.ai-generate-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 9px; border-top: 1px solid #eef0f6; padding-top: 12px; }
.ai-generate-copy { min-width: 0; flex: 1 1 260px; color: #6f748e; font-size: 11px; line-height: 1.65; }
.generating-state { display: flex; align-items: flex-start; gap: 9px; border: 1px solid #dfe3fb; border-radius: 10px; background: #f7f8ff; padding: 11px 12px; color: #555a86; }
.generating-state strong { display: block; font-size: 11.5px; font-weight: 600; }
.generating-state p { margin: 2px 0 0; font-size: 10.5px; line-height: 1.65; }
.result-wrap { border-top: 1px solid #eef0f6; padding-top: 12px; }
.ai-empty-hint { display: flex; align-items: flex-start; gap: 7px; border: 1px dashed #dfe3f1; border-radius: 10px; background: #fbfcff; padding: 11px 12px; color: #8387a1; font-size: 10.5px; line-height: 1.7; }
.spin { animation: review-view-spin 850ms linear infinite; }
@keyframes review-view-spin { to { transform: rotate(360deg); } }
.actions-card { display: grid; gap: 11px; padding: 16px 18px 17px; }
.actions-safety { margin: 0; color: #8a8ea4; font-size: 10px; line-height: 1.65; text-align: right; }
.actions-empty { border: 1px dashed #dfe3f1; border-radius: 10px; background: #fbfcff; padding: 14px; color: #8387a1; font-size: 11px; line-height: 1.7; text-align: center; }
.actions-stale { display: flex; align-items: flex-start; gap: 7px; border: 1px solid #efdfc0; border-radius: 9px; background: #fffaf1; padding: 9px 11px; color: #7b5c2e; font-size: 11px; line-height: 1.65; }
.action-group { display: grid; gap: 5px; }
.action-title { margin: 0; color: #343750; font-size: 12px; font-weight: 600; }
.action-hint { margin: 0; color: #8a8ea4; font-size: 10px; line-height: 1.65; }
.action-list { display: grid; gap: 6px; margin-top: 3px; }
.action-item { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 12px; border: 1px solid #edf0f7; border-radius: 10px; background: #fcfcfe; padding: 9px 11px; }
.action-item__copy { display: grid; min-width: 0; flex: 1 1 260px; gap: 2px; }
.action-item__copy strong { color: #3d4160; font-size: 11.5px; font-weight: 500; line-height: 1.65; overflow-wrap: anywhere; }
.action-item__copy span { color: #8589a0; font-size: 10px; line-height: 1.65; overflow-wrap: anywhere; }
.action-item :deep(button) { flex: 0 0 auto; }

@media (max-width: 1180px) {
  .review-page { padding: 14px 22px 36px; }
  .review-hero__title { font-size: 26px; }
}
@media (max-width: 1024px) {
  .two-col { grid-template-columns: minmax(0, 1fr); }
  .stat-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .review-page { gap: 12px; padding: 12px 12px 30px; }
  .review-hero { align-items: flex-start; }
  .range-tabs { width: 100%; }
  .range-tab { flex: 1 1 0; }
  .stat-card { align-items: flex-start; gap: 8px; padding: 10px 11px; }
  .stat-icon { width: 32px; height: 32px; border-radius: 9px; }
  .stat-value { font-size: 21px; }
  .stat-sub { white-space: normal; overflow-wrap: anywhere; }
  .chart-card, .feedback-card { padding: 13px 12px; }
  .ai-card { padding: 13px 12px 14px; }
  .actions-card { padding: 13px 12px 14px; }
  .actions-safety { text-align: left; }
  .status-row { grid-template-columns: 68px minmax(0, 1fr) 58px; gap: 7px; }
  .action-item :deep(button) { width: 100%; }
  .ai-head-note { width: 100%; }
}
@media (prefers-reduced-motion: reduce) {
  .spin, .bar-fill { animation: none; transition: none; }
}
</style>

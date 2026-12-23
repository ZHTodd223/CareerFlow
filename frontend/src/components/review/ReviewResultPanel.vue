<script setup lang="ts">
import { computed } from 'vue'
import {
  CheckCircle2,
  CircleAlert,
  FileWarning,
  Lightbulb,
  ListChecks,
  Quote,
  Search,
  ShieldAlert,
  Sparkles,
  TriangleAlert,
} from 'lucide-vue-next'
import { formatDateTimeCn } from '@/lib/applications'
import { RECRUIT_TYPE_LABELS } from '@/lib/jobs'
import {
  displayIssue,
  evidenceKey,
  formatResumeVersion,
  REVIEW_STATUS_META,
} from '@/lib/review'
import ReviewEvidenceList from './ReviewEvidenceList.vue'
import type { ReviewEvidenceDetail, ReviewRunResponse } from '@/types/review'

const props = defineProps<{ response: ReviewRunResponse }>()

const review = computed(() => props.response.review)
const analysis = computed(() => props.response.review.analysis)
const statusMeta = computed(() => REVIEW_STATUS_META[props.response.review.status])
const detailMap = computed<Record<string, ReviewEvidenceDetail>>(() => {
  const map: Record<string, ReviewEvidenceDetail> = {}
  for (const detail of props.response.evidence) {
    map[evidenceKey(detail.source, detail.reference)] = detail
  }
  return map
})
const sanitizedIssues = computed(() => props.response.review.issues.map(displayIssue))
const sanitizedVersionNotes = computed(() =>
  props.response.review.resume_version_notes.map(displayIssue),
)
const hasWarnings = computed(
  () => props.response.review.issues.length > 0 || sanitizedVersionNotes.value.length > 0 || !props.response.is_current,
)
const reviewTime = computed(() => {
  const value = props.response.review.reviewed_at ?? props.response.verified_at
  return value ? formatDateTimeCn(value) : '时间未提供'
})
</script>

<template>
  <section class="result-panel" data-testid="review-result" :data-status="review.status">
    <header class="result-head">
      <div class="result-head__copy">
        <div class="result-eyebrow"><Sparkles :size="12" /> AI 复盘结果</div>
        <div class="result-title-row">
          <span class="status-badge" :class="statusMeta.className" data-testid="review-result-status">
            {{ statusMeta.label }}
          </span>
          <span class="result-time">复盘于 {{ reviewTime }}</span>
        </div>
      </div>
      <div class="result-meta">
        <span>所选 {{ review.application_ids.length }} 条</span>
        <span>反馈 {{ review.statistics.feedback_count }} 条</span>
        <span>简历 {{ formatResumeVersion(response.resume) }}</span>
      </div>
    </header>

    <div v-if="!response.is_current" class="stale-warning" role="alert" data-testid="review-stale-warning">
      <TriangleAlert :size="16" />
      <div>
        <strong>当前结果已过期，不代表当前数据</strong>
        <p v-for="reason in response.stale_reasons" :key="reason">{{ displayIssue(reason) }}</p>
        <p>请重新选择记录并授权生成；本结果不会用于自动搜索或 AI 助手预填。</p>
      </div>
    </div>

    <p class="result-message" :class="{ 'is-error': review.status === 'failed', 'is-warning': review.status === 'needs_review' }">
      <CircleAlert v-if="review.status === 'failed' || review.status === 'needs_review'" :size="14" />
      <CheckCircle2 v-else-if="review.status === 'ok'" :size="14" />
      <FileWarning v-else :size="14" />
      <span>{{ displayIssue(review.message) }}</span>
    </p>

    <div v-if="review.status === 'insufficient_data' || review.status === 'failed'" class="state-block" data-testid="review-non-analysis-state">
      <ul v-if="sanitizedIssues.length" class="issue-list">
        <li v-for="(issue, index) in sanitizedIssues" :key="index">{{ issue }}</li>
      </ul>
      <p v-if="review.status === 'failed'" class="muted">
        原有投递记录与反馈未受影响；本次没有可展示的复盘结论。可以稍后重试，或补充真实反馈后再生成。
      </p>
      <p v-if="review.status === 'insufficient_data'" class="muted">
        未调用模型：系统自动写入的状态推进原因不计入分析素材。请先新增真实反馈或个人总结（没有反馈可以留空），或改选有记录的投递。
      </p>
    </div>

    <template v-if="analysis">
      <section class="result-section summary-section" aria-labelledby="review-summary-title" data-testid="review-summary-section">
        <h3 id="review-summary-title" class="result-section__title"><Quote :size="14" /> 本次复盘摘要</h3>
        <p class="summary-text">{{ displayIssue(analysis.summary) }}</p>
      </section>

      <section v-if="sanitizedVersionNotes.length" class="result-section" aria-labelledby="review-resume-notes-title" data-testid="review-resume-notes">
        <h3 id="review-resume-notes-title" class="result-section__title"><FileWarning :size="14" /> 当前简历与历史投递快照</h3>
        <ul class="note-list">
          <li v-for="(note, index) in sanitizedVersionNotes" :key="index">{{ note }}</li>
        </ul>
        <p class="muted">本次只使用当前已确认简历，不代表历史投递时使用的简历版本。</p>
      </section>

      <section class="result-section" aria-labelledby="review-findings-title" data-testid="review-findings-section">
        <h3 id="review-findings-title" class="result-section__title">
          <ListChecks :size="14" /> 有事实依据的发现
          <span class="count">{{ analysis.findings.length }} 条</span>
        </h3>
        <p v-if="!analysis.findings.length" class="muted">本次没有通过依据核对的发现。</p>
        <article v-for="(finding, index) in analysis.findings" :key="index" class="finding">
          <p class="finding__statement">{{ displayIssue(finding.statement) }}</p>
          <ReviewEvidenceList :refs="finding.evidence" :details="detailMap" />
        </article>
      </section>

      <section class="result-section" aria-labelledby="review-hypotheses-title" data-testid="review-hypotheses-section">
        <h3 id="review-hypotheses-title" class="result-section__title">
          <Lightbulb :size="14" /> 待验证的推测
          <span class="count">{{ analysis.hypotheses.length }} 条</span>
        </h3>
        <p class="section-hint">以下只是可能原因，不是招聘方结论，也不作为事实依据。</p>
        <p v-if="!analysis.hypotheses.length" class="muted">本次没有需要验证的推测。</p>
        <article v-for="(hypothesis, index) in analysis.hypotheses" :key="index" class="hypothesis">
          <p class="hypothesis__statement">{{ displayIssue(hypothesis.statement) }}</p>
          <dl>
            <div><dt>推理依据</dt><dd>{{ displayIssue(hypothesis.basis) }}</dd></div>
            <div><dt>如何验证</dt><dd>{{ displayIssue(hypothesis.how_to_verify) }}</dd></div>
          </dl>
        </article>
      </section>

      <section class="result-section" aria-labelledby="review-advice-title" data-testid="review-advice-section">
        <h3 id="review-advice-title" class="result-section__title">
          <CheckCircle2 :size="14" /> 下一步建议
        </h3>
        <p v-if="!analysis.resume_advice.length && !analysis.missing_information.length" class="muted">本次没有给出可执行的下一步建议。</p>
        <ul v-if="analysis.resume_advice.length" class="advice-list">
          <li v-for="(advice, index) in analysis.resume_advice" :key="index">
            <strong>{{ displayIssue(advice.advice) }}</strong>
            <span v-if="advice.reason" class="advice-reason">{{ displayIssue(advice.reason) }}</span>
          </li>
        </ul>
        <div v-if="analysis.missing_information.length" class="missing-block">
          <span class="missing-label">待补充 / 待确认的信息</span>
          <ul>
            <li v-for="(item, index) in analysis.missing_information" :key="index">{{ displayIssue(item) }}</li>
          </ul>
        </div>
      </section>

      <section class="result-section" aria-labelledby="review-search-title" data-testid="review-suggestions-section">
        <h3 id="review-search-title" class="result-section__title">
          <Search :size="14" /> 岗位搜索调整建议
          <span class="count">{{ analysis.search_suggestions.length }} 条</span>
        </h3>
        <p class="section-hint">只有正向条件（关键词 / 城市 / 招聘类型）；不会自动搜索，也不会把一次拒绝变成永久排除。</p>
        <p v-if="!analysis.search_suggestions.length" class="muted">本次没有搜索调整建议。</p>
        <article v-for="(suggestion, index) in analysis.search_suggestions" :key="suggestion.suggestion_id || index" class="suggestion">
          <div class="suggestion__chips">
            <span v-if="suggestion.keyword" class="chip is-brand">关键词：{{ displayIssue(suggestion.keyword) }}</span>
            <span v-if="suggestion.cities.length" class="chip">城市：{{ displayIssue(suggestion.cities.join('、')) }}</span>
            <span v-for="type in suggestion.recruit_types" :key="type" class="chip">
              {{ RECRUIT_TYPE_LABELS[type] ?? type }}
            </span>
            <span v-if="!suggestion.keyword && !suggestion.cities.length && !suggestion.recruit_types.length" class="chip">无可用条件</span>
          </div>
          <p v-if="suggestion.rationale" class="suggestion__rationale">{{ displayIssue(suggestion.rationale) }}</p>
          <ReviewEvidenceList v-if="suggestion.evidence.length" :refs="suggestion.evidence" :details="detailMap" />
        </article>
      </section>
    </template>

    <section class="result-section validation-section" aria-labelledby="review-validation-title" data-testid="review-validation-section">
      <h3 id="review-validation-title" class="result-section__title">
        <ShieldAlert :size="14" /> 证据引用及校验警告
      </h3>
      <div v-if="sanitizedIssues.length" class="warning-list" role="alert">
        <p class="warning-list__title"><TriangleAlert :size="14" /> 有 {{ sanitizedIssues.length }} 条校验提示，请人工核对</p>
        <ul>
          <li v-for="(issue, index) in sanitizedIssues" :key="index">{{ issue }}</li>
        </ul>
      </div>
      <p v-else-if="review.status === 'ok' || review.status === 'needs_review'" class="validation-ok">
        <CheckCircle2 :size="14" /> 本次展示的 {{ response.evidence.length }} 条证据引用均已通过逐字核对。
      </p>
      <p class="muted">
        逐字核对只能证明原文在所选记录中存在，不能证明结论一定正确；请结合自己的判断核对后使用。
        <template v-if="hasWarnings"> 有警告或过期提示时，相关结论不作为已确认事实。</template>
      </p>
    </section>

    <footer class="result-disclaimer">{{ review.disclaimer }}</footer>
  </section>
</template>

<style scoped>
.result-panel { display: grid; gap: 12px; border: 1px solid #e4e7f3; border-radius: 12px; background: #ffffff; padding: 16px 18px 14px; }
.result-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px; }
.result-eyebrow { display: inline-flex; align-items: center; gap: 4px; color: #777b96; font-size: 10px; font-weight: 500; letter-spacing: 0.02em; }
.result-title-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 4px; }
.status-badge { display: inline-flex; align-items: center; border: 1px solid; border-radius: 999px; padding: 2px 9px; font-size: 10.5px; font-weight: 600; line-height: 1.6; }
.result-time { color: #8a8ea4; font-size: 10.5px; }
.result-meta { display: flex; flex-wrap: wrap; gap: 5px; color: #73778e; font-size: 10px; }
.result-meta span { border-radius: 999px; background: #f3f5fa; padding: 2px 8px; line-height: 1.6; }
.stale-warning { display: flex; align-items: flex-start; gap: 8px; border: 1px solid #efd7a9; border-radius: 10px; background: #fff9ec; padding: 10px 12px; color: #7b5c2e; font-size: 11px; line-height: 1.7; }
.stale-warning strong { display: block; color: #6e4e20; font-size: 11.5px; font-weight: 600; }
.stale-warning p { margin: 2px 0 0; }
.result-message { display: flex; align-items: flex-start; gap: 6px; margin: 0; border-radius: 9px; background: #f7f8fc; padding: 8px 10px; color: #5e627c; font-size: 11px; line-height: 1.65; }
.result-message.is-error { border: 1px solid #f0cdcb; background: #fff5f4; color: #a74646; }
.result-message.is-warning { border: 1px solid #efdfc0; background: #fffaf1; color: #7b5c2e; }
.state-block { display: grid; gap: 7px; border: 1px solid #e7e9f2; border-radius: 9px; background: #fcfcfe; padding: 10px 12px; }
.issue-list { display: grid; gap: 4px; margin: 0; padding-left: 17px; color: #6e5a3a; font-size: 11px; line-height: 1.65; }
.result-section { display: grid; gap: 7px; border-top: 1px solid #eef0f6; padding-top: 12px; }
.result-section__title { display: flex; align-items: center; gap: 5px; margin: 0; color: #2f3350; font-size: 12.5px; font-weight: 600; line-height: 1.45; }
.result-section__title svg { color: #6366f1; flex: 0 0 auto; }
.count { margin-left: 2px; border-radius: 999px; background: #f0f2fa; padding: 1px 7px; color: #7a7f96; font-size: 9.5px; font-weight: 500; }
.summary-text { margin: 0; color: #474b68; font-size: 12px; line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; }
.section-hint { margin: -2px 0 0; color: #8a8ea4; font-size: 10px; line-height: 1.65; }
.muted { margin: 0; color: #8589a0; font-size: 10.5px; line-height: 1.7; }
.finding, .hypothesis, .suggestion { border: 1px solid #edf0f7; border-radius: 9px; background: #fcfcfe; padding: 9px 10px; }
.finding__statement { margin: 0; color: #414663; font-size: 11.5px; line-height: 1.7; font-weight: 500; overflow-wrap: anywhere; }
.hypothesis__statement { margin: 0 0 5px; color: #434765; font-size: 11.5px; line-height: 1.7; font-weight: 500; }
.hypothesis dl { display: grid; gap: 3px; margin: 0; }
.hypothesis dl div { display: grid; grid-template-columns: 58px minmax(0, 1fr); gap: 5px; }
.hypothesis dt { color: #8a8ea4; font-size: 10px; line-height: 1.7; }
.hypothesis dd { margin: 0; color: #5b5f7b; font-size: 10.5px; line-height: 1.7; overflow-wrap: anywhere; }
.advice-list { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.advice-list li { display: grid; gap: 2px; border: 1px solid #edf0f7; border-radius: 9px; background: #fcfcfe; padding: 8px 10px; }
.advice-list strong { color: #3e4263; font-size: 11.5px; font-weight: 500; line-height: 1.65; }
.advice-reason { color: #8589a0; font-size: 10px; line-height: 1.65; }
.missing-block { border: 1px solid #e6e8f3; border-radius: 9px; background: #fafbfe; padding: 8px 10px; }
.missing-label { display: block; margin-bottom: 3px; color: #6d7190; font-size: 10px; font-weight: 600; }
.missing-block ul { margin: 0; padding-left: 16px; color: #666a85; font-size: 10.5px; line-height: 1.7; }
.suggestion { display: grid; gap: 6px; }
.suggestion__chips { display: flex; flex-wrap: wrap; gap: 5px; }
.chip { border: 1px solid #e2e5f0; border-radius: 999px; background: #ffffff; padding: 2px 8px; color: #626782; font-size: 10px; line-height: 1.6; }
.chip.is-brand { border-color: #cfd3fa; background: #eef0ff; color: #4547b8; font-weight: 500; }
.suggestion__rationale { margin: 0; color: #5d617d; font-size: 10.5px; line-height: 1.7; }
.validation-section { border-top: 1px solid #e4e7f3; padding-top: 12px; }
.warning-list { border: 1px solid #efdfc0; border-radius: 9px; background: #fffaf1; padding: 9px 10px; color: #7b5c2e; font-size: 10.5px; line-height: 1.7; }
.warning-list__title { display: flex; align-items: center; gap: 5px; margin: 0 0 4px; font-size: 11px; font-weight: 600; }
.warning-list ul { margin: 0; padding-left: 17px; }
.validation-ok { display: flex; align-items: flex-start; gap: 5px; margin: 0; border: 1px solid #c6e8d7; border-radius: 9px; background: #f1fbf5; padding: 8px 10px; color: #22784d; font-size: 10.5px; line-height: 1.65; }
.result-disclaimer { border-top: 1px dashed #e4e7f3; padding-top: 9px; color: #9296ab; font-size: 10px; line-height: 1.7; }
@media (max-width: 639px) {
  .result-panel { padding: 13px 12px 12px; }
  .result-section { gap: 6px; }
}
</style>

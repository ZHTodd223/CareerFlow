<script setup lang="ts">
import { computed } from 'vue'
import { ChevronRight, FileSearch } from 'lucide-vue-next'
import { formatDateTimeCn } from '@/lib/applications'
import { displayIssue, evidenceKey, REVIEW_EVIDENCE_SOURCE_LABELS } from '@/lib/review'
import type { ReviewEvidenceDetail, ReviewEvidenceRef } from '@/types/review'

const props = defineProps<{
  refs: ReviewEvidenceRef[]
  details: Record<string, ReviewEvidenceDetail>
}>()

const items = computed(() =>
  props.refs.map((ref) => ({
    ref,
    detail: props.details[evidenceKey(ref.source, ref.reference)],
    key: `${ref.source}|${ref.reference}|${ref.quote}`,
  })),
)
</script>

<template>
  <div v-if="items.length" class="evidence-list" data-testid="review-evidence-list">
    <div class="evidence-caption"><FileSearch :size="12" /> 证据引用（可展开查看原文与来源）</div>
    <details v-for="item in items" :key="item.key" class="evidence" data-testid="review-evidence-item">
      <summary>
        <ChevronRight :size="13" class="chev" />
        <span class="source">{{ item.detail?.source_label || REVIEW_EVIDENCE_SOURCE_LABELS[item.ref.source] }}</span>
        <span class="quote">“{{ displayIssue(item.ref.quote) }}”</span>
        <span class="toggle">查看原文</span>
      </summary>
      <div class="evidence-body">
        <template v-if="item.detail">
          <p class="meta">
            <span>{{ item.detail.context_label || '所选投递记录' }}</span>
            <span v-if="item.detail.occurred_at"> · {{ formatDateTimeCn(item.detail.occurred_at) }}</span>
          </p>
          <p class="record-title">{{ item.detail.record_title || item.detail.source_label }}</p>
          <blockquote>{{ item.detail.original_text }}</blockquote>
          <p v-if="item.detail.note" class="note">{{ item.detail.note }}</p>
        </template>
        <template v-else>
          <p class="note">原始内容暂不可用；引用文本：{{ displayIssue(item.ref.quote) }}</p>
        </template>
      </div>
    </details>
  </div>
</template>

<style scoped>
.evidence-list { display: grid; gap: 6px; margin-top: 9px; }
.evidence-caption { display: inline-flex; align-items: center; gap: 4px; color: #8589a0; font-size: 10px; line-height: 1.5; }
.evidence { border: 1px solid #e9ebf4; border-radius: 8px; background: #fcfcfe; overflow: hidden; }
.evidence summary { display: flex; align-items: center; gap: 6px; padding: 6px 8px; cursor: pointer; list-style: none; color: #5b5f7c; font-size: 10.5px; line-height: 1.55; }
.evidence summary::-webkit-details-marker { display: none; }
.evidence summary:hover { background: #f6f7fc; }
.chev { flex: 0 0 auto; color: #9a9eb3; transition: transform 150ms ease; }
.evidence[open] .chev { transform: rotate(90deg); }
.source { flex: 0 0 auto; border-radius: 999px; background: #eef0ff; color: #5558c9; padding: 1px 7px; font-size: 9.5px; font-weight: 500; }
.quote { min-width: 0; flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #555a78; }
.toggle { flex: 0 0 auto; color: #6366f1; font-size: 9.5px; }
.evidence[open] .toggle { color: #8a8ea4; }
.evidence-body { display: grid; gap: 5px; padding: 8px 10px 9px 27px; border-top: 1px solid #eef0f6; background: #ffffff; }
.meta { margin: 0; color: #777b93; font-size: 10px; line-height: 1.6; overflow-wrap: anywhere; }
.record-title { margin: 0; color: #4d5271; font-size: 10.5px; font-weight: 600; }
blockquote { margin: 0; border-left: 2px solid #cfd3fa; padding: 3px 0 3px 8px; color: #4f536d; font-size: 11px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.note { margin: 0; color: #83879d; font-size: 10px; line-height: 1.65; }
</style>

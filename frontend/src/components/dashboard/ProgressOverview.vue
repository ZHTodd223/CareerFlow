<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowRight } from 'lucide-vue-next'
import type { ProgressSegment, ProgressTone } from '@/types/dashboard'

const props = defineProps<{
  segments: ProgressSegment[]
}>()

const toneColors: Record<ProgressTone, string> = {
  draft: '#CBD1DD',
  applied: '#A7B4FF',
  interviewing: '#6366F1',
  ended: '#858B9C',
}

const total = computed(() => props.segments.reduce((sum, segment) => sum + segment.count, 0))
const ariaLabel = computed(() =>
  `求职进展：${props.segments.map((segment) => `${segment.label} ${segment.count}`).join('，')}`
)
</script>

<template>
  <section class="surface-card progress-card" aria-labelledby="progress-overview-title">
    <p class="sr-only">当前数值为 Mock 示例，累计投递与草稿的统计口径将在接入后端时明确。</p>
    <div class="flex items-center justify-between gap-3">
      <h2 id="progress-overview-title" class="section-title">求职进展</h2>
      <RouterLink to="/applications" class="section-link">
        查看投递
        <ArrowRight :size="12" :stroke-width="1.8" aria-hidden="true" />
      </RouterLink>
    </div>

    <div class="progress-bar" role="img" :aria-label="ariaLabel">
      <span
        v-for="segment in segments.filter((item) => item.count > 0)"
        :key="segment.id"
        class="progress-bar__segment"
        :style="{ flexGrow: segment.count, backgroundColor: toneColors[segment.tone] }"
      />
    </div>

    <ul class="progress-legend">
      <li v-for="segment in segments" :key="segment.id" class="progress-legend__item">
        <span class="progress-legend__swatch" :style="{ backgroundColor: toneColors[segment.tone] }" aria-hidden="true" />
        <span>{{ segment.label }}</span>
        <span class="progress-legend__count">{{ segment.count }}</span>
      </li>
    </ul>
    <span class="sr-only">合计 {{ total }} 项</span>
  </section>
</template>

<style scoped>
.progress-card {
  padding: 14px 18px 13px;
}

.progress-bar {
  display: flex;
  width: 100%;
  height: 9px;
  gap: 5px;
  margin-top: 12px;
  overflow: hidden;
  border-radius: 4px;
}

.progress-bar__segment {
  height: 100%;
  min-width: 5px;
  flex-basis: 0;
  border-radius: 3px;
}

.progress-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 9px 32px;
  margin: 11px 0 0;
  padding: 0;
  list-style: none;
}

.progress-legend__item {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: #7A7E94;
  font-size: 11.5px;
  line-height: 1.3;
}

.progress-legend__swatch {
  width: 8px;
  height: 8px;
  flex-shrink: 0;
  border-radius: 2px;
}

.progress-legend__count {
  color: #494d66;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 639px) {
  .progress-card {
    padding-right: 16px;
    padding-left: 16px;
  }

  .progress-legend {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, max-content));
    gap: 8px 36px;
  }
}
</style>

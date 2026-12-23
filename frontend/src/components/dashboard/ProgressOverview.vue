<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowRight, CircleAlert, ListChecks } from 'lucide-vue-next'
import type { DashboardProgress, ProgressStatus } from '@/types/dashboard'

const props = defineProps<{
  progress: DashboardProgress
}>()

const statusColors: Record<ProgressStatus, string> = {
  draft: '#CBD1DD',
  submitted: '#9EAEFF',
  interviewing: '#6366F1',
  offered: '#129E87',
  rejected: '#D76676',
  cancelled: '#9196AB',
}

const total = computed(() => props.progress.total ?? 0)
const hasData = computed(() => props.progress.available && total.value > 0)
const ariaLabel = computed(() => {
  if (!props.progress.available) return '求职进展数据暂不可用'
  if (total.value === 0) return '求职进展：暂无投递记录'
  return `当前投递状态分布：${props.progress.segments
    .map((segment) => `${segment.label} ${segment.count}`)
    .join('，')}`
})
</script>

<template>
  <section class="surface-card progress-card" aria-labelledby="progress-overview-title">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-2">
        <h2 id="progress-overview-title" class="section-title">求职进展</h2>
        <span class="progress-scope">当前状态分布 · 非历史转化率</span>
      </div>
      <RouterLink to="/applications" class="section-link">
        查看投递
        <ArrowRight :size="12" :stroke-width="1.8" aria-hidden="true" />
      </RouterLink>
    </div>

    <template v-if="progress.available">
      <template v-if="hasData">
        <div class="progress-bar" role="img" :aria-label="ariaLabel">
          <span
            v-for="segment in progress.segments.filter((item) => item.count > 0)"
            :key="segment.status"
            class="progress-bar__segment"
            :style="{ flexGrow: segment.count, backgroundColor: statusColors[segment.status] }"
          />
        </div>

        <ul class="progress-legend">
          <li v-for="segment in progress.segments" :key="segment.status" class="progress-legend__item">
            <span
              class="progress-legend__swatch"
              :style="{ backgroundColor: statusColors[segment.status] }"
              aria-hidden="true"
            />
            <span>{{ segment.label }}</span>
            <span class="progress-legend__count">{{ segment.count }}</span>
          </li>
        </ul>
        <p v-if="progress.truncated" class="progress-limit" role="status">
          <CircleAlert :size="13" :stroke-width="1.8" aria-hidden="true" />
          <span>{{ progress.message || '投递记录超过读取上限，统计可能不完整。' }}</span>
        </p>
        <span class="sr-only">合计 {{ total }} 条投递记录</span>
      </template>
      <div v-else class="progress-empty" role="status">
        <ListChecks :size="17" :stroke-width="1.7" aria-hidden="true" />
        <span>暂无投递记录。创建投递草稿或推进投递状态后，这里会按真实状态显示分布。</span>
      </div>
    </template>

    <div v-else class="progress-unavailable" role="alert">
      <CircleAlert :size="16" :stroke-width="1.8" aria-hidden="true" />
      <span><strong>求职进展暂不可用</strong>{{ progress.message ? `：${progress.message}` : '，请稍后重试。' }}</span>
    </div>
  </section>
</template>

<style scoped>
.progress-card {
  padding: 14px 18px 13px;
}

.progress-scope {
  color: #8a8fa5;
  font-size: 10.5px;
  line-height: 1.3;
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
  gap: 9px 26px;
  margin: 11px 0 0;
  padding: 0;
  list-style: none;
}

.progress-legend__item {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: #686c83;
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

.progress-limit {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 9px 0 0;
  color: #8a5a15;
  font-size: 10.5px;
  line-height: 1.45;
}

.progress-limit svg {
  margin-top: 1px;
  flex-shrink: 0;
}

.progress-empty,
.progress-unavailable {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 11px;
  padding: 9px 11px;
  border-radius: 9px;
  background: #f7f8fc;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.5;
}

.progress-unavailable {
  border: 1px solid #f2d4d8;
  background: #fff7f8;
  color: #8f4452;
}

.progress-empty svg,
.progress-unavailable svg {
  flex-shrink: 0;
}

@media (max-width: 639px) {
  .progress-card {
    padding-right: 16px;
    padding-left: 16px;
  }

  .progress-legend {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, max-content));
    gap: 8px 24px;
  }
}
</style>

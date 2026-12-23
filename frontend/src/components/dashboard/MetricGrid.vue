<script setup lang="ts">
import { dashboardIconMap } from '@/lib/icons'
import { DASHBOARD_METRIC_META } from '@/lib/dashboard'
import type { AccentTone, DashboardMetric } from '@/types/dashboard'

defineProps<{
  metrics: DashboardMetric[]
}>()

const toneClasses: Record<AccentTone, string> = {
  indigo: 'bg-[#EEF0FF] text-[#6366F1]',
  teal: 'bg-[#E8F8F3] text-[#129E87]',
  amber: 'bg-[#FFF4E0] text-[#D28D23]',
  rose: 'bg-[#FFECEF] text-[#D76676]',
}
</script>

<template>
  <section aria-label="核心求职数据">
    <div class="metric-grid">
      <article v-for="metric in metrics" :key="metric.id" class="surface-card metric-card">
        <div class="flex items-start justify-between gap-3">
          <div class="flex min-w-0 flex-wrap items-center gap-1.5">
            <p class="m-0 text-[12.5px] font-medium leading-5 text-[#6C7086]">{{ metric.label }}</p>
            <span
              v-if="metric.incomplete"
              class="metric-incomplete"
              title="仅统计最近读取的范围，数量可能不完整；请查看页面提示"
            >可能不完整</span>
          </div>
          <span
            class="flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px]"
            :class="toneClasses[DASHBOARD_METRIC_META[metric.id].tone]"
            aria-hidden="true"
          >
            <component :is="dashboardIconMap[DASHBOARD_METRIC_META[metric.id].icon]" :size="16" :stroke-width="1.9" />
          </span>
        </div>
        <div class="mt-[5px]">
          <p class="metric-value" :class="{ 'metric-value--unavailable': metric.value === null }" :aria-label="metric.value === null ? '暂不可用' : undefined">
            {{ metric.value === null ? '—' : metric.value }}
          </p>
          <p class="mt-[6px] text-[11.5px] leading-[1.3] text-[#686C83]">{{ metric.description }}</p>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.metric-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.metric-card {
  display: flex;
  min-height: 110px;
  flex-direction: column;
  justify-content: space-between;
  padding: 14px 14px 13px;
}

.metric-value {
  margin: 0;
  color: #242438;
  font-size: 31px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: -0.035em;
  font-variant-numeric: tabular-nums;
}

.metric-value--unavailable {
  color: #9296ab;
}

.metric-incomplete {
  display: inline-flex;
  align-items: center;
  padding: 1px 5px;
  border: 1px solid #f0d6a8;
  border-radius: 999px;
  background: #fff8ec;
  color: #8a5a15;
  font-size: 9.5px;
  font-weight: 500;
  line-height: 1.35;
  white-space: nowrap;
}

@media (min-width: 640px) {
  .metric-grid {
    gap: 12px;
  }

  .metric-card {
    padding: 15px 18px 14px;
  }
}

@media (min-width: 768px) {
  .metric-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
  }
}
</style>

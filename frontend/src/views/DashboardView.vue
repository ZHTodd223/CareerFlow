<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { CircleAlert, RefreshCw, Sparkles } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import AiEntry from '@/components/dashboard/AiEntry.vue'
import MetricGrid from '@/components/dashboard/MetricGrid.vue'
import MiniCalendar from '@/components/dashboard/MiniCalendar.vue'
import PendingActions from '@/components/dashboard/PendingActions.vue'
import ProgressOverview from '@/components/dashboard/ProgressOverview.vue'
import WelcomeBanner from '@/components/dashboard/WelcomeBanner.vue'
import { IS_MOCK_DASHBOARD } from '@/config/dashboardMode'
import { useClock } from '@/composables/useClock'
import { useDashboardWorkspace } from '@/composables/useDashboardWorkspace'
import { getDailyQuote } from '@/data/quotes'
import { DASHBOARD_QUICK_COMMANDS } from '@/lib/dashboard'
import { getBrowserTimeZone, toDateKeyInZone } from '@/lib/schedule'
import { MOCK_DASHBOARD_NOTICE } from '@/mocks/dashboard'

const timezone = getBrowserTimeZone()
const { now } = useClock()
const { overview, loading, error, loadOverview } = useDashboardWorkspace()
const pendingActionsRef = ref<InstanceType<typeof PendingActions> | null>(null)

const todayKey = computed(() => toDateKeyInZone(new Date(now.value).toISOString(), timezone))
const focusMonth = ref(todayKey.value.slice(0, 7))
const quote = computed(() => getDailyQuote(now.value))

const activeSchedule = computed(() => {
  const current = overview.value
  if (!current || current.schedule.month !== focusMonth.value) return null
  return current.schedule
})

const scheduleError = computed(() => {
  if (activeSchedule.value || loading.value) return ''
  return error.value || '所选月份的日程暂不可用，请稍后重试。'
})

const pendingCount = computed(() => {
  return overview.value?.metrics.find((metric) => metric.id === 'pending')?.value ?? null
})

const issues = computed<string[]>(() => {
  const current = overview.value
  if (!current) return []
  const list: string[] = [...current.warnings]
  if (!current.pending.available && current.pending.message) list.push(current.pending.message)
  if (!current.progress.available && current.progress.message) list.push(current.progress.message)
  if (!current.schedule.available && current.schedule.message) list.push(current.schedule.message)
  for (const metric of current.metrics) {
    if (!metric.available) list.push(`${metric.label}：${metric.description}`)
  }
  return Array.from(new Set(list.filter((item) => item.trim().length > 0)))
})

const issueSummary = computed(() => {
  const list = issues.value
  if (!list.length) return ''
  const head = list.slice(0, 2).join('；')
  return list.length > 2 ? `${head}；另有 ${list.length - 2} 项说明` : head
})

async function loadSnapshot(): Promise<void> {
  await loadOverview(focusMonth.value, timezone, new Date(now.value))
}

function handleToday(): void {
  pendingActionsRef.value?.focusFirstAction()
}

onMounted(() => {
  void loadSnapshot()
})

watch(focusMonth, () => {
  void loadSnapshot()
})

watch(todayKey, (nextKey, previousKey) => {
  if (!previousKey || nextKey === previousKey) return
  const previousMonth = previousKey.slice(0, 7)
  const nextMonth = nextKey.slice(0, 7)
  if (focusMonth.value === previousMonth && nextMonth !== previousMonth) {
    // 本地日期跨月时跟随到今天所在月；同月跨日则原地刷新真实数据。
    focusMonth.value = nextMonth
  } else if (focusMonth.value === nextMonth) {
    void loadSnapshot()
  }
})
</script>

<template>
  <div class="dashboard-wrap">
    <div v-if="IS_MOCK_DASHBOARD" class="dashboard-mode-note" role="status">
      <Sparkles :size="14" :stroke-width="1.8" class="shrink-0" aria-hidden="true" />
      <span>{{ MOCK_DASHBOARD_NOTICE }}</span>
    </div>

    <template v-if="overview">
      <WelcomeBanner :now="now" :pending-count="pendingCount" :quote="quote" @handle-today="handleToday" />

      <div v-if="error" class="dashboard-inline-error" role="alert">
        <CircleAlert :size="15" :stroke-width="1.8" class="shrink-0" aria-hidden="true" />
        <span>刷新失败：{{ error }}。当前显示的是上次成功读取的数据，可能不是最新。</span>
        <button type="button" class="dashboard-retry" :disabled="loading" @click="loadSnapshot">
          <RefreshCw :size="12" :stroke-width="1.9" aria-hidden="true" />重试
        </button>
      </div>

      <div v-if="issues.length" class="dashboard-notice" role="status">
        <CircleAlert :size="15" :stroke-width="1.8" class="shrink-0" aria-hidden="true" />
        <span class="min-w-0 flex-1"><strong>部分数据未完整读取：</strong>{{ issueSummary }}</span>
        <button type="button" class="dashboard-retry" :disabled="loading" @click="loadSnapshot">
          <RefreshCw :size="12" :stroke-width="1.9" aria-hidden="true" />{{ loading ? '读取中…' : '重新读取' }}
        </button>
      </div>

      <MetricGrid :metrics="overview.metrics" />
      <div class="dashboard-work-grid">
        <PendingActions ref="pendingActionsRef" :pending="overview.pending" />
        <MiniCalendar
          :month="focusMonth"
          :timezone="timezone"
          :today-key="todayKey"
          :schedule="activeSchedule"
          :loading="loading"
          :error="scheduleError"
          @change-month="focusMonth = $event"
          @retry="loadSnapshot"
        />
      </div>
      <ProgressOverview :progress="overview.progress" />
      <AiEntry :quick-commands="DASHBOARD_QUICK_COMMANDS" />
    </template>

    <template v-else-if="error && !loading">
      <section class="surface-card error-card" role="alert">
        <h2 class="m-0 text-[16px] font-semibold text-[#2c2e46]">暂时无法加载工作台数据</h2>
        <p class="mt-1.5 text-[12.5px] leading-relaxed text-[#686C83]">{{ error }}</p>
        <p class="mt-1 text-[11.5px] leading-relaxed text-[#8A8EA4]">
          真实模式不会回退 Mock 或内存数据；页面未执行任何业务操作。
        </p>
        <Button variant="outline" class="mt-4" @click="loadSnapshot">
          <RefreshCw :size="13" :stroke-width="1.9" aria-hidden="true" />重新加载
        </Button>
      </section>
    </template>

    <template v-else>
      <div class="dashboard-loading" aria-busy="true" aria-label="正在加载工作台数据">
        <div class="surface-card skeleton-block skeleton-hero" />
        <div class="skeleton-grid">
          <div v-for="index in 4" :key="index" class="surface-card skeleton-block skeleton-metric" />
        </div>
        <div class="skeleton-duo">
          <div class="surface-card skeleton-block skeleton-panel" />
          <div class="surface-card skeleton-block skeleton-panel" />
        </div>
        <div class="surface-card skeleton-block skeleton-progress" />
        <div class="skeleton-block skeleton-ai" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.dashboard-wrap {
  display: flex;
  width: 100%;
  max-width: 1500px;
  flex-direction: column;
  gap: 14px;
  margin: 0 auto;
  padding: 14px 28px 22px;
}

.dashboard-wrap > * {
  min-width: 0;
}

.dashboard-mode-note {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  padding: 8px 11px;
  border: 1px solid #d9d1fb;
  border-radius: 10px;
  background: #f5f2ff;
  color: #61578e;
  font-size: 11px;
  line-height: 1.6;
}

.dashboard-notice,
.dashboard-inline-error {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  padding: 8px 11px;
  border-radius: 10px;
  font-size: 11px;
  line-height: 1.55;
}

.dashboard-notice {
  border: 1px solid #f0d6a8;
  background: #fff8ec;
  color: #8a5a15;
}

.dashboard-inline-error {
  border: 1px solid #f2d4d8;
  background: #fff7f8;
  color: #8f4452;
}

.dashboard-retry {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 3px;
  margin-left: auto;
  padding: 2px 7px;
  border: 1px solid currentColor;
  border-radius: 6px;
  background: #ffffff;
  color: inherit;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.4;
  outline: none;
}

.dashboard-retry:hover:not(:disabled) {
  background: #fbfbff;
}

.dashboard-retry:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.dashboard-retry:disabled {
  cursor: default;
  opacity: 0.55;
}

.dashboard-work-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.16fr) minmax(0, 0.84fr);
  align-items: stretch;
  gap: 14px;
}

.error-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  padding: 22px;
}

.error-card :deep(svg) {
  margin-right: 4px;
}

.dashboard-loading {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.skeleton-block {
  overflow: hidden;
  background: #eef0f6;
}

.skeleton-hero {
  height: 182px;
  border-color: transparent;
  background: #e9eaf8;
}

.skeleton-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.skeleton-metric {
  height: 110px;
  border-color: transparent;
}

.skeleton-duo {
  display: grid;
  grid-template-columns: minmax(0, 1.16fr) minmax(0, 0.84fr);
  gap: 14px;
}

.skeleton-panel {
  height: 320px;
  border-color: transparent;
}

.skeleton-progress {
  height: 102px;
  border-color: transparent;
}

.skeleton-ai {
  height: 140px;
  border-color: transparent;
  border-radius: 14px;
  background: #e8eaf8;
}

@media (min-width: 1600px) and (min-height: 950px) {
  .dashboard-wrap {
    gap: 16px;
    padding-top: 16px;
    padding-bottom: 28px;
  }

  .dashboard-work-grid {
    gap: 16px;
  }
}

@media (max-width: 1179px) {
  .dashboard-wrap {
    padding: 13px 24px 22px;
  }
}

@media (max-width: 900px) {
  .dashboard-work-grid,
  .skeleton-duo {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
}

@media (max-width: 767px) {
  .skeleton-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
}

@media (max-width: 639px) {
  .dashboard-wrap,
  .dashboard-loading {
    gap: 12px;
  }

  .dashboard-wrap {
    padding: 12px 16px 20px;
  }

  .dashboard-notice,
  .dashboard-inline-error {
    flex-wrap: wrap;
  }

  .skeleton-hero {
    height: 292px;
  }
}
</style>

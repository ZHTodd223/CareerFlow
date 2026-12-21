<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Button } from '@/components/ui/button'
import AiEntry from '@/components/dashboard/AiEntry.vue'
import MetricGrid from '@/components/dashboard/MetricGrid.vue'
import MiniCalendar from '@/components/dashboard/MiniCalendar.vue'
import PendingActions from '@/components/dashboard/PendingActions.vue'
import ProgressOverview from '@/components/dashboard/ProgressOverview.vue'
import WelcomeBanner from '@/components/dashboard/WelcomeBanner.vue'
import { useClock } from '@/composables/useClock'
import { getDailyQuote } from '@/data/quotes'
import { toDateKey } from '@/lib/date'
import { dashboardGateway } from '@/services/dashboard'
import type { DashboardSnapshot } from '@/types/dashboard'

const { now } = useClock()
const snapshot = ref<DashboardSnapshot | null>(null)
const loadFailed = ref(false)
const pendingActionsRef = ref<InstanceType<typeof PendingActions> | null>(null)

const dateKey = computed(() => toDateKey(now.value))
const quote = computed(() => getDailyQuote(now.value))

async function loadSnapshot() {
  loadFailed.value = false
  try {
    snapshot.value = await dashboardGateway.getSnapshot(new Date(now.value))
  } catch {
    snapshot.value = null
    loadFailed.value = true
  }
}

function handleToday() {
  pendingActionsRef.value?.focusFirstAction()
}

onMounted(() => {
  void loadSnapshot()
})

watch(dateKey, () => {
  void loadSnapshot()
})
</script>

<template>
  <div class="dashboard-wrap">
    <template v-if="snapshot">
      <WelcomeBanner :now="now" :pending-count="snapshot.pendingActions.length" :quote="quote" @handle-today="handleToday" />
      <MetricGrid :metrics="snapshot.metrics" />
      <div class="dashboard-work-grid">
        <PendingActions ref="pendingActionsRef" :actions="snapshot.pendingActions" />
        <MiniCalendar :now="now" :events="snapshot.scheduleEvents" />
      </div>
      <ProgressOverview :segments="snapshot.progressSegments" />
      <AiEntry :quick-commands="snapshot.quickCommands" />
    </template>

    <template v-else-if="loadFailed">
      <section class="surface-card error-card" role="alert">
        <h2 class="m-0 text-[16px] font-semibold text-[#2c2e46]">暂时无法加载工作台示例数据</h2>
        <p class="mt-1.5 text-[12.5px] leading-relaxed text-[#898da4]">请稍后重试，页面未执行任何真实业务操作。</p>
        <Button variant="outline" class="mt-4" @click="loadSnapshot">重新加载</Button>
      </section>
    </template>

    <template v-else>
      <div class="dashboard-loading" aria-busy="true" aria-label="正在加载工作台示例数据">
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
  height: 208px;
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

  .skeleton-hero {
    height: 292px;
  }
}
</style>

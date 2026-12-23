<script setup lang="ts">
import { ref } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowRight, CheckCircle2, ChevronRight, TriangleAlert } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { dashboardIconMap } from '@/lib/icons'
import type { AccentTone, DashboardPending } from '@/types/dashboard'

defineProps<{
  pending: DashboardPending
}>()

const cardRef = ref<HTMLElement | null>(null)

const iconToneClasses: Record<AccentTone, string> = {
  indigo: 'bg-[#EEF0FF] text-[#6366F1]',
  teal: 'bg-[#E8F8F3] text-[#129E87]',
  amber: 'bg-[#FFF4E0] text-[#D28D23]',
  rose: 'bg-[#FFECEF] text-[#D76676]',
}

function focusFirstAction() {
  const card = cardRef.value
  if (!card) return
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  card.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'center' })
  window.setTimeout(() => {
    const target =
      card.querySelector<HTMLElement>('[data-first-action="true"]') ??
      card.querySelector<HTMLElement>('[data-pending-alert]') ??
      card
    target.focus({ preventScroll: true })
  }, reducedMotion ? 0 : 280)
}

defineExpose({ focusFirstAction })
</script>

<template>
  <section ref="cardRef" class="surface-card pending-card" aria-labelledby="pending-actions-title" tabindex="-1">
    <div class="pending-header">
      <div class="pending-heading-row">
        <h2 id="pending-actions-title" class="section-title">需要你处理</h2>
        <span
          class="pending-count"
          :aria-label="pending.available ? `${pending.items.length} 项待处理事务` : '待处理数量暂不可用'"
        >{{ pending.available ? pending.items.length : '—' }}</span>
      </div>
      <RouterLink to="/applications" class="section-link">
        投递管理
        <ArrowRight :size="12" :stroke-width="1.8" aria-hidden="true" />
      </RouterLink>
    </div>

    <div v-if="!pending.available" class="pending-alert" role="status" data-pending-alert tabindex="-1">
      <TriangleAlert :size="15" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ pending.message || '部分待办数据源暂不可用，以下仅展示已读取的条目。' }}</span>
    </div>
    <div v-else-if="pending.incomplete" class="pending-alert pending-alert--info" role="status" data-pending-alert tabindex="-1">
      <TriangleAlert :size="15" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ pending.message || '待办数量可能不完整，请前往对应页面查看全部。' }}</span>
    </div>

    <ul v-if="pending.items.length" class="pending-list" aria-label="待办列表">
      <li v-for="(action, index) in pending.items" :key="action.id" class="pending-list__item">
        <RouterLink
          :to="action.target"
          class="pending-row"
          :data-first-action="index === 0 ? 'true' : undefined"
        >
          <span class="pending-icon" :class="iconToneClasses[action.icon_tone]" aria-hidden="true">
            <component :is="dashboardIconMap[action.icon]" :size="17" :stroke-width="1.8" />
          </span>
          <span class="pending-copy">
            <span class="pending-title">{{ action.title }}</span>
            <span v-if="action.detail" class="pending-desc">{{ action.detail }}</span>
          </span>
          <Badge :variant="action.status_tone">{{ action.status_label }}</Badge>
          <ChevronRight :size="15" :stroke-width="1.8" class="pending-chevron" aria-hidden="true" />
          <span class="sr-only">，查看详情</span>
        </RouterLink>
      </li>
    </ul>

    <div v-else-if="pending.available" class="pending-empty" role="status">
      <CheckCircle2 :size="17" :stroke-width="1.7" aria-hidden="true" />
      <span>当前没有需要处理的事项</span>
    </div>

    <div v-else class="pending-empty" role="status">
      <TriangleAlert :size="17" :stroke-width="1.7" aria-hidden="true" />
      <span>待办暂不可用，请稍后重试</span>
    </div>
  </section>
</template>

<style scoped>
.pending-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 15px 18px 14px;
  scroll-margin-top: 16px;
}

.pending-card:focus {
  outline: none;
}

.pending-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.pending-heading-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.pending-count {
  display: inline-flex;
  min-width: 18px;
  height: 18px;
  align-items: center;
  justify-content: center;
  padding: 0 5px;
  border-radius: 6px;
  background: #eef0ff;
  color: #4f54c8;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.pending-alert {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid #f0d6a8;
  border-radius: 9px;
  background: #fff8ec;
  color: #8a5a15;
  font-size: 11px;
  line-height: 1.5;
  outline: none;
}

.pending-alert:focus-visible {
  box-shadow: 0 0 0 2px rgba(210, 141, 35, 0.3);
}

.pending-alert svg {
  margin-top: 1px;
  flex-shrink: 0;
}

.pending-alert--info {
  border-color: #d7daf0;
  background: #f5f6ff;
  color: #565a8c;
}

.pending-list {
  display: flex;
  flex: 1;
  max-height: 286px;
  flex-direction: column;
  justify-content: flex-start;
  margin: 6px 0 0;
  padding: 0;
  overflow-x: hidden;
  overflow-y: auto;
  list-style: none;
  scrollbar-width: thin;
}

.pending-list__item + .pending-list__item {
  border-top: 1px solid #f1f2f6;
}

.pending-row {
  display: flex;
  align-items: center;
  gap: 11px;
  margin: 0 -6px;
  padding: 7px 6px;
  border-radius: 9px;
  text-decoration: none;
  outline: none;
  transition: background-color 150ms ease;
}

.pending-row:hover {
  background: #fafaff;
}

.pending-row:focus-visible {
  background: #fafaff;
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.pending-icon {
  display: flex;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
}

.pending-copy {
  min-width: 0;
  flex: 1;
}

.pending-title {
  display: block;
  margin: 0;
  overflow-wrap: anywhere;
  color: #2c2d44;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.005em;
}

.pending-desc {
  display: -webkit-box;
  margin: 1px 0 0;
  overflow: hidden;
  overflow-wrap: anywhere;
  word-break: break-word;
  color: #686c83;
  font-size: 12px;
  line-height: 1.45;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
}

.pending-chevron {
  flex-shrink: 0;
  color: #b3b6c6;
  transition: transform 150ms ease, color 150ms ease;
}

.pending-row:hover .pending-chevron {
  color: #6366f1;
  transform: translateX(2px);
}

.pending-empty {
  display: flex;
  min-height: 150px;
  flex: 1;
  align-items: center;
  justify-content: center;
  gap: 7px;
  color: #686c83;
  font-size: 12px;
  text-align: center;
}

@media (max-width: 639px) {
  .pending-card {
    padding-right: 16px;
    padding-left: 16px;
  }

  .pending-row {
    gap: 10px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .pending-row,
  .pending-chevron {
    transition: none;
  }
}
</style>

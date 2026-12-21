<script setup lang="ts">
import { ref } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowRight, ChevronRight } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { dashboardIconMap } from '@/lib/icons'
import type { AccentTone, PendingAction } from '@/types/dashboard'

defineProps<{
  actions: PendingAction[]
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
    card.querySelector<HTMLElement>('[data-first-action="true"]')?.focus({ preventScroll: true })
  }, reducedMotion ? 0 : 280)
}

defineExpose({ focusFirstAction })
</script>

<template>
  <section ref="cardRef" class="surface-card pending-card" aria-labelledby="pending-actions-title" tabindex="-1">
    <div class="pending-header">
      <div class="pending-heading-row">
        <h2 id="pending-actions-title" class="section-title">需要你处理</h2>
        <span class="pending-count" :aria-label="`${actions.length} 项待处理事务`">{{ actions.length }}</span>
      </div>
      <RouterLink to="/applications" class="section-link">
        查看全部
        <ArrowRight :size="12" :stroke-width="1.8" aria-hidden="true" />
      </RouterLink>
    </div>

    <ul class="pending-list">
      <li v-for="(action, index) in actions" :key="action.id" class="pending-list__item">
        <RouterLink
          :to="action.to"
          class="pending-row"
          :data-first-action="index === 0 ? 'true' : undefined"
        >
          <span class="pending-icon" :class="iconToneClasses[action.iconTone]" aria-hidden="true">
            <component :is="dashboardIconMap[action.icon]" :size="17" :stroke-width="1.8" />
          </span>
          <span class="pending-copy">
            <span class="pending-title">{{ action.title }}</span>
            <span class="pending-desc">{{ action.description }}</span>
          </span>
          <Badge :variant="action.statusTone">{{ action.statusLabel }}</Badge>
          <ChevronRight :size="15" :stroke-width="1.8" class="pending-chevron" aria-hidden="true" />
          <span class="sr-only">，查看详情</span>
        </RouterLink>
      </li>
    </ul>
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

.pending-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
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
  color: #2c2d44;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.005em;
}

.pending-desc {
  display: block;
  margin: 1px 0 0;
  color: #686c83;
  font-size: 12px;
  line-height: 1.45;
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

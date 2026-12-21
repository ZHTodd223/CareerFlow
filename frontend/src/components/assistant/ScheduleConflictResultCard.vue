<script setup lang="ts">
import { AlertCircle, CalendarClock, Clock3, Lightbulb } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { ScheduleConflictBlock } from '@/types/assistant'

defineProps<{
  block: ScheduleConflictBlock
}>()
</script>

<template>
  <section class="result-card" :aria-label="block.title || '日程冲突结果'">
    <div class="result-card__header">
      <span class="result-card__icon" aria-hidden="true">
        <CalendarClock :size="17" :stroke-width="1.8" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="result-card__eyebrow">{{ block.eyebrow || (IS_MOCK_ASSISTANT ? '结构化结果 · 演示' : '结构化结果') }}</p>
        <h3 class="result-card__title">{{ block.title || '日程冲突检查' }}</h3>
      </div>
      <Badge :variant="block.badgeVariant || 'rose'" class="shrink-0">{{ block.badge || '发现冲突' }}</Badge>
    </div>

    <div v-if="block.conflicts.length" class="conflict-list">
      <article v-for="conflict in block.conflicts" :key="conflict.id" class="conflict-item">
        <h4 class="conflict-item__title"><AlertCircle :size="15" :stroke-width="1.9" aria-hidden="true" />{{ conflict.title }}</h4>

        <ul class="conflict-item__items" aria-label="冲突事项">
          <li v-for="item in conflict.items" :key="item">{{ item }}</li>
        </ul>

        <p class="conflict-item__time">
          <Clock3 :size="13" :stroke-width="1.8" aria-hidden="true" />
          <span class="conflict-item__time-label">时间区间</span>
          <span>{{ conflict.timeRange }}</span>
        </p>

        <div class="conflict-item__suggestion">
          <Lightbulb :size="15" :stroke-width="1.8" aria-hidden="true" />
          <div>
            <p class="conflict-item__suggestion-label">处理建议</p>
            <p class="conflict-item__suggestion-text">{{ conflict.suggestion }}</p>
          </div>
        </div>
      </article>
    </div>
    <div v-else-if="block.slots?.length" class="conflict-list">
      <p v-if="block.windowText" class="slot-window">{{ block.windowText }}</p>
      <article v-for="slot in block.slots" :key="slot.id" class="conflict-item">
        <h4 class="conflict-item__title"><Clock3 :size="15" :stroke-width="1.9" aria-hidden="true" />空闲时段</h4>
        <p class="conflict-item__time">
          <span class="conflict-item__time-label">时间区间</span>
          <span>{{ slot.start }} 至 {{ slot.end }}</span>
        </p>
        <p class="conflict-item__time"><span class="conflict-item__time-label">实际时长</span><span>{{ Math.round(slot.durationSeconds / 60) }} 分钟（{{ slot.durationSeconds }} 秒）</span></p>
      </article>
    </div>
    <p v-else class="result-card__empty">{{ block.emptyMessage || '没有符合条件的日程结果。' }}</p>

    <p class="result-card__note">{{ block.note || (IS_MOCK_ASSISTANT ? '仅提供演示建议，不会自动修改任何日程；所有调整都需要由你确认后手动处理。' : '结果来自真实日程工具；系统不会自动创建、移动或删除任何日程。') }}</p>
  </section>
</template>

<style scoped>
.result-card {
  padding: 15px 16px 14px;
  border: 1px solid #e1e2fa;
  border-radius: 12px;
  background: #f4f3ff;
}

.result-card__header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.result-card__icon {
  display: flex;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  background: #ffffff;
  color: #5b60d3;
  box-shadow: 0 1px 2px rgba(60, 62, 112, 0.05);
}

.result-card__eyebrow {
  margin: 0;
  color: #62668d;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.4;
}

.result-card__title {
  margin: 1px 0 0;
  color: #2d2f4c;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.01em;
}

.conflict-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 12px;
}

.conflict-item {
  padding: 12px 13px;
  border: 1px solid #e5e7f5;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.9);
}

.conflict-item__title {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin: 0;
  color: #2a2c48;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.5;
}

.conflict-item__title > svg {
  flex-shrink: 0;
  margin-top: 2px;
  color: #9b3f4b;
}

.conflict-item__items {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin: 9px 0 0;
  padding: 0;
  list-style: none;
}

.conflict-item__items li {
  position: relative;
  padding-left: 11px;
  color: #3f425f;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.55;
}

.conflict-item__items li::before {
  position: absolute;
  top: 8px;
  left: 1px;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: #6570cf;
  content: "";
}

.conflict-item__time {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 9px 0 0;
  color: #444863;
  font-size: 12px;
  line-height: 1.6;
}

.conflict-item__time > svg {
  flex-shrink: 0;
  margin-top: 3px;
  color: #62668d;
}

.conflict-item__time-label {
  color: #62668d;
  font-weight: 500;
  white-space: nowrap;
}

.conflict-item__suggestion {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 10px;
  padding: 9px 10px;
  border: 1px solid #f0e4ca;
  border-radius: 8px;
  background: #fffaf1;
  color: #795b28;
}

.conflict-item__suggestion > svg {
  flex-shrink: 0;
  margin-top: 2px;
  color: #8a5a12;
}

.conflict-item__suggestion-label {
  margin: 0;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.5;
}

.conflict-item__suggestion-text {
  margin: 2px 0 0;
  color: #66502d;
  font-size: 11.5px;
  line-height: 1.65;
}

.result-card__note {
  margin: 11px 0 0;
  color: #626780;
  font-size: 11px;
  line-height: 1.65;
}

.slot-window {
  margin: 0;
  color: #626780;
  font-size: 11px;
  line-height: 1.55;
}

.result-card__empty {
  margin: 12px 0 0;
  color: #626780;
  font-size: 12px;
  line-height: 1.65;
}

@media (max-width: 639px) {
  .result-card {
    padding: 13px 13px 12px;
  }

  .conflict-item {
    padding: 11px;
  }

  .conflict-item__time {
    flex-wrap: wrap;
  }
}
</style>

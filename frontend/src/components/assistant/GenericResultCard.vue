<script setup lang="ts">
import { Badge } from '@/components/ui/badge'
import type { StructuredResultBlock } from '@/types/assistant'

defineProps<{ block: StructuredResultBlock }>()
</script>

<template>
  <section class="generic-card" :aria-label="block.title">
    <div class="generic-card__header">
      <div class="min-w-0 flex-1">
        <p class="generic-card__eyebrow">{{ block.eyebrow || '结构化结果' }}</p>
        <h3 class="generic-card__title">{{ block.title }}</h3>
      </div>
      <Badge v-if="block.badge" :variant="block.badgeVariant || 'brand'" class="shrink-0">{{ block.badge }}</Badge>
    </div>

    <div v-if="block.items.length" class="generic-card__items">
      <article v-for="item in block.items" :key="item.id" class="generic-item">
        <h4 class="generic-item__title">{{ item.title }}</h4>
        <p v-if="item.subtitle" class="generic-item__subtitle">{{ item.subtitle }}</p>
        <ul v-if="item.lines.length" class="generic-item__lines">
          <li v-for="line in item.lines" :key="line">{{ line }}</li>
        </ul>
      </article>
    </div>
    <p v-else class="generic-card__empty">{{ block.emptyMessage || '本次查询没有返回结果。' }}</p>

    <p v-if="block.note" class="generic-card__note">{{ block.note }}</p>
  </section>
</template>

<style scoped>
.generic-card {
  padding: 15px 16px 14px;
  border: 1px solid #e3e6f1;
  border-radius: 12px;
  background: #f8f9fd;
}
.generic-card__header { display: flex; align-items: center; gap: 10px; }
.generic-card__eyebrow { margin: 0; color: #62668d; font-size: 10.5px; font-weight: 500; line-height: 1.4; }
.generic-card__title { margin: 1px 0 0; color: #2d2f4c; font-size: 14px; font-weight: 600; line-height: 1.4; letter-spacing: -0.01em; }
.generic-card__items { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.generic-item { padding: 10px 12px; border: 1px solid #e5e8f2; border-radius: 9px; background: #ffffff; }
.generic-item__title { margin: 0; color: #2a2c48; font-size: 13px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.generic-item__subtitle { margin: 2px 0 0; color: #626780; font-size: 11.5px; line-height: 1.5; }
.generic-item__lines { display: flex; flex-direction: column; gap: 3px; margin: 6px 0 0; padding: 0 0 0 14px; color: #4b4f69; font-size: 11.5px; line-height: 1.6; }
.generic-item__lines li { overflow-wrap: anywhere; }
.generic-card__empty { margin: 12px 0 0; color: #626780; font-size: 12px; line-height: 1.65; }
.generic-card__note { margin: 11px 0 0; color: #626780; font-size: 11px; line-height: 1.65; overflow-wrap: anywhere; }
@media (max-width: 639px) { .generic-card { padding: 13px 13px 12px; } }
</style>
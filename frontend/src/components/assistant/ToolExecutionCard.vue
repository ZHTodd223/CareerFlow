<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, ChevronDown, CircleAlert, LoaderCircle, ShieldAlert } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { assistantIconMap } from '@/lib/icons'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { ToolRunBlock } from '@/types/assistant'

const props = defineProps<{
  block: ToolRunBlock
  authorizationStatus?: string
}>()

const expanded = ref(false)

const statusMeta = computed(() => {
  if (props.block.status === 'running') {
    return { label: '执行中', variant: 'brand' as const }
  }
  if (props.block.status === 'denied') {
    const state = props.authorizationStatus ?? props.block.authorizationState
    if (state === 'denied') return { label: '已拒绝 · 未执行', variant: 'rose' as const }
    if (state === 'authorized') return { label: '已授权 · 上次未执行', variant: 'amber' as const }
    return { label: '等待授权 · 未执行', variant: 'amber' as const }
  }
  if (props.block.status === 'failed') {
    return { label: '失败', variant: 'rose' as const }
  }
  return { label: '已完成', variant: 'teal' as const }
})
</script>

<template>
  <div class="tool-card" :class="`is-${block.status}`">
    <button
      type="button"
      class="tool-card__header"
      :aria-expanded="expanded"
      :aria-label="`${block.name}，${statusMeta.label}，${expanded ? '收起详情' : '展开详情'}`"
      @click="expanded = !expanded"
    >
      <span class="tool-card__icon" aria-hidden="true">
        <component :is="assistantIconMap[block.icon]" :size="15" :stroke-width="1.8" />
      </span>
      <span class="tool-card__title">{{ block.name }}</span>
      <Badge :variant="statusMeta.variant" class="tool-card__status">
        <LoaderCircle v-if="block.status === 'running'" :size="11" class="animate-spin" aria-hidden="true" />
        <ShieldAlert v-else-if="block.status === 'denied'" :size="11" aria-hidden="true" />
        <CircleAlert v-else-if="block.status === 'failed'" :size="11" aria-hidden="true" />
        <Check v-else :size="11" :stroke-width="2.2" aria-hidden="true" />
        {{ statusMeta.label }}
      </Badge>
      <ChevronDown :size="14" :stroke-width="1.8" class="tool-card__chevron" :class="{ 'is-open': expanded }" aria-hidden="true" />
    </button>

    <p class="tool-card__summary">{{ block.summary }}</p>

    <div v-if="expanded" class="tool-card__details">
      <p class="m-0">{{ block.description }}</p>
      <p v-if="block.error" class="m-0 text-[#9B3F4B]">异常详情：{{ block.error }}</p>
      <p class="m-0 text-[#686C83]">
        {{ IS_MOCK_ASSISTANT ? '本工具为演示模式，不访问真实招聘平台、邮箱或其他外部系统。' : '本卡片由后端真实工具事件驱动；工具遵循现有权限与只读/草稿边界。' }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.tool-card {
  overflow: hidden;
  border: 1px solid #e3e6f1;
  border-radius: 10px;
  background: #ffffff;
}

.tool-card.is-running {
  border-color: #d8dcf8;
}

.tool-card.is-failed {
  border-color: #f0d6da;
}

.tool-card.is-denied {
  border-color: #f3d9b1;
}

.tool-card.is-denied .tool-card__icon {
  background: #fff8ec;
  color: #b26a16;
}

.tool-card__header {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 8px;
  padding: 9px 11px 7px;
  background: transparent;
  color: #383b56;
  font-family: inherit;
  text-align: left;
  outline: none;
}

.tool-card__header:hover {
  background: #fbfcff;
}

.tool-card__header:focus-visible {
  border-radius: 8px;
  box-shadow: inset 0 0 0 2px rgba(99, 102, 241, 0.35);
}

.tool-card__icon {
  display: inline-flex;
  width: 22px;
  height: 22px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  background: #f0f2fb;
  color: #656a93;
}

.tool-card.is-failed .tool-card__icon {
  background: #fff0f2;
  color: #9b3f4b;
}

.tool-card__title {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tool-card__status {
  flex-shrink: 0;
  gap: 4px;
}

.tool-card__chevron {
  flex-shrink: 0;
  color: #8b8fa5;
  transition: transform 150ms ease;
}

.tool-card__chevron.is-open {
  transform: rotate(180deg);
}

.tool-card__summary {
  margin: 0;
  padding: 0 11px 9px 41px;
  color: #626780;
  font-size: 11.5px;
  line-height: 1.55;
}

.tool-card__details {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px 11px 10px 41px;
  border-top: 1px solid #eef0f5;
  background: #fbfcff;
  color: #666b83;
  font-size: 11.5px;
  line-height: 1.6;
}

@media (max-width: 639px) {
  .tool-card__summary {
    padding-left: 11px;
  }

  .tool-card__details {
    padding-left: 11px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .tool-card__chevron {
    transition: none;
  }
}
</style>

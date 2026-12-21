<script setup lang="ts">
import { CheckCircle2, CircleHelp, FileText } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { MaterialDraftBlock } from '@/types/assistant'

defineProps<{
  block: MaterialDraftBlock
}>()
</script>

<template>
  <section class="result-card" :aria-label="block.title || '材料草稿结果'">
    <div class="result-card__header">
      <span class="result-card__icon" aria-hidden="true">
        <FileText :size="17" :stroke-width="1.8" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="result-card__eyebrow">{{ block.eyebrow || (IS_MOCK_ASSISTANT ? '结构化结果 · 演示' : '结构化结果') }}</p>
        <h3 class="result-card__title">{{ block.title || '材料草稿结果' }}</h3>
      </div>
      <Badge :variant="block.badgeVariant || 'amber'" class="shrink-0">{{ block.badge || '未保存' }}</Badge>
    </div>

    <dl class="material-meta">
      <div>
        <dt>材料类型</dt>
        <dd>{{ block.materialType }}</dd>
      </div>
      <div>
        <dt>版本</dt>
        <dd>{{ block.version }}</dd>
      </div>
    </dl>

    <blockquote class="material-preview">{{ block.preview }}</blockquote>

    <div class="material-columns">
      <div>
        <p class="material-columns__heading">事实依据</p>
        <ul class="material-list is-basis">
          <li v-for="basis in block.factualBasis" :key="basis">
            <CheckCircle2 :size="13" :stroke-width="1.9" aria-hidden="true" />
            <span>{{ basis }}</span>
          </li>
        </ul>
      </div>
      <div>
        <p class="material-columns__heading">待核对内容</p>
        <ul class="material-list is-check">
          <li v-for="check in block.itemsToVerify" :key="check">
            <CircleHelp :size="13" :stroke-width="1.9" aria-hidden="true" />
            <span>{{ check }}</span>
          </li>
        </ul>
      </div>
    </div>

    <p class="result-card__note">{{ block.note || (IS_MOCK_ASSISTANT ? '草稿仅基于本次对话已授权的数据生成，尚未保存、导出或用于真实投递。' : '草稿来自真实材料工具，尚未确认、导出或用于投递；请核对事实依据与待核对项。') }}</p>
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

.material-meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 20px;
  margin: 12px 0 0;
  padding: 10px 12px;
  border: 1px solid #e5e7f5;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.86);
}

.material-meta dt {
  margin: 0;
  color: #62668d;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.4;
}

.material-meta dd {
  margin: 4px 0 0;
  color: #30334e;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.5;
}

.material-preview {
  margin: 10px 0 0;
  padding: 10px 12px;
  border: 1px solid #e6e8f4;
  border-left: 2px solid #a8aff4;
  border-radius: 0 9px 9px 0;
  background: rgba(255, 255, 255, 0.84);
  color: #4a4e6b;
  font-size: 12px;
  line-height: 1.8;
}

.material-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 20px;
  margin-top: 11px;
}

.material-columns__heading {
  margin: 0;
  color: #62668d;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.5;
}

.material-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 5px 0 0;
  padding: 0;
  list-style: none;
}

.material-list li {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  color: #4a4e69;
  font-size: 11.5px;
  line-height: 1.65;
}

.material-list li > svg {
  flex-shrink: 0;
  margin-top: 3px;
}

.material-list.is-basis li > svg {
  color: #087f6c;
}

.material-list.is-check li > svg {
  color: #8a5a12;
}

.result-card__note {
  margin: 11px 0 0;
  color: #626780;
  font-size: 11px;
  line-height: 1.65;
}

@media (max-width: 639px) {
  .result-card {
    padding: 13px 13px 12px;
  }

  .material-columns {
    grid-template-columns: 1fr;
    gap: 10px;
  }

  .material-meta {
    gap: 8px 12px;
  }
}
</style>

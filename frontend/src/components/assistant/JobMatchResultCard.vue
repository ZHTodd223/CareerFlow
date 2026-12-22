<script setup lang="ts">
import { BriefcaseBusiness, CheckCircle2, CircleHelp, MapPin } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { JobMatchBlock } from '@/types/assistant'

defineProps<{
  block: JobMatchBlock
}>()
</script>

<template>
  <section class="result-card" :aria-label="block.title || '岗位匹配结果'">
    <div class="result-card__header">
      <span class="result-card__icon" aria-hidden="true">
        <BriefcaseBusiness :size="17" :stroke-width="1.8" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="result-card__eyebrow">{{ block.eyebrow || (IS_MOCK_ASSISTANT ? '结构化结果 · 演示' : '结构化结果') }}</p>
        <h3 class="result-card__title">{{ block.title || '岗位匹配结果' }}</h3>
      </div>
      <Badge :variant="block.badgeVariant || 'amber'" class="shrink-0">{{ block.badge || '待核对' }}</Badge>
    </div>

    <div class="job-list">
      <article v-for="item in block.items" :key="item.id" class="job-item">
        <div class="job-item__heading">
          <div class="min-w-0">
            <h4 class="job-item__title">{{ item.title }}</h4>
            <p class="job-item__meta">
              <span>{{ item.company }}</span>
              <span class="inline-flex items-center gap-1"><MapPin :size="12" :stroke-width="1.8" aria-hidden="true" />{{ item.location }}</span>
            </p>
          </div>
        </div>

        <div v-if="item.skills.length" class="job-item__skills" aria-label="硬性条件与要求">
          <span class="job-item__field-label">技能要求</span>
          <span v-for="skill in item.skills" :key="skill" class="skill-chip">{{ skill }}</span>
        </div>

        <div class="job-item__columns">
          <div>
            <p class="job-item__field-label">匹配依据</p>
            <ul class="job-item__list is-basis">
              <li v-for="basis in item.basis" :key="basis">
                <CheckCircle2 :size="13" :stroke-width="1.9" aria-hidden="true" />
                <span>{{ basis }}</span>
              </li>
            </ul>
          </div>
          <div>
            <p class="job-item__field-label">待核对条件</p>
            <ul class="job-item__list is-check">
              <li v-for="check in item.checks" :key="check">
                <CircleHelp :size="13" :stroke-width="1.9" aria-hidden="true" />
                <span>{{ check }}</span>
              </li>
            </ul>
          </div>
        </div>
      </article>
    </div>

    <p class="result-card__note">{{ block.note || (IS_MOCK_ASSISTANT ? '以上为演示匹配依据，不含真实匹配分数；请以岗位原文件与你的核实结果为准。' : '以上依据来自真实匹配工具输出；请以岗位原文件与你的核实结果为准。') }}</p>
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

.job-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 12px;
}

.job-item {
  padding: 12px 13px 12px;
  border: 1px solid #e5e7f5;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.88);
}

.job-item__title {
  margin: 0;
  color: #2a2c48;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.45;
}

.job-item__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin: 3px 0 0;
  color: #626780;
  font-size: 11.5px;
  line-height: 1.55;
}

.job-item__skills {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
}

.job-item__field-label {
  margin: 0;
  color: #62668d;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.6;
}

.job-item__skills .job-item__field-label {
  margin-right: 2px;
}

.skill-chip {
  display: inline-flex;
  padding: 3px 8px;
  border-radius: 6px;
  background: #f0f2fb;
  color: #50557e;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.35;
}

.job-item__columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 18px;
  margin-top: 10px;
}

.job-item__list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 4px 0 0;
  padding: 0;
  list-style: none;
}

.job-item__list li {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  color: #4b4f69;
  font-size: 11.5px;
  line-height: 1.6;
}

.job-item__list li > svg {
  flex-shrink: 0;
  margin-top: 3px;
}

.job-item__list.is-basis li > svg {
  color: #087f6c;
}

.job-item__list.is-check li > svg {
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

  .job-item {
    padding: 11px 11px 11px;
  }

  .job-item__columns {
    grid-template-columns: 1fr;
    gap: 10px;
  }
}
</style>

<script setup lang="ts">
import { computed } from "vue";
import { ArrowRight, Flag } from "lucide-vue-next";
import {
  JOURNEY_STAGE_DEFINITIONS,
  summaryStageCount,
  type JourneyStageKey,
} from "@/lib/applications";
import type { ApplicationSummary } from "@/types/applications";

const props = defineProps<{
  summary: ApplicationSummary;
  activeStage: JourneyStageKey;
}>();
const emit = defineEmits<{ select: [stage: JourneyStageKey] }>();

const nodePositions: Record<string, { x: number; y: number }> = {
  draft: { x: 12, y: 63 },
  submitted: { x: 31, y: 51 },
  written_test: { x: 50, y: 57 },
  interviewing: { x: 69, y: 41 },
  offered: { x: 88, y: 31 },
};

const stages = computed(() => JOURNEY_STAGE_DEFINITIONS.map((stage) => ({
  ...stage,
  count: summaryStageCount(props.summary, stage.key),
  displayCount: stage.key === "written_test"
    ? "—"
    : String(summaryStageCount(props.summary, stage.key)),
  position: nodePositions[stage.key],
})));

const closedCount = computed(() => summaryStageCount(props.summary, "closed"));
</script>

<template>
  <section class="journey-panel" aria-label="求职进程曲线">
    <div class="journey-heading">
      <div>
        <p class="journey-eyebrow">求职阶段分布</p>
        <h2 class="journey-title">把现在的位置看清楚，再决定下一步</h2>
      </div>
      <span class="journey-note">仅表示当前状态分布，不代表转化率或成功概率</span>
    </div>

    <div class="journey-track" role="group" aria-label="五个求职阶段">
      <svg class="journey-svg" viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
        <path
          d="M 120 128 C 190 128 245 103 310 103 C 375 103 435 115 500 115 C 565 115 625 83 690 83 C 755 83 820 62 880 62"
          fill="none"
          stroke="#EEF0FF"
          stroke-width="13"
          stroke-linecap="round"
          vector-effect="non-scaling-stroke"
        />
        <path
          d="M 120 128 C 190 128 245 103 310 103 C 375 103 435 115 500 115 C 565 115 625 83 690 83 C 755 83 820 62 880 62"
          fill="none"
          stroke="#BFC4FC"
          stroke-width="3"
          stroke-dasharray="1 9"
          stroke-linecap="round"
          vector-effect="non-scaling-stroke"
        />
      </svg>

      <button
        v-for="stage in stages"
        :key="stage.key"
        type="button"
        class="journey-node"
        :class="[
          { 'is-active': activeStage === stage.key, 'is-unsupported': stage.key === 'written_test' },
        ]"
        :style="{ left: `${stage.position.x}%`, top: `${stage.position.y}%` }"
        :aria-pressed="activeStage === stage.key"
        :aria-label="stage.key === 'written_test' ? `笔试：${stage.hint}` : `${stage.label}：${stage.count} 条记录。${stage.hint}`"
        @click="emit('select', stage.key)"
      >
        <span class="journey-node__circle" aria-hidden="true">{{ stage.displayCount }}</span>
        <span class="journey-node__label">{{ stage.label }}</span>
        <span v-if="stage.key === 'written_test'" class="journey-node__flag">暂未独立统计</span>
      </button>
    </div>

    <div class="journey-foot">
      <p>
        <ArrowRight :size="13" :stroke-width="1.8" aria-hidden="true" />
        <span>点选阶段查看行动清单；“笔试”暂未独立统计，不以 0 误报。</span>
      </p>
      <button
        type="button"
        class="journey-ended"
        :class="{ 'is-active': activeStage === 'closed' }"
        :aria-pressed="activeStage === 'closed'"
        @click="emit('select', 'closed')"
      >
        <Flag :size="13" :stroke-width="1.8" aria-hidden="true" />
        结束记录 <strong>{{ closedCount }}</strong>
      </button>
    </div>
  </section>
</template>

<style scoped>
.journey-panel {
  border: 1px solid #e7e9f2;
  border-radius: 14px;
  background: #ffffff;
  padding: 18px 22px 14px;
  overflow: hidden;
  box-shadow: 0 8px 24px rgba(49, 50, 88, 0.03);
}
.journey-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
}
.journey-eyebrow {
  margin: 0;
  color: #6366f1;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.08em;
}
.journey-title {
  margin: 4px 0 0;
  color: #242438;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.01em;
}
.journey-note {
  max-width: 290px;
  color: #8a8ea4;
  font-size: 11px;
  line-height: 1.6;
  text-align: right;
}
.journey-track {
  position: relative;
  height: 208px;
  margin-top: 6px;
}
.journey-svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
}
.journey-node {
  position: absolute;
  display: flex;
  width: clamp(64px, 8.5vw, 96px);
  min-height: 82px;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #62677f;
  outline: none;
  transform: translate(-50%, -50%);
  transition: color 150ms ease;
}
.journey-node__circle {
  display: flex;
  width: 46px;
  height: 46px;
  align-items: center;
  justify-content: center;
  border: 1.5px solid #d5d9f0;
  border-radius: 999px;
  background: #ffffff;
  color: #555a78;
  font-size: 17px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  box-shadow: 0 5px 16px rgba(57, 59, 106, 0.08);
  transition: transform 160ms ease, background-color 160ms ease, border-color 160ms ease, color 160ms ease, box-shadow 160ms ease;
}
.journey-node:hover .journey-node__circle {
  border-color: #b8bdf6;
  transform: translateY(-2px);
}
.journey-node:focus-visible .journey-node__circle {
  box-shadow: 0 0 0 4px rgba(99, 102, 241, 0.18);
}
.journey-node.is-active {
  color: #4f46e5;
}
.journey-node.is-active .journey-node__circle {
  border-color: #6366f1;
  background: #6366f1;
  color: #ffffff;
  box-shadow: 0 10px 22px rgba(99, 102, 241, 0.28);
}
.journey-node.is-unsupported .journey-node__circle {
  border-style: dashed;
  background: #fafafe;
  color: #858aa1;
}
.journey-node.is-unsupported.is-active .journey-node__circle {
  border-style: solid;
  background: #777bf0;
  color: #ffffff;
}
.journey-node__label {
  color: inherit;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.3;
  white-space: nowrap;
}
.journey-node__flag {
  margin-top: -4px;
  border: 1px solid #e4e6f2;
  border-radius: 999px;
  padding: 1px 5px;
  color: #9296aa;
  font-size: 8.5px;
  line-height: 1.4;
  white-space: nowrap;
}
.journey-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-top: 2px;
  padding-top: 11px;
  border-top: 1px solid #f0f1f7;
}
.journey-foot p {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
  color: #8a8ea4;
  font-size: 10.5px;
  line-height: 1.6;
}
.journey-foot p svg {
  flex-shrink: 0;
  margin-top: 2px;
}
.journey-ended {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 5px;
  border: 1px solid #e4e6f2;
  border-radius: 8px;
  padding: 5px 9px;
  background: #ffffff;
  color: #757a92;
  font-size: 11px;
  transition: border-color 150ms ease, background-color 150ms ease, color 150ms ease;
}
.journey-ended strong {
  color: #4b5070;
  font-weight: 650;
}
.journey-ended:hover, .journey-ended.is-active {
  border-color: #cdd1f5;
  background: #f6f7ff;
  color: #4f46e5;
}
.journey-ended.is-active strong {
  color: #4f46e5;
}
@media (max-width: 639px) {
  .journey-panel { padding: 14px 12px 12px; }
  .journey-heading { flex-direction: column; gap: 4px; }
  .journey-note { max-width: none; text-align: left; }
  .journey-title { font-size: 14px; }
  .journey-track { height: 174px; margin-top: 2px; }
  .journey-node { width: clamp(56px, 17.6vw, 74px); min-height: 72px; gap: 4px; }
  .journey-node__circle { width: 38px; height: 38px; font-size: 15px; }
  .journey-node__label { font-size: 11px; }
  .journey-node__flag { font-size: 8px; }
  .journey-foot { align-items: flex-start; flex-direction: column; gap: 8px; }
}
@media (prefers-reduced-motion: reduce) {
  .journey-node, .journey-node__circle, .journey-ended { transition: none; }
}
</style>

<script setup lang="ts">
import { computed } from 'vue'
import { Check } from 'lucide-vue-next'

const props = defineProps<{
  draftExists: boolean
  extracted: boolean
  confirmed: boolean
}>()

type StepState = 'done' | 'active' | 'pending'
const steps = computed<Array<{ label: string; state: StepState; hint: string }>>(() => [
  {
    label: '上传文件',
    state: props.draftExists ? 'done' : 'pending',
    hint: props.draftExists ? 'PDF 原文已解析' : '尚无草稿',
  },
  {
    label: 'AI 信息提取',
    state: !props.draftExists ? 'pending' : props.extracted ? 'done' : 'active',
    hint: props.extracted ? '结构化草稿已生成' : props.draftExists ? '等待明确授权' : '待上传',
  },
  {
    label: '人工核验',
    state: props.confirmed ? 'done' : props.extracted ? 'active' : 'pending',
    hint: props.confirmed ? '已由你核对认可' : props.extracted ? '请核对信息与原文证据' : '待提取后开始',
  },
  {
    label: '确认并使用',
    state: props.confirmed ? 'done' : 'pending',
    hint: props.confirmed ? '已生成不可变生效版本' : '确认后才会生效',
  },
])
</script>

<template>
  <section class="resume-steps surface-card" aria-label="简历核验流程">
    <ol>
      <li
        v-for="(step, index) in steps"
        :key="step.label"
        class="resume-step"
        :class="`is-${step.state}`"
      >
        <div class="step-main">
          <span class="step-marker" :aria-label="`${step.label}：${step.state === 'done' ? '已完成' : step.state === 'active' ? '进行中' : '未开始'}`">
            <Check v-if="step.state === 'done'" :size="13" :stroke-width="2.4" />
            <span v-else class="dot" aria-hidden="true" />
          </span>
          <div class="step-copy">
            <strong>{{ index + 1 }}. {{ step.label }}</strong>
            <span>{{ step.hint }}</span>
          </div>
        </div>
        <span v-if="index < steps.length - 1" class="step-line" aria-hidden="true" />
      </li>
    </ol>
  </section>
</template>

<style scoped>
.resume-steps { padding: 14px 18px; overflow-x: auto; }
.resume-steps ol {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  min-width: 640px;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}
.resume-step { display: flex; min-width: 0; align-items: flex-start; }
.step-main { display: flex; min-width: 0; flex: 0 0 auto; align-items: flex-start; gap: 9px; }
.step-marker {
  display: flex;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border: 1.5px solid #dfe2ee;
  border-radius: 999px;
  background: #ffffff;
  color: #ffffff;
}
.is-done .step-marker { border-color: #6a6de8; background: #6366f1; }
.is-active .step-marker { border-color: #8d90f0; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1); }
.is-active .dot { width: 7px; height: 7px; border-radius: 999px; background: #6366f1; }
.is-pending .step-marker { background: #f8f9fc; }
.is-pending .dot { width: 5px; height: 5px; border-radius: 999px; background: #c8ccda; }
.step-line {
  flex: 1 1 16px;
  min-width: 14px;
  height: 1px;
  margin: 11px 8px 0;
  background: repeating-linear-gradient(90deg, #d9ddeb 0, #d9ddeb 3px, transparent 3px, transparent 7px);
}
.is-done .step-line { background: #c9ccf7; }
.step-copy { display: grid; min-width: 0; flex: 0 0 auto; gap: 2px; }
.step-copy strong { color: #3d3f56; font-size: 11.5px; font-weight: 600; line-height: 1.45; white-space: nowrap; }
.is-active .step-copy strong { color: #4f53c8; }
.is-pending .step-copy strong { color: #7d8198; }
.step-copy span { color: #8a8ea4; font-size: 10px; line-height: 1.4; white-space: nowrap; }

@media (max-width: 760px) {
  .resume-steps { padding: 12px 14px; }
  .resume-steps ol { min-width: 680px; }
  .step-copy span { display: none; }
}
@media (max-width: 639px) {
  .resume-steps { overflow-x: visible; padding: 12px 13px; }
  .resume-steps ol {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    min-width: 0;
    gap: 8px 10px;
  }
  .step-main { flex: 1 1 auto; }
  .step-line { display: none; }
  .step-copy strong { font-size: 11px; line-height: 1.35; white-space: normal; }
}
</style>

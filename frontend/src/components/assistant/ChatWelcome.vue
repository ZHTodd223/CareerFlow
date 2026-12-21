<script setup lang="ts">
import { ArrowUpRight, FlaskConical, Sparkles } from 'lucide-vue-next'
import { QUICK_TASKS } from '@/data/assistant'
import { assistantIconMap } from '@/lib/icons'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { QuickTask } from '@/types/assistant'

const emit = defineEmits<{
  pick: [prompt: string]
}>()

const toneClasses: Record<QuickTask['tone'], string> = {
  indigo: 'bg-[#EEF0FF] text-[#6366F1]',
  teal: 'bg-[#E8F8F3] text-[#087F6C]',
  amber: 'bg-[#FFF4E0] text-[#8A5A12]',
  rose: 'bg-[#FFECEF] text-[#9B3F4B]',
}
</script>

<template>
  <div class="chat-welcome">
    <div class="welcome-icon" aria-hidden="true">
      <Sparkles :size="23" :stroke-width="1.7" />
    </div>
    <h2 class="welcome-title">今天，想从哪里开始？</h2>
    <p class="welcome-subtitle">让求职更有方向，从一个问题开始。</p>

    <div class="welcome-tasks" role="group" aria-label="快捷任务（仅填充输入框）">
      <button
        v-for="task in QUICK_TASKS"
        :key="task.id"
        type="button"
        class="welcome-task"
        @click="emit('pick', task.prompt)"
      >
        <span class="welcome-task__icon" :class="toneClasses[task.tone]" aria-hidden="true">
          <component :is="assistantIconMap[task.icon]" :size="17" :stroke-width="1.8" />
        </span>
        <span class="min-w-0 flex-1 text-left">
          <span class="welcome-task__title">{{ task.title }}</span>
          <span class="welcome-task__subtitle">{{ task.subtitle }}</span>
        </span>
        <ArrowUpRight :size="14" :stroke-width="1.7" class="welcome-task__arrow" aria-hidden="true" />
      </button>
    </div>

    <p class="welcome-demo-note">
      <FlaskConical v-if="IS_MOCK_ASSISTANT" :size="12" :stroke-width="1.8" aria-hidden="true" />
      <Sparkles v-else :size="12" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ IS_MOCK_ASSISTANT ? '演示模式：所有回复与操作均为本地 Mock 示例。' : '真实模式：回复来自后端真实 Agent，工具与授权由服务端校验。' }}</span>
    </p>
  </div>
</template>

<style scoped>
.chat-welcome {
  width: 100%;
  max-width: 660px;
  margin: 0 auto;
  padding: 4px 0;
  text-align: center;
}

.welcome-icon {
  display: inline-flex;
  width: 48px;
  height: 48px;
  align-items: center;
  justify-content: center;
  border: 1px solid #e0e3fb;
  border-radius: 14px;
  background: #eef0ff;
  color: #5b60d3;
}

.welcome-title {
  margin: 14px 0 0;
  color: #242438;
  font-size: 25px;
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.025em;
}

.welcome-subtitle {
  margin: 7px 0 0;
  color: #686c83;
  font-size: 13px;
  line-height: 1.65;
}

.welcome-tasks {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 24px;
  text-align: left;
}

.welcome-task {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 11px;
  padding: 13px 13px;
  border: 1px solid #e4e7f1;
  border-radius: 11px;
  background: #ffffff;
  font-family: inherit;
  text-align: left;
  outline: none;
  transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease, transform 150ms ease;
}

.welcome-task:hover {
  border-color: #cbd0f4;
  background: #fcfcff;
  box-shadow: 0 5px 16px rgba(48, 52, 100, 0.06);
  transform: translateY(-1px);
}

.welcome-task:focus-visible {
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.28);
}

.welcome-task__icon {
  display: flex;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
}

.welcome-task__title {
  display: block;
  overflow: hidden;
  color: #2d2f48;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.welcome-task__subtitle {
  display: block;
  margin-top: 2px;
  overflow: hidden;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.welcome-task__arrow {
  flex-shrink: 0;
  color: #9a9db1;
  transition: color 150ms ease, transform 150ms ease;
}

.welcome-task:hover .welcome-task__arrow {
  color: #565acc;
  transform: translate(1px, -1px);
}

.welcome-demo-note {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin: 19px 0 0;
  color: #686c83;
  font-size: 11px;
  line-height: 1.55;
}

@media (max-width: 639px) {
  .chat-welcome {
    padding: 0;
  }

  .welcome-title {
    font-size: 22px;
  }

  .welcome-tasks {
    grid-template-columns: 1fr;
    gap: 8px;
    margin-top: 20px;
  }

  .welcome-task {
    padding: 11px 12px;
  }

  .welcome-task__subtitle {
    white-space: normal;
  }
}

@media (prefers-reduced-motion: reduce) {
  .welcome-task,
  .welcome-task__arrow {
    transition: none;
  }
}
</style>

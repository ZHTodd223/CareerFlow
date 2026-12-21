<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { Button } from '@/components/ui/button'
import { takePendingAssistantPrompt } from '@/composables/useAssistantHandoff'
import { placeholderDefinitions, type PlaceholderDefinition } from '@/data/navigation'
import { navigationIconMap } from '@/lib/icons'

const route = useRoute()
const page = computed<PlaceholderDefinition>(() =>
  placeholderDefinitions[String(route.name)] ?? placeholderDefinitions.resume,
)
const isAssistant = computed(() => page.value.routeName === 'assistant')

const incomingPrompt = ref('')

// Consume the in-memory handoff when this placeholder is opened as the assistant page.
watch(
  () => page.value.routeName,
  (routeName) => {
    incomingPrompt.value = routeName === 'assistant' ? takePendingAssistantPrompt() : ''
  },
  { immediate: true },
)
</script>

<template>
  <div class="placeholder-wrap">
    <section class="surface-card placeholder-card">
      <span class="placeholder-icon" aria-hidden="true">
        <component :is="navigationIconMap[page.icon]" :size="22" :stroke-width="1.75" />
      </span>
      <p class="placeholder-eyebrow">模块准备中</p>
      <h2 class="placeholder-title">{{ page.title }}</h2>
      <p class="placeholder-description">{{ page.description }}</p>

      <div v-if="isAssistant && incomingPrompt" class="incoming-prompt">
        <p class="incoming-prompt__label">已带入的问题</p>
        <p class="incoming-prompt__question">“{{ incomingPrompt }}”</p>
        <p class="incoming-prompt__note">当前阶段未接入 AI 模型，不会生成模拟回复。</p>
      </div>

      <p v-else-if="isAssistant" class="assistant-note">
        当前阶段未接入 AI 模型。从首页发送的问题会带到这里，但不会生成模拟回复。
      </p>

      <Button variant="outline" as-child class="mt-5 h-9 rounded-[9px] px-4 text-[12px]">
        <RouterLink to="/">返回求职工作台</RouterLink>
      </Button>
    </section>
  </div>
</template>

<style scoped>
.placeholder-wrap {
  width: 100%;
  max-width: 1500px;
  margin: 0 auto;
  padding: 32px 28px 40px;
}

.placeholder-card {
  max-width: 620px;
  margin: 5vh auto 0;
  padding: 28px;
}

.placeholder-icon {
  display: flex;
  width: 44px;
  height: 44px;
  align-items: center;
  justify-content: center;
  border-radius: 12px;
  background: #eef0ff;
  color: #6366f1;
}

.placeholder-eyebrow {
  margin: 18px 0 0;
  color: #565acc;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: 0.1em;
}

.placeholder-title {
  margin: 6px 0 0;
  color: #242438;
  font-size: 23px;
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.025em;
}

.placeholder-description {
  margin: 9px 0 0;
  color: #686c83;
  font-size: 13px;
  line-height: 1.75;
}

.incoming-prompt {
  margin-top: 20px;
  padding: 14px 15px 13px;
  border: 1px solid #e5e7f3;
  border-radius: 11px;
  background: #f8f9fd;
}

.incoming-prompt__label {
  margin: 0;
  color: #62668d;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: 0.06em;
}

.incoming-prompt__question {
  margin: 7px 0 0;
  overflow-wrap: anywhere;
  color: #353750;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.65;
}

.incoming-prompt__note {
  margin: 8px 0 0;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.6;
}

.assistant-note {
  margin: 18px 0 0;
  color: #686c83;
  font-size: 12px;
  line-height: 1.7;
}

@media (max-width: 1179px) {
  .placeholder-wrap {
    padding: 24px;
  }
}

@media (max-width: 639px) {
  .placeholder-wrap {
    padding: 16px;
  }

  .placeholder-card {
    margin-top: 12px;
    padding: 22px;
  }

  .placeholder-title {
    font-size: 21px;
  }
}
</style>

<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { ArrowUp, ArrowUpRight, Sparkles } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { setPendingAssistantPrompt } from '@/composables/useAssistantHandoff'
import type { QuickCommand } from '@/types/dashboard'

const props = defineProps<{
  quickCommands: QuickCommand[]
}>()

const router = useRouter()
const prompt = ref('')
const inputRef = ref<InstanceType<typeof Input> | null>(null)

function applyQuickCommand(command: QuickCommand) {
  prompt.value = command.label
  void nextTick(() => {
    inputRef.value?.focus()
    inputRef.value?.select()
  })
}

function submitPrompt() {
  const value = prompt.value.trim()
  if (!value) {
    inputRef.value?.focus()
    return
  }
  setPendingAssistantPrompt(value)
  void router.push({ name: 'assistant' })
}
</script>

<template>
  <section class="ai-entry" aria-labelledby="ai-entry-title">
    <div class="ai-entry__content">
      <div class="ai-entry__header">
        <div class="flex min-w-0 items-center gap-2.5">
          <span class="ai-entry__icon" aria-hidden="true">
            <Sparkles :size="15" :stroke-width="1.9" />
          </span>
          <h2 id="ai-entry-title" class="m-0 text-[15px] font-semibold leading-[1.4] tracking-[-0.012em] text-[#2C2D4B]">
            今天需要什么帮助？
          </h2>
        </div>
        <RouterLink to="/assistant" class="ai-entry__link">
          打开助手
          <ArrowUpRight :size="13" :stroke-width="1.9" aria-hidden="true" />
        </RouterLink>
      </div>

      <form class="ai-entry__form" @submit.prevent="submitPrompt">
        <Input
          ref="inputRef"
          v-model="prompt"
          class="ai-entry__input"
          placeholder="让 OfferPilot 帮你处理求职事务…"
          aria-label="向 OfferPilot 提问"
          maxlength="300"
          autocomplete="off"
          enterkeyhint="send"
        />
        <Button
          type="submit"
          size="icon"
          class="ai-entry__send"
          :disabled="!prompt.trim()"
          aria-label="发送并前往 AI 助手"
        >
          <ArrowUp :size="17" :stroke-width="2" aria-hidden="true" />
        </Button>
      </form>

      <div class="ai-entry__commands" aria-label="快捷指令">
        <span class="ai-entry__commands-label">快捷指令</span>
        <button
          v-for="command in props.quickCommands"
          :key="command.id"
          type="button"
          class="ai-entry__chip"
          @click="applyQuickCommand(command)"
        >
          {{ command.label }}
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ai-entry {
  position: relative;
  overflow: hidden;
  padding: 15px 18px 14px;
  border: 1px solid #dfe2f7;
  border-radius: 14px;
  background: linear-gradient(108deg, #f2f0ff 0%, #ecebff 48%, #e5e9ff 100%);
  box-shadow: 0 1px 2px rgba(36, 36, 56, 0.02);
}

.ai-entry::after {
  position: absolute;
  top: -72px;
  right: 10%;
  width: 200px;
  height: 200px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(255, 255, 255, 0.58) 0%, rgba(255, 255, 255, 0) 68%);
  content: "";
  pointer-events: none;
}

.ai-entry__content {
  position: relative;
  z-index: 1;
}

.ai-entry__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.ai-entry__icon {
  display: flex;
  width: 32px;
  height: 32px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: #6366f1;
  color: #ffffff;
  box-shadow: 0 4px 12px rgba(99, 102, 241, 0.24);
}

.ai-entry__link {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 3px;
  border-radius: 5px;
  color: #5b5f96;
  font-size: 12px;
  font-weight: 500;
  line-height: 1;
  text-decoration: none;
  outline: none;
  transition: color 150ms ease;
}

.ai-entry__link:hover {
  color: #4f54d9;
}

.ai-entry__link:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.ai-entry__form {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 11px;
}

.ai-entry__input {
  height: 40px;
  min-width: 0;
  flex: 1;
  border-color: rgba(255, 255, 255, 0.9);
  background: rgba(255, 255, 255, 0.86);
  box-shadow: 0 1px 2px rgba(62, 64, 120, 0.04);
  font-size: 12.5px;
}

.ai-entry__input:hover {
  background: #ffffff;
}

.ai-entry__input::placeholder {
  color: #686c83;
  opacity: 1;
}

.ai-entry__send {
  width: 40px;
  height: 40px;
  flex-shrink: 0;
  border-radius: 10px;
  box-shadow: 0 4px 12px rgba(99, 102, 241, 0.22);
}

.ai-entry__send:disabled {
  box-shadow: none;
  opacity: 0.38;
}

.ai-entry__commands {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  margin-top: 9px;
}

.ai-entry__commands-label {
  margin-right: 2px;
  color: #62668d;
  font-size: 10.5px;
  line-height: 1;
}

.ai-entry__chip {
  height: 24px;
  padding: 0 10px;
  border: 1px solid rgba(211, 214, 246, 0.82);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.5);
  color: #585c86;
  font-family: inherit;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1;
  outline: none;
  transition: background-color 150ms ease, border-color 150ms ease, color 150ms ease;
}

.ai-entry__chip:hover {
  border-color: #c8ccf2;
  background: rgba(255, 255, 255, 0.9);
  color: #5054d0;
}

.ai-entry__chip:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

@media (max-width: 639px) {
  .ai-entry {
    padding-right: 16px;
    padding-left: 16px;
  }

  .ai-entry__input {
    font-size: 16px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .ai-entry__link,
  .ai-entry__chip {
    transition: none;
  }
}
</style>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ArrowUp, Plus, ShieldAlert, Square } from 'lucide-vue-next'
import { DATA_SCOPE_ORDER } from '@/data/assistant'

const props = defineProps<{
  sendDisabled?: boolean
  isGenerating: boolean
  isAwaitingAuthorization: boolean
  authorizedCount: number
}>()

const emit = defineEmits<{
  send: [prompt: string]
  stop: []
  openContext: []
}>()

const model = defineModel<string>({ default: '' })
const textareaRef = ref<HTMLTextAreaElement | null>(null)
const maxHeight = 156
const scopeCount = DATA_SCOPE_ORDER.length

const canSend = computed(() =>
  model.value.trim().length > 0 && !props.sendDisabled && !props.isGenerating && !props.isAwaitingAuthorization,
)

function resizeTextarea() {
  const el = textareaRef.value
  if (!el) return
  el.style.height = 'auto'
  const nextHeight = Math.min(el.scrollHeight, maxHeight)
  el.style.height = `${nextHeight}px`
  el.style.overflowY = el.scrollHeight > maxHeight ? 'auto' : 'hidden'
}

function submit() {
  if (props.isGenerating || !canSend.value) return
  emit('send', model.value.trim())
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey) return
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  submit()
}

watch(model, () => {
  void nextTick(resizeTextarea)
})

onMounted(resizeTextarea)

defineExpose({
  focus: () => textareaRef.value?.focus(),
  select: () => {
    textareaRef.value?.focus()
    textareaRef.value?.select()
  },
})
</script>

<template>
  <footer class="composer-area">
    <div class="composer-inner">
      <p v-if="isAwaitingAuthorization" class="composer-waiting" role="status">
        <ShieldAlert :size="13" :stroke-width="1.9" aria-hidden="true" />
        <span>有一个数据授权请求等待确认，处理后才能继续发送。</span>
      </p>

      <div class="composer-box">
        <textarea
          ref="textareaRef"
          v-model="model"
          rows="1"
          class="composer-input"
          placeholder="告诉 OfferPilot 你想做什么…"
          aria-label="输入消息"
          autocomplete="off"
          maxlength="4000"
          @input="resizeTextarea"
          @keydown="handleKeydown"
        />

        <button
          v-if="isGenerating"
          type="button"
          class="composer-send composer-send--stop"
          aria-label="请求停止生成"
          title="请求停止生成（协作式）"
          @click="emit('stop')"
        >
          <Square :size="13" fill="currentColor" stroke-width="0" aria-hidden="true" />
        </button>
        <button
          v-else
          type="button"
          class="composer-send"
          :disabled="!canSend"
          aria-label="发送消息"
          @click="submit"
        >
          <ArrowUp :size="17" :stroke-width="2" aria-hidden="true" />
        </button>
      </div>

      <div class="composer-footer">
        <button
          type="button"
          class="composer-context"
          :aria-label="`上下文与授权，已授权 ${authorizedCount} / ${scopeCount} 项`"
          @click="emit('openContext')"
        >
          <Plus :size="13" :stroke-width="1.9" aria-hidden="true" />
          <span>上下文与授权</span>
          <span class="composer-context__count">{{ authorizedCount }}/{{ scopeCount }}</span>
        </button>
        <p class="composer-disclaimer">AI 生成内容可能存在误差，重要操作需由你确认。</p>
      </div>
    </div>
  </footer>
</template>

<style scoped>
.composer-area {
  flex-shrink: 0;
  padding: 0 24px 11px;
  background: #ffffff;
}

.composer-inner {
  width: 100%;
  max-width: 880px;
  margin: 0 auto;
}

.composer-waiting {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 8px;
  padding: 7px 10px;
  border: 1px solid #f0e2c6;
  border-radius: 8px;
  background: #fffaf1;
  color: #795b28;
  font-size: 11.5px;
  line-height: 1.5;
}

.composer-box {
  display: flex;
  align-items: flex-end;
  gap: 10px;
  padding: 10px 10px 10px 15px;
  border: 1px solid #dfe2ef;
  border-radius: 15px;
  background: #ffffff;
  box-shadow: 0 5px 20px rgba(35, 36, 70, 0.055);
  transition: border-color 150ms ease, box-shadow 150ms ease;
}

.composer-box:focus-within {
  border-color: #b9bef3;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.08), 0 5px 20px rgba(35, 36, 70, 0.055);
}

.composer-input {
  min-width: 0;
  min-height: 25px;
  max-height: 156px;
  flex: 1;
  padding: 1px 0;
  overflow-y: hidden;
  border: 0;
  background: transparent;
  color: #2d304a;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.7;
  outline: none;
  resize: none;
}

.composer-input::placeholder {
  color: #686c83;
  opacity: 1;
}

.composer-send {
  display: flex;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: #6366f1;
  color: #ffffff;
  box-shadow: 0 4px 11px rgba(99, 102, 241, 0.22);
  outline: none;
  transition: background-color 150ms ease, box-shadow 150ms ease, opacity 150ms ease;
}

.composer-send:hover:not(:disabled) {
  background: #5558e3;
}

.composer-send:focus-visible {
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.28);
}

.composer-send:disabled {
  background: #b9bdf4;
  box-shadow: none;
  cursor: not-allowed;
}

.composer-send--stop {
  background: #565acc;
}

.composer-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-top: 8px;
  padding: 0 3px;
}

.composer-context {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 5px;
  padding: 3px 5px;
  border-radius: 6px;
  background: transparent;
  color: #5e6283;
  font-family: inherit;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.5;
  outline: none;
  transition: color 150ms ease, background-color 150ms ease;
}

.composer-context:hover {
  background: #f2f3fb;
  color: #464ab9;
}

.composer-context:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.composer-context__count {
  padding: 2px 5px;
  border-radius: 5px;
  background: #eef0ff;
  color: #4f54c8;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.composer-disclaimer {
  margin: 0;
  color: #686c83;
  font-size: 11px;
  line-height: 1.55;
  text-align: right;
}

@media (max-width: 639px) {
  .composer-area {
    padding: 0 12px 10px;
  }

  .composer-box {
    padding: 9px 8px 9px 13px;
  }

  .composer-input {
    font-size: 16px;
  }

  .composer-footer {
    flex-wrap: wrap;
    gap: 6px 12px;
  }

  .composer-disclaimer {
    flex-basis: 100%;
    text-align: center;
  }
}

@media (prefers-reduced-motion: reduce) {
  .composer-box,
  .composer-send,
  .composer-context {
    transition: none;
  }
}
</style>

<script setup lang="ts">
import { LoaderCircle, PlugZap, ShieldCheck } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'

const props = defineProps<{
  open: boolean
  title: string
  targetLabel: string
  target: string
  note: string
  busy: boolean
  confirmLabel?: string
}>()

const emit = defineEmits<{
  'update:open': [open: boolean]
  confirm: []
}>()

function setOpen(open: boolean): void {
  if (!props.busy) emit('update:open', open)
}
</script>

<template>
  <Dialog :open="open" @update:open="setOpen">
    <DialogContent show-close-button class="max-w-[540px]">
      <div class="flex items-start gap-3 border-b border-[#eef0f6] px-5 py-4">
        <span class="flex h-9 w-9 flex-none items-center justify-center rounded-[10px] bg-[#eef0ff] text-[#6366f1]">
          <PlugZap :size="18" />
        </span>
        <div class="min-w-0">
          <DialogTitle class="m-0 text-[16px] font-semibold leading-snug tracking-[-0.015em] text-[#242438]">{{ title }}</DialogTitle>
          <DialogDescription class="mt-1 text-[11.5px] leading-relaxed text-[#73778e]">
            检测只使用当前表单中的候选配置，不要求先保存；成功也不会自动保存。
          </DialogDescription>
        </div>
      </div>
      <div class="grid gap-3 px-5 py-4">
        <div class="settings-kv m-0">
          <span class="settings-kv-label">{{ targetLabel }}</span>
          <strong class="settings-kv-value">{{ target || '未填写' }}</strong>
        </div>
        <p class="settings-callout m-0">
          <ShieldCheck :size="14" />
          <span>{{ note }}</span>
        </p>
        <slot />
      </div>
      <div class="flex flex-wrap justify-end gap-2 border-t border-[#eef0f6] px-5 py-3.5">
        <Button variant="outline" size="sm" :disabled="busy" @click="setOpen(false)">取消</Button>
        <Button size="sm" :disabled="busy" @click="emit('confirm')">
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          <PlugZap v-else :size="14" />
          {{ busy ? '正在检测…' : confirmLabel || '确认检测' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>
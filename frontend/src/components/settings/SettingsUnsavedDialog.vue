<script setup lang="ts">
import { TriangleAlert } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'

defineProps<{ open: boolean; message: string }>()
const emit = defineEmits<{ 'update:open': [open: boolean]; discard: [] }>()
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="max-w-[460px]">
      <div class="grid gap-3 px-5 py-5">
        <div class="flex items-start gap-3">
          <span class="flex h-9 w-9 flex-none items-center justify-center rounded-[10px] bg-[#fff7e8] text-[#a2711d]">
            <TriangleAlert :size="18" />
          </span>
          <div>
            <DialogTitle class="m-0 text-[16px] font-semibold tracking-[-0.015em] text-[#242438]">有尚未保存的修改</DialogTitle>
            <DialogDescription class="mt-1 text-[11.5px] leading-relaxed text-[#73778e]">{{ message }}</DialogDescription>
          </div>
        </div>
        <div class="flex flex-wrap justify-end gap-2">
          <Button variant="outline" size="sm" @click="emit('update:open', false)">继续编辑</Button>
          <Button size="sm" @click="emit('discard')">放弃修改并离开</Button>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>
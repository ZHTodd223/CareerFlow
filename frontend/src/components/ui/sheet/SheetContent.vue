<script setup lang="ts">
import type { HTMLAttributes } from 'vue'
import { X } from 'lucide-vue-next'
import {
  DialogClose,
  DialogContent as SheetContentPrimitive,
  DialogOverlay,
  DialogPortal,
} from 'reka-ui'
import { cn } from '@/lib/utils'

const props = withDefaults(defineProps<{
  side?: 'left' | 'right'
  class?: HTMLAttributes['class']
  closeLabel?: string
}>(), {
  side: 'left',
  closeLabel: '关闭导航菜单',
})
</script>

<template>
  <DialogPortal>
    <DialogOverlay class="fixed inset-0 z-50 bg-[#1E1F3A]/30 backdrop-blur-[2px] data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0" />
    <SheetContentPrimitive
      v-bind="$attrs"
      :class="
        cn(
          'fixed inset-y-0 z-50 flex h-full w-[286px] max-w-[86vw] flex-col border-[#E7E9F2] bg-[#FBFBFD] p-0 shadow-[0_18px_60px_rgba(30,31,60,0.16)] outline-none data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:duration-200 data-[state=open]:duration-250',
          props.side === 'left'
            ? 'left-0 border-r data-[state=open]:slide-in-from-left data-[state=closed]:slide-out-to-left'
            : 'right-0 border-l data-[state=open]:slide-in-from-right data-[state=closed]:slide-out-to-right',
          props.class,
        )
      "
    >
      <slot />
      <DialogClose
        class="absolute right-3 top-5 flex h-8 w-8 items-center justify-center rounded-[8px] text-[#85899C] transition-colors hover:bg-[#EEF0F7] hover:text-[#242438] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#6366F1]/35"
      >
        <X :size="16" />
        <span class="sr-only">{{ closeLabel }}</span>
      </DialogClose>
    </SheetContentPrimitive>
  </DialogPortal>
</template>

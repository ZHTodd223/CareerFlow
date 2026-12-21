<script setup lang="ts">
import type { HTMLAttributes } from 'vue'
import { X } from 'lucide-vue-next'
import {
  DialogClose,
  DialogContent as DialogContentPrimitive,
  DialogOverlay,
  DialogPortal,
} from 'reka-ui'
import { cn } from '@/lib/utils'

const props = withDefaults(defineProps<{
  class?: HTMLAttributes['class']
  showCloseButton?: boolean
}>(), {
  showCloseButton: false,
})
</script>

<template>
  <DialogPortal>
    <DialogOverlay class="fixed inset-0 z-50 bg-[#1E1F3A]/25 backdrop-blur-[2px] data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0" />
    <DialogContentPrimitive
      v-bind="$attrs"
      :class="
        cn(
          'fixed left-1/2 top-1/2 z-50 grid w-[calc(100vw-2rem)] max-w-[560px] -translate-x-1/2 -translate-y-1/2 gap-0 rounded-[14px] border border-[#E3E5F0] bg-white p-0 shadow-[0_22px_70px_rgba(35,36,70,0.16)] duration-200 data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95',
          props.class,
        )
      "
    >
      <slot />
      <DialogClose
        v-if="showCloseButton"
        class="absolute right-3.5 top-3.5 flex h-7 w-7 items-center justify-center rounded-[8px] text-[#8A8EA4] transition-colors hover:bg-[#F1F2F8] hover:text-[#242438] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#6366F1]/35"
      >
        <X :size="15" />
        <span class="sr-only">关闭</span>
      </DialogClose>
    </DialogContentPrimitive>
  </DialogPortal>
</template>

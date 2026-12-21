<script setup lang="ts">
import {
  TooltipContent as TooltipContentPrimitive,
  TooltipPortal,
  type TooltipContentProps,
} from 'reka-ui'

const props = withDefaults(defineProps<TooltipContentProps>(), {
  sideOffset: 8,
})
</script>

<template>
  <TooltipPortal>
    <TooltipContentPrimitive
      v-bind="props"
      class="z-[70] max-w-[220px] rounded-[7px] bg-[#242438] px-2.5 py-1.5 text-[11px] font-medium leading-snug text-white shadow-[0_8px_24px_rgba(36,36,56,0.18)] data-[state=delayed-open]:animate-in data-[state=delayed-open]:fade-in-0 data-[state=delayed-open]:zoom-in-95 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95"
    >
      <slot />
    </TooltipContentPrimitive>
  </TooltipPortal>
</template>

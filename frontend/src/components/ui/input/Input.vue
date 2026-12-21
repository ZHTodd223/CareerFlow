<script setup lang="ts">
import { ref, type HTMLAttributes } from 'vue'
import { cn } from '@/lib/utils'

const props = defineProps<{
  class?: HTMLAttributes['class']
}>()

const model = defineModel<string>({ default: '' })
const inputRef = ref<HTMLInputElement | null>(null)

defineExpose({
  focus: () => inputRef.value?.focus(),
  select: () => inputRef.value?.select(),
})
</script>

<template>
  <input
    ref="inputRef"
    v-model="model"
    :class="
      cn(
        'flex h-10 w-full rounded-[10px] border border-[#E1E3EE] bg-white px-3.5 text-sm text-[#242438] shadow-[0_1px_2px_rgba(36,36,56,0.02)] outline-none transition-[border-color,box-shadow,background-color] duration-150 placeholder:text-[#9EA1B3] focus:border-[#AEB3F7] focus:bg-white focus:ring-4 focus:ring-[#6366F1]/10 disabled:cursor-not-allowed disabled:opacity-50',
        props.class,
      )
    "
  />
</template>

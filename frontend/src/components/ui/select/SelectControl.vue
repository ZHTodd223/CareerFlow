<script setup lang="ts">
import type { HTMLAttributes } from "vue";
import { Check, ChevronDown } from "lucide-vue-next";
import {
  SelectContent,
  SelectIcon,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectPortal,
  SelectRoot,
  SelectTrigger,
  SelectValue,
  SelectViewport,
} from "reka-ui";
import { cn } from "@/lib/utils";

export interface SelectOption {
  value: string;
  label: string;
  dotClass?: string;
  hint?: string;
}

const props = withDefaults(defineProps<{
  modelValue: string;
  options: SelectOption[];
  placeholder?: string;
  ariaLabel?: string;
  class?: HTMLAttributes["class"];
  disabled?: boolean;
}>(), {
  placeholder: "请选择",
  ariaLabel: "选择",
  class: "",
  disabled: false,
});

const emit = defineEmits<{ "update:modelValue": [value: string] }>();

function updateValue(value: unknown): void {
  if (typeof value === "string") emit("update:modelValue", value);
}
</script>

<template>
  <SelectRoot
    :model-value="props.modelValue"
    :disabled="props.disabled"
    @update:model-value="updateValue"
  >
    <SelectTrigger
      :aria-label="props.ariaLabel"
      :class="cn(
        'flex h-9 min-w-0 items-center justify-between gap-2 rounded-[9px] border border-[#DFE2EE] bg-white px-3 text-left text-[12px] font-medium text-[#4F546B] outline-none transition-[border-color,box-shadow,background-color] hover:border-[#C8CCE6] hover:bg-[#FCFCFF] focus-visible:border-[#B8BCF5] focus-visible:ring-4 focus-visible:ring-[#6366F1]/10 disabled:cursor-not-allowed disabled:opacity-50 data-[placeholder]:text-[#8A8EA4]',
        props.class,
      )"
    >
      <SelectValue :placeholder="props.placeholder" />
      <SelectIcon class="shrink-0 text-[#8A8EA4]">
        <ChevronDown :size="13" :stroke-width="1.9" />
      </SelectIcon>
    </SelectTrigger>
    <SelectPortal>
      <SelectContent
        position="popper"
        :side-offset="6"
        align="start"
        class="z-[90] min-w-[var(--reka-select-trigger-width)] overflow-hidden rounded-[10px] border border-[#E1E4F0] bg-white p-1 text-[#30324C] shadow-[0_14px_38px_rgba(35,36,70,0.14)] data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
      >
        <SelectViewport class="max-h-[280px] min-w-0">
          <SelectItem
            v-for="option in props.options"
            :key="option.value"
            :value="option.value"
            class="relative flex w-full cursor-default select-none items-center rounded-[7px] py-2 pl-2.5 pr-8 text-[12.5px] outline-none transition-colors data-[highlighted]:bg-[#F6F7FB] data-[state=checked]:bg-[#EEF0FF] data-[state=checked]:text-[#4F46E5]"
          >
            <span
              v-if="option.dotClass"
              class="mr-2 h-2 w-2 shrink-0 rounded-full"
              :class="option.dotClass"
              aria-hidden="true"
            />
            <SelectItemText>{{ option.label }}</SelectItemText>
            <span v-if="option.hint" class="ml-3 truncate text-[10.5px] font-normal text-[#8A8EA4]">
              {{ option.hint }}
            </span>
            <SelectItemIndicator class="absolute right-2 inline-flex items-center text-[#6366F1]">
              <Check :size="14" :stroke-width="2.2" />
            </SelectItemIndicator>
          </SelectItem>
        </SelectViewport>
      </SelectContent>
    </SelectPortal>
  </SelectRoot>
</template>

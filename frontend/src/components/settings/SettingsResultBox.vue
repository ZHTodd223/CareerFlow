<script setup lang="ts">
import { CircleAlert, CircleCheck, X } from 'lucide-vue-next'

defineEmits<{ close: [] }>()
defineProps<{ ok: boolean; message: string }>()
</script>

<template>
  <p class="settings-result" :class="ok ? 'is-ok' : 'is-error'" role="status">
    <component :is="ok ? CircleCheck : CircleAlert" :size="14" />
    <span>{{ message }}</span>
    <button type="button" class="settings-dismiss" aria-label="关闭提示" @click="$emit('close')">
      <X :size="14" />
    </button>
  </p>
</template>

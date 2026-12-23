<script setup lang="ts">
import { CircleAlert, CircleCheck } from 'lucide-vue-next'

defineProps<{ ok: boolean; message: string }>()
</script>

<template>
  <p class="settings-result" :class="ok ? 'is-ok' : 'is-error'" role="status">
    <component :is="ok ? CircleCheck : CircleAlert" :size="14" />
    <span>{{ message }}</span>
  </p>
</template>
<script setup lang="ts">
defineProps<{
  title: string
  configured?: boolean
  pending?: boolean
  showStatus?: boolean
}>()
</script>

<template>
  <header class="settings-section-head">
    <h2 class="settings-section-title">{{ title }}</h2>
    <div class="settings-section-status">
      <span v-if="showStatus && configured !== undefined" class="settings-status" :class="configured ? 'is-ok' : 'is-off'">
        {{ configured ? '已配置' : '未配置' }}
      </span>
      <span v-if="pending" class="settings-status is-warn">待重启</span>
      <slot />
    </div>
  </header>
</template>

<script setup lang="ts">
defineProps<{
  category: string
  title: string
  description: string
  pending?: boolean
}>()
</script>

<template>
  <header class="settings-section-head">
    <div>
      <p class="settings-kicker">{{ category }}</p>
      <h2 class="settings-section-title">{{ title }}</h2>
      <p class="settings-section-desc">{{ description }}</p>
    </div>
    <span v-if="pending" class="settings-status is-warn">待重启</span>
  </header>
</template>

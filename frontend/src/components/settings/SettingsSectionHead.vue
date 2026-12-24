<script setup lang="ts">
defineProps<{
  eyebrow: string
  title: string
  description: string
  configured?: boolean
  pending?: boolean
  applied?: boolean
  showStatus?: boolean
}>()
</script>

<template>
  <header class="settings-section-head">
    <div class="settings-section-copy">
      <p class="settings-intro-kicker">{{ eyebrow }}</p>
      <h2 class="settings-section-title">{{ title }}</h2>
      <p class="settings-section-desc">{{ description }}</p>
    </div>
    <div class="settings-section-status">
      <span v-if="showStatus && configured !== undefined" class="settings-status" :class="configured ? 'is-ok' : 'is-off'">
        {{ configured ? '已配置' : '未配置' }}
      </span>
      <span v-if="pending" class="settings-status is-warn">待重启</span>
      <span v-else-if="applied" class="settings-status is-info">已生效</span>
      <slot />
    </div>
  </header>
</template>
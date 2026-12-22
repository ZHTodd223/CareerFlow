<script setup lang="ts">
import type { EvidenceStatus } from '@/types/resume'

defineProps<{ status: EvidenceStatus; compact?: boolean }>()
const labels: Record<EvidenceStatus, string> = {
  extracted: '原文提取',
  user: '用户补充',
  empty: '未填写',
}
</script>

<template>
  <span class="source-badge" :class="[status, { 'is-compact': compact }]">{{ labels[status] }}</span>
</template>

<style scoped>
.source-badge {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  border-radius: 5px;
  padding: 2px 6px;
  font-size: 9.5px;
  font-weight: 600;
  line-height: 1.35;
  white-space: nowrap;
}
.source-badge.extracted { background: #eef0ff; color: #565acc; }
.source-badge.user { background: #fff2d8; color: #90601b; }
.source-badge.empty { background: #f0f1f6; color: #85899f; }
.source-badge.is-compact { padding: 1px 5px; font-size: 9px; }
</style>

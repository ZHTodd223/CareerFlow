<script setup lang="ts">
import { computed } from 'vue'
import { CheckCircle2, Clock3, FileText, History, Upload } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import type { ResumeWorkspace } from '@/types/resume'
import { formatResumeDateTime } from '@/lib/resume'

const props = defineProps<{ workspace: ResumeWorkspace; disabled?: boolean }>()
defineEmits<{ 'open-history': []; 'open-upload': [] }>()

const draft = computed(() => props.workspace.draft)
const active = computed(() => props.workspace.active)
const confirmed = computed(() =>
  Boolean(active.value && draft.value?.extracted && props.workspace.draft_matches_active),
)
const isEmpty = computed(() => !draft.value && !active.value)
const badgeText = computed(() => {
  if (confirmed.value) return '已人工确认'
  if (draft.value && !draft.value.extracted) return active.value ? '新简历待提取' : '待 AI 提取'
  return active.value ? '新草稿待确认' : '待人工确认'
})
const filename = computed(() => draft.value?.filename ?? active.value?.filename ?? '')
const pageCount = computed(() => draft.value?.page_count ?? active.value?.page_count ?? 0)
const updatedLabel = computed(() =>
  formatResumeDateTime(draft.value?.updated_at ?? active.value?.confirmed_at),
)
</script>

<template>
  <section class="surface-card resume-summary" :class="{ 'is-empty': isEmpty }">
    <template v-if="isEmpty">
      <div class="summary-empty">
        <span class="summary-empty__icon" aria-hidden="true"><FileText :size="28" :stroke-width="1.6" /></span>
        <h2>还没有简历</h2>
        <p>上传一份真实 PDF，先解析原文，再由你明确授权 AI 提取并逐项核验。这里不会展示虚构个人信息。</p>
        <Button size="lg" :disabled="disabled" @click="$emit('open-upload')">
          <Upload :size="15" />上传第一份简历
        </Button>
        <p class="empty-hint">支持文本型 PDF，最大 5 MB / 20 页；不支持 OCR。</p>
      </div>
    </template>

    <template v-else>
      <div class="summary-main">
        <span class="file-icon" aria-hidden="true"><FileText :size="22" :stroke-width="1.75" /></span>
        <div class="summary-copy">
          <div class="title-row">
            <h2>{{ filename }}</h2>
            <span class="status-badge" :class="confirmed ? 'is-confirmed' : 'is-pending'">
              <CheckCircle2 v-if="confirmed" :size="13" :stroke-width="2" />
              <Clock3 v-else :size="13" :stroke-width="2" />
              {{ badgeText }}
            </span>
          </div>
          <p class="meta-line">PDF · {{ pageCount }} 页 · 更新于 {{ updatedLabel }}</p>
          <div class="version-row">
            <span v-if="active" class="version-pill">当前生效 V{{ active.version_number }}</span>
            <span v-else class="version-pill is-muted">尚无生效版本</span>
            <span v-if="active && draft && !workspace.draft_matches_active" class="draft-pill">正在编辑草稿 · 尚未生效</span>
            <span v-else-if="confirmed" class="effective-note">当前草稿即生效版本</span>
          </div>
        </div>
      </div>
      <div class="summary-actions">
        <Button variant="outline" class="h-9 rounded-[9px] px-3.5 text-[12px]" :disabled="disabled" @click="$emit('open-history')">
          <History :size="14" />版本记录
          <span v-if="workspace.version_count" class="count">{{ workspace.version_count }}</span>
        </Button>
        <Button class="h-9 rounded-[9px] px-3.5 text-[12px]" :disabled="disabled" @click="$emit('open-upload')">
          <Upload :size="14" />上传简历
        </Button>
      </div>
      <div v-if="active && draft && !workspace.draft_matches_active" class="split-note">
        <span><strong>当前生效：</strong>V{{ active.version_number }} · {{ active.filename }}</span>
        <span><strong>正在编辑：</strong>{{ draft.filename }}（新草稿尚未生效，确认成功后才会切换）</span>
      </div>
    </template>
  </section>
</template>

<style scoped>
.resume-summary {
  padding: 18px 20px;
  background: #ffffff;
}
.resume-summary.is-empty { padding: 34px 20px; }
.summary-empty {
  display: flex;
  max-width: 600px;
  flex-direction: column;
  align-items: center;
  margin: 0 auto;
  text-align: center;
}
.summary-empty__icon {
  display: flex;
  width: 58px;
  height: 58px;
  align-items: center;
  justify-content: center;
  border-radius: 16px;
  background: #eef0ff;
  color: #6366f1;
}
.summary-empty h2 { margin: 16px 0 0; color: #242438; font-size: 19px; font-weight: 600; letter-spacing: -0.02em; }
.summary-empty p { margin: 8px 0 18px; color: #686c83; font-size: 13px; line-height: 1.75; }
.summary-empty .empty-hint { margin: 12px 0 0; color: #8a8ea4; font-size: 11px; }
.summary-main { display: flex; min-width: 0; align-items: center; gap: 14px; }
.file-icon {
  display: flex;
  width: 46px;
  height: 46px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border: 1px solid #e5e7fa;
  border-radius: 12px;
  background: #eef0ff;
  color: #6366f1;
}
.summary-copy { min-width: 0; flex: 1 1 auto; }
.title-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.title-row h2 {
  margin: 0;
  overflow: hidden;
  max-width: min(100%, 560px);
  color: #242438;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.015em;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.status-badge {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
  border-radius: 999px;
  padding: 3px 8px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.3;
}
.status-badge.is-confirmed { background: #eaf8f0; color: #198554; }
.status-badge.is-pending { background: #fff5df; color: #a46616; }
.meta-line { margin: 4px 0 0; color: #777b92; font-size: 11.5px; line-height: 1.5; }
.version-row { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; margin-top: 8px; }
.version-pill, .draft-pill {
  display: inline-flex;
  align-items: center;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.35;
}
.version-pill { background: #eef0ff; color: #5055c9; }
.version-pill.is-muted { background: #f0f1f6; color: #7a7e94; }
.draft-pill { background: #fff3da; color: #936014; }
.effective-note { color: #5e8a70; font-size: 10.5px; }
.summary-actions { display: flex; flex: 0 0 auto; flex-wrap: wrap; gap: 8px; align-self: center; }
.summary-actions .count {
  min-width: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: #eef0ff;
  color: #5a5fd1;
  font-size: 10px;
  line-height: 17px;
}
.split-note {
  display: flex;
  grid-column: 1 / -1;
  flex-wrap: wrap;
  gap: 6px 22px;
  margin-top: 14px;
  padding: 9px 11px;
  border: 1px solid #f0dfbd;
  border-radius: 9px;
  background: #fffaf0;
  color: #76572c;
  font-size: 11px;
  line-height: 1.55;
}
.split-note strong { color: #5e421d; font-weight: 600; }

@media (min-width: 860px) {
  .resume-summary {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 14px 18px;
  }
  .summary-actions { align-self: center; }
}
@media (max-width: 639px) {
  .resume-summary { padding: 15px 14px; }
  .summary-main { align-items: flex-start; }
  .file-icon { width: 40px; height: 40px; border-radius: 10px; }
  .summary-actions { width: 100%; margin-top: 14px; }
  .summary-actions :deep(button) { flex: 1 1 0; }
  .title-row h2 { max-width: 100%; font-size: 15px; white-space: normal; overflow-wrap: anywhere; }
}
</style>

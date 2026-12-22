<script setup lang="ts">
import { CircleAlert, History, LoaderCircle, LockKeyhole } from 'lucide-vue-next'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import type { ResumeVersionDetail, ResumeVersionSummary } from '@/types/resume'
import { formatResumeDateTime } from '@/lib/resume'
import ResumeSnapshotView from './ResumeSnapshotView.vue'

const props = defineProps<{
  open: boolean
  loading: boolean
  error: string
  versions: ResumeVersionSummary[]
  detail: ResumeVersionDetail | null
  detailLoading: boolean
}>()
const emit = defineEmits<{ 'update:open': [open: boolean]; 'select-version': [versionId: string] }>()
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent show-close-button class="max-w-[900px] p-0">
      <div class="dialog-head">
        <span class="dialog-icon"><History :size="19" /></span>
        <div>
          <DialogTitle class="dialog-title">版本记录</DialogTitle>
          <DialogDescription class="dialog-desc">查看已确认的不可变快照。历史版本只读，当前生效版本会单独标记。</DialogDescription>
        </div>
      </div>

      <div v-if="error" class="dialog-error" role="alert"><CircleAlert :size="14" /><span>{{ error }}</span></div>

      <div class="history-body">
        <aside class="version-list" aria-label="版本列表">
          <div class="list-label"><LockKeyhole :size="12" />确认快照 · 只读</div>
          <div v-if="loading" class="list-state"><LoaderCircle :size="16" class="spin" />正在读取版本记录…</div>
          <template v-else-if="versions.length">
            <button
              v-for="version in versions"
              :key="version.version_id"
              type="button"
              class="version-item"
              :class="{ 'is-active': detail?.version_id === version.version_id }"
              @click="emit('select-version', version.version_id)"
            >
              <span class="version-top"><strong>V{{ version.version_number }}</strong><span v-if="version.is_active" class="active-tag">当前生效</span></span>
              <span class="version-file">{{ version.filename }}</span>
              <span class="version-time">{{ formatResumeDateTime(version.confirmed_at) }}</span>
              <span class="version-stats">{{ version.skill_count }} 项技能 · {{ version.project_count }} 段项目</span>
            </button>
          </template>
          <div v-else class="list-state is-empty">还没有确认版本。</div>
        </aside>

        <section class="version-detail" aria-label="版本快照详情">
          <div v-if="detailLoading" class="detail-state"><LoaderCircle :size="18" class="spin" />正在读取确认快照…</div>
          <template v-else-if="detail">
            <header class="detail-head">
              <div>
                <span class="detail-eyebrow">确认快照 V{{ detail.version_number }}</span>
                <h3>{{ detail.filename }}</h3>
                <p>PDF · {{ detail.page_count }} 页 · 确认于 {{ formatResumeDateTime(detail.confirmed_at) }}</p>
              </div>
              <span v-if="detail.is_active" class="active-tag is-large">当前生效</span>
              <span v-else class="history-tag">历史版本 · 只读</span>
            </header>
            <div class="detail-scroll">
              <ResumeSnapshotView :snapshot="detail.snapshot" />
            </div>
          </template>
          <div v-else class="detail-state is-empty">从左侧选择一个版本查看确认快照。</div>
        </section>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.dialog-head { display: flex; align-items: flex-start; gap: 12px; padding: 20px 22px 12px; }
.dialog-icon { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; background: #eef0ff; color: #6366f1; }
.dialog-title { margin: 0; color: #242438; font-size: 17px; font-weight: 600; letter-spacing: -0.015em; }
.dialog-desc { margin: 4px 0 0; color: #73778e; font-size: 11.5px; line-height: 1.6; }
.dialog-error { display: flex; align-items: flex-start; gap: 6px; margin: 0 22px 10px; padding: 9px 10px; border: 1px solid #f0cdcb; border-radius: 8px; background: #fff5f4; color: #a74646; font-size: 11.5px; line-height: 1.55; }
.history-body { display: grid; grid-template-columns: 250px minmax(0, 1fr); min-height: 460px; max-height: min(68vh, 650px); border-top: 1px solid #eef0f6; }
.version-list { display: flex; flex-direction: column; gap: 7px; overflow-y: auto; padding: 13px 12px 16px 22px; border-right: 1px solid #eef0f6; background: #fbfbfe; }
.list-label { display: inline-flex; align-items: center; gap: 4px; margin-bottom: 3px; color: #8a8ea4; font-size: 10px; }
.version-item { display: grid; gap: 3px; width: 100%; border: 1px solid #e7e9f2; border-radius: 9px; background: #ffffff; color: inherit; padding: 9px 10px; text-align: left; outline: none; transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease; }
.version-item:hover { border-color: #c9cdf2; }
.version-item.is-active { border-color: #9da3f3; background: #f7f8ff; box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.08); }
.version-item:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3); }
.version-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.version-top strong { color: #333652; font-size: 12px; font-weight: 600; }
.active-tag { display: inline-flex; align-items: center; border-radius: 999px; background: #eaf8f0; color: #198554; font-size: 9px; font-weight: 600; line-height: 1.5; padding: 2px 6px; white-space: nowrap; }
.active-tag.is-large { font-size: 10.5px; padding: 3px 8px; }
.history-tag { display: inline-flex; align-items: center; border-radius: 999px; background: #f0f1f6; color: #7d8198; font-size: 10px; font-weight: 600; line-height: 1.5; padding: 3px 8px; white-space: nowrap; }
.version-file { overflow: hidden; color: #5e627a; font-size: 10.5px; line-height: 1.5; text-overflow: ellipsis; white-space: nowrap; }
.version-time, .version-stats { color: #8a8ea4; font-size: 9.5px; line-height: 1.5; }
.list-state { display: flex; align-items: center; justify-content: center; gap: 6px; padding: 26px 6px; color: #8a8ea4; font-size: 11px; text-align: center; }
.list-state.is-empty { min-height: 130px; }
.version-detail { display: flex; min-width: 0; flex-direction: column; overflow: hidden; background: #ffffff; }
.detail-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px; padding: 15px 20px 12px; border-bottom: 1px solid #eef0f6; }
.detail-eyebrow { color: #6b6f86; font-size: 10px; }
.detail-head h3 { margin: 4px 0 0; color: #2c2e47; font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
.detail-head p { margin: 4px 0 0; color: #8589a0; font-size: 10.5px; }
.detail-scroll { overflow-y: auto; padding: 14px 20px 18px; }
.detail-state { display: flex; min-height: 270px; flex: 1; align-items: center; justify-content: center; gap: 7px; color: #8a8ea4; font-size: 11.5px; padding: 24px; text-align: center; }
.detail-state.is-empty { flex: 1; }
.spin { animation: history-spin 850ms linear infinite; }
@keyframes history-spin { to { transform: rotate(360deg); } }
@media (max-width: 720px) {
  .dialog-head { padding: 18px 18px 10px; }
  .dialog-error { margin: 0 18px 10px; }
  .history-body { grid-template-columns: 1fr; max-height: min(72vh, 680px); }
  .version-list { max-height: 172px; padding: 11px 14px 12px 18px; border-right: 0; border-bottom: 1px solid #eef0f6; }
  .version-item { grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; column-gap: 8px; }
  .version-top { display: contents; }
  .version-top strong { grid-column: 1; }
  .version-top .active-tag { grid-column: 3; grid-row: 1; }
  .version-file { grid-column: 2; grid-row: 1; }
  .version-time, .version-stats { display: none; }
  .detail-head { padding: 13px 16px 10px; }
  .detail-scroll { padding: 12px 16px 16px; }
}
</style>

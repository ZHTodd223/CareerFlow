<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { CircleAlert, FileText, LoaderCircle, MessageSquareText, ShieldCheck, Sparkles } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { APPLICATION_STATUS_META, formatDateTimeCn } from '@/lib/applications'
import { formatResumeVersion } from '@/lib/review'
import type { ReviewPreparation } from '@/types/review'

const props = defineProps<{
  open: boolean
  preparation: ReviewPreparation
  busy: boolean
  error: string
  isMock: boolean
}>()

const emit = defineEmits<{
  'update:open': [open: boolean]
  confirm: []
}>()

const agreed = ref(false)
const visibleItems = computed(() => props.preparation.items.slice(0, 7))
const hiddenItemCount = computed(() => Math.max(0, props.preparation.items.length - visibleItems.value.length))

watch(
  () => props.open,
  (open) => {
    if (open) agreed.value = false
  },
)

function setOpen(open: boolean): void {
  if (!props.busy) emit('update:open', open)
}
</script>

<template>
  <Dialog :open="open" @update:open="setOpen">
    <DialogContent show-close-button class="review-consent max-w-[660px]" data-testid="review-consent-dialog">
      <div class="dialog-head">
        <span class="dialog-icon"><ShieldCheck :size="19" /></span>
        <div>
          <DialogTitle class="dialog-title">授权 AI 求职复盘</DialogTitle>
          <DialogDescription class="dialog-desc">
            这一步不会自动发送：只有你勾选同意并点击下方按钮后，才会把本次选择的数据发送给当前配置的外部模型。
          </DialogDescription>
        </div>
      </div>
      <div class="dialog-body">
        <p v-if="isMock" class="dialog-info">
          当前为合成演示模式：不会调用任何外部模型，也不会请求真实业务接口；这里保留相同的授权确认语义，方便体验真实流程。
        </p>
        <p v-else class="dialog-info">
          真实模式：确认下方数据范围后，只调用当前配置的外部模型一次。授权只对这份选择与当前已确认简历版本有效；若期间记录或简历版本变化，服务端会拒绝旧授权并要求重新确认。
        </p>

        <div class="consent-summary" aria-label="本次发送数据范围">
          <div class="summary-cell">
            <span>所选投递记录</span><strong>{{ preparation.application_count }} 条</strong>
          </div>
          <div class="summary-cell">
            <span>相关反馈</span><strong>{{ preparation.feedback_count }} 条</strong>
          </div>
          <div class="summary-cell">
            <span>状态历史</span><strong>{{ preparation.status_history_count }} 条</strong>
          </div>
          <div class="summary-cell">
            <span>当前已确认简历</span><strong>{{ formatResumeVersion(preparation.active_resume) }}</strong>
          </div>
        </div>

        <div class="selected-block">
          <div class="block-head">
            <FileText :size="14" />
            <span>所选投递记录（岗位、企业、当前状态、创建/更新时间、备注、投递时记录的简历确认时间）</span>
          </div>
          <ul class="selected-list">
            <li v-for="item in visibleItems" :key="item.application_id">
              <span class="item-title">{{ item.company }} · {{ item.job_title }}</span>
              <span class="item-meta">{{ APPLICATION_STATUS_META[item.status].label }} · 反馈 {{ item.feedback_count }} 条</span>
            </li>
          </ul>
          <p v-if="hiddenItemCount" class="more">另有 {{ hiddenItemCount }} 条所选记录，同样会随本次授权发送。</p>
        </div>

        <ul class="data-scope">
          <li>
            <MessageSquareText :size="14" />
            <span><strong>相关反馈（{{ preparation.feedback_count }} 条）：</strong>每条反馈的来源、内容、关联状态与发生时间；单条内容在提示词中最多取前 800 字符，证据核对也只针对模型实际看到的截断内容。</span>
          </li>
          <li>
            <Sparkles :size="14" />
            <span><strong>状态历史（{{ preparation.status_history_count }} 条）：</strong>状态变化的前后状态、原因与时间；“页面手动推进”等系统流程日志会如实发送但不可作为分析依据。</span>
          </li>
          <li>
            <FileText :size="14" />
            <span v-if="preparation.active_resume"><strong>当前已确认简历 {{ formatResumeVersion(preparation.active_resume) }}（确认于 {{ formatDateTimeCn(preparation.active_resume.confirmed_at) }}）：</strong>仅技能（名称与原文片段）、项目经历（名称、描述、技术栈）、工作年限与确认时间；不包含姓名、学校等未列出的字段。</span>
            <span v-else><strong>当前没有已确认简历：</strong>本次不会发送任何简历字段；复盘只依据所选投递记录、反馈与状态历史。</span>
          </li>
        </ul>

        <div class="scope-note">
          不会发送：未被选择的投递记录与反馈、其他简历版本、浏览器本地存储、宿主令牌或模型密钥。
          本次复盘只读，不会自动修改投递记录、反馈、简历、求职意向或创建日程/投递。
        </div>

        <label class="consent-check">
          <input v-model="agreed" type="checkbox" :disabled="busy" data-testid="review-consent-checkbox" />
          <span>我已核对以上数据范围，同意将所选投递记录、相关反馈、状态历史及当前已确认简历发送给当前配置的外部模型，用于生成本次求职复盘。</span>
        </label>
        <p v-if="error" class="dialog-error" role="alert" data-testid="review-consent-error">
          <CircleAlert :size="14" /><span>{{ error }}</span>
        </p>
      </div>
      <div class="dialog-foot">
        <Button variant="outline" size="sm" :disabled="busy" data-testid="review-consent-cancel" @click="setOpen(false)">
          取消授权
        </Button>
        <Button size="sm" :disabled="busy || !agreed" data-testid="review-consent-confirm" @click="emit('confirm')">
          <LoaderCircle v-if="busy" :size="14" class="spin" />
          <ShieldCheck v-else :size="14" />
          {{ busy ? '正在生成复盘…' : isMock ? '同意并生成合成复盘' : '同意并生成复盘' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.review-consent { display: grid; max-height: calc(100dvh - 24px); grid-template-rows: auto minmax(0, 1fr) auto; overflow: hidden; width: calc(100vw - 24px); }
.dialog-head { display: flex; align-items: flex-start; gap: 12px; padding: 20px 22px 12px; border-bottom: 1px solid #eef0f6; }
.dialog-icon { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; background: #eef0ff; color: #6366f1; }
.dialog-title { margin: 0; color: #242438; font-size: 17px; font-weight: 600; letter-spacing: -0.015em; }
.dialog-desc { margin: 4px 0 0; color: #73778e; font-size: 11.5px; line-height: 1.65; }
.dialog-body { display: grid; min-height: 0; align-content: start; gap: 11px; overflow-y: auto; padding: 14px 22px 16px; scrollbar-width: thin; }
.dialog-info { margin: 0; border: 1px solid #d9d1fb; border-radius: 9px; background: #f5f2ff; padding: 9px 11px; color: #61578e; font-size: 11px; line-height: 1.7; }
.consent-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 7px; }
.summary-cell { display: grid; gap: 2px; border: 1px solid #e7e9f2; border-radius: 9px; background: #fafbfe; padding: 8px 9px; }
.summary-cell span { color: #7b7f96; font-size: 10px; }
.summary-cell strong { color: #2f3350; font-size: 13px; font-weight: 600; }
.selected-block { border: 1px solid #e7e9f2; border-radius: 9px; padding: 9px 11px; background: #fcfcfe; }
.block-head { display: flex; align-items: center; gap: 6px; color: #545a78; font-size: 10.5px; font-weight: 500; line-height: 1.6; }
.selected-list { display: grid; gap: 3px; margin: 6px 0 0; padding: 0; list-style: none; }
.selected-list li { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 4px 10px; font-size: 11px; }
.item-title { color: #34364f; min-width: 0; overflow-wrap: anywhere; }
.item-meta { color: #8589a0; font-size: 10px; flex: 0 0 auto; }
.more { margin: 5px 0 0; color: #7f8399; font-size: 10px; }
.data-scope { display: grid; gap: 7px; margin: 0; padding: 0; list-style: none; }
.data-scope li { display: flex; align-items: flex-start; gap: 7px; color: #5e627d; font-size: 11px; line-height: 1.7; }
.data-scope li svg { flex: 0 0 auto; margin-top: 3px; color: #7b7fe6; }
.data-scope strong { color: #3e4264; font-weight: 600; }
.scope-note { border: 1px solid #ecdfc6; border-radius: 9px; background: #fffaf1; padding: 8px 10px; color: #7b602f; font-size: 10.5px; line-height: 1.7; }
.consent-check { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; color: #3e415d; font-size: 11.5px; line-height: 1.65; }
.consent-check input { width: 15px; height: 15px; flex: 0 0 auto; margin: 2px 0 0; accent-color: #6366f1; }
.dialog-error { display: flex; align-items: flex-start; gap: 6px; margin: 0; border: 1px solid #f0cdcb; border-radius: 9px; background: #fff5f4; padding: 9px 10px; color: #a74646; font-size: 11.5px; line-height: 1.6; overflow-wrap: anywhere; }
.dialog-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; padding: 12px 22px 16px; border-top: 1px solid #eef0f6; }
.spin { animation: review-consent-spin 850ms linear infinite; }
@keyframes review-consent-spin { to { transform: rotate(360deg); } }
@media (max-width: 620px) {
  .dialog-head { padding: 16px 16px 11px; }
  .dialog-body { padding: 12px 16px 14px; }
  .dialog-foot { padding: 11px 16px 14px; }
  .consent-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>

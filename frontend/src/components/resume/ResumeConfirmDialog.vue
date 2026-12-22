<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { CircleAlert, FileCheck2, LoaderCircle, ShieldCheck } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import type { ResumeDraft, ResumeVersionDetail } from '@/types/resume'

const props = defineProps<{
  open: boolean
  busy: boolean
  error: string
  draft: ResumeDraft
  active: ResumeVersionDetail | null
}>()
const emit = defineEmits<{ 'update:open': [open: boolean]; confirm: [] }>()

const acknowledged = ref(false)
watch(
  () => props.open,
  (open) => {
    if (open) acknowledged.value = false
  },
)

const nextVersion = computed(() => (props.active ? props.active.version_number + 1 : 1))
const userFieldCount = computed(() => props.draft.user_fields.length)
function setOpen(open: boolean): void {
  if (!props.busy) emit('update:open', open)
}
</script>

<template>
  <Dialog :open="open" @update:open="setOpen">
    <DialogContent show-close-button class="max-w-[560px] p-0">
      <div class="dialog-head">
        <span class="dialog-icon"><FileCheck2 :size="19" /></span>
        <div>
          <DialogTitle class="dialog-title">确认并使用这份简历</DialogTitle>
          <DialogDescription class="dialog-desc">确认必须由你主动完成；系统不会自动确认或改写内容。</DialogDescription>
        </div>
      </div>
      <div class="dialog-body">
        <div class="summary-grid">
          <div><span>文件</span><strong>{{ draft.filename }}</strong></div>
          <div><span>候选姓名</span><strong>{{ draft.profile.name.value || '未填写' }}</strong></div>
          <div><span>结构化内容</span><strong>{{ draft.profile.skills.length }} 项技能 · {{ draft.profile.projects.length }} 段项目</strong></div>
          <div><span>来源标记</span><strong>{{ userFieldCount ? `${userFieldCount} 个用户补充 / 修改字段` : '均来自 AI 提取及原文证据' }}</strong></div>
        </div>
        <div v-if="active" class="switch-note">
          确认成功后将生成不可变快照 <strong>V{{ nextVersion }}</strong> 并切换为当前生效版本；当前 V{{ active.version_number }} 仍会保留在版本记录中。
        </div>
        <div v-else class="switch-note">
          确认成功后将生成第一个不可变快照 <strong>V{{ nextVersion }}</strong>，并作为当前生效版本。
        </div>
        <div v-if="active" class="notice is-amber">
          新版本生效后，AI 助手中旧版本绑定的简历读取与材料生成授权会自动失效，需要重新授权；已展示的历史消息不会被删除或改写。
        </div>
        <div class="notice">
          确认代表你已逐项核对并认可当前内容，<strong>不代表系统独立验证了学历、院校、工作或项目经历等外部事实</strong>。
        </div>
        <label class="consent-check">
          <input v-model="acknowledged" type="checkbox" :disabled="busy" />
          <span>我已核对当前结构化信息和来源标记，确认内容真实、准确，并同意将其作为当前生效简历。</span>
        </label>
        <div v-if="error" class="form-error" role="alert"><CircleAlert :size="14" /><span>{{ error }}</span></div>
      </div>
      <div class="dialog-foot">
        <Button variant="outline" :disabled="busy" @click="setOpen(false)">再核对一下</Button>
        <Button :disabled="busy || !acknowledged" @click="emit('confirm')">
          <LoaderCircle v-if="busy" :size="14" class="spin" />
          <ShieldCheck v-else :size="14" />
          {{ busy ? '正在确认…' : `确认并生成 V${nextVersion}` }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.dialog-head { display: flex; align-items: flex-start; gap: 12px; padding: 20px 22px 12px; }
.dialog-icon { display: flex; width: 38px; height: 38px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 11px; background: #eef0ff; color: #6366f1; }
.dialog-title { margin: 0; color: #242438; font-size: 17px; font-weight: 600; letter-spacing: -0.015em; }
.dialog-desc { margin: 4px 0 0; color: #73778e; font-size: 11.5px; line-height: 1.6; }
.dialog-body { display: grid; gap: 11px; padding: 4px 22px 16px; }
.summary-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.summary-grid div { display: grid; gap: 3px; padding: 9px 10px; border: 1px solid #e9ebf4; border-radius: 8px; background: #fafbfe; min-width: 0; }
.summary-grid span { color: #8a8ea4; font-size: 10px; }
.summary-grid strong { color: #444761; font-size: 11.5px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.switch-note { padding: 9px 10px; border: 1px solid #dce0fb; border-radius: 8px; background: #f3f4ff; color: #555a89; font-size: 11.5px; line-height: 1.65; }
.notice { padding: 9px 10px; border: 1px solid #e7e9f2; border-radius: 8px; background: #fafbfe; color: #666a82; font-size: 11px; line-height: 1.65; }
.notice strong { color: #4e526d; font-weight: 600; }
.notice.is-amber { border-color: #efdfc0; background: #fff9ec; color: #7b5c2e; }
.consent-check { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; color: #3e415d; font-size: 12px; line-height: 1.65; }
.consent-check input { width: 15px; height: 15px; flex: 0 0 auto; margin-top: 2px; accent-color: #6366f1; }
.form-error { display: flex; align-items: flex-start; gap: 6px; padding: 9px 10px; border: 1px solid #f0cdcb; border-radius: 8px; background: #fff5f4; color: #a74646; font-size: 11.5px; line-height: 1.55; }
.dialog-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 22px 18px; border-top: 1px solid #eef0f6; }
.spin { animation: confirm-spin 850ms linear infinite; }
@keyframes confirm-spin { to { transform: rotate(360deg); } }
@media (max-width: 520px) {
  .dialog-head { padding: 18px 18px 10px; }
  .dialog-body { padding: 4px 18px 14px; }
  .summary-grid { grid-template-columns: 1fr; }
  .dialog-foot { padding: 12px 18px 16px; flex-wrap: wrap; }
}
</style>

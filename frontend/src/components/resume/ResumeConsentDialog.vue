<script setup lang="ts">
import { ref, watch } from 'vue'
import { CircleAlert, LoaderCircle, ShieldCheck, Sparkles } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'

const props = defineProps<{
  open: boolean
  busy: boolean
  error: string
  isMock: boolean
  filename: string
}>()
const emit = defineEmits<{ 'update:open': [open: boolean]; confirm: [] }>()

const agreed = ref(false)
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
    <DialogContent show-close-button class="max-w-[540px] p-0">
      <div class="dialog-head">
        <span class="dialog-icon"><Sparkles :size="19" /></span>
        <div>
          <DialogTitle class="dialog-title">授权 AI 信息提取</DialogTitle>
          <DialogDescription class="dialog-desc">上传文件不等于同意外发；此步骤必须由你主动授权。</DialogDescription>
        </div>
      </div>
      <div class="dialog-body">
        <div class="target-file">
          <span>待处理文件</span>
          <strong>{{ filename || '当前简历草稿' }}</strong>
        </div>
        <div class="consent-explain">
          <p v-if="isMock"><strong>当前为演示模式：</strong>不会调用任何外部模型；但仍保留相同的明确授权步骤，方便体验真实流程。</p>
          <p v-else><strong>真实模式：</strong>下一步会调用当前配置的外部模型，将清洗后的简历文本发送用于生成结构化草稿。请确认你同意此次外发。</p>
          <ul>
            <li>上传 PDF 并解析原文时不会调用外部模型。</li>
            <li>本次授权只用于这一次信息提取，不会自动开启 AI 助手的简历读取授权。</li>
            <li>提取先进入草稿；在你主动确认前，不会成为可信已确认简历。</li>
          </ul>
        </div>
        <label class="consent-check">
          <input v-model="agreed" type="checkbox" :disabled="busy" />
          <span>
            我已阅读并同意将清洗后的简历文本发送给当前配置的外部模型，用于本次结构化信息提取。
          </span>
        </label>
        <div v-if="error" class="form-error" role="alert"><CircleAlert :size="14" /><span>{{ error }}</span></div>
      </div>
      <div class="dialog-foot">
        <Button variant="outline" :disabled="busy" @click="setOpen(false)">暂不授权</Button>
        <Button :disabled="busy || !agreed" @click="emit('confirm')">
          <LoaderCircle v-if="busy" :size="14" class="spin" />
          <ShieldCheck v-else :size="14" />
          {{ busy ? '正在提取…' : isMock ? '同意并模拟提取' : '同意并开始提取' }}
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
.dialog-body { display: grid; gap: 12px; padding: 4px 22px 16px; }
.target-file { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; padding: 8px 10px; border: 1px solid #e7e9f2; border-radius: 8px; background: #fafbfe; font-size: 11px; color: #888ca3; }
.target-file strong { color: #454862; font-weight: 600; overflow-wrap: anywhere; }
.consent-explain { padding: 11px 12px; border: 1px solid #e3e6f8; border-radius: 9px; background: #f8f9ff; color: #5b5f80; font-size: 11.5px; line-height: 1.75; }
.consent-explain p { margin: 0; }
.consent-explain strong { color: #474b79; font-weight: 600; }
.consent-explain ul { margin: 7px 0 0; padding-left: 17px; color: #74788f; }
.consent-check { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; color: #3e415d; font-size: 12px; line-height: 1.65; }
.consent-check input { width: 15px; height: 15px; flex: 0 0 auto; margin-top: 2px; accent-color: #6366f1; }
.form-error { display: flex; align-items: flex-start; gap: 6px; padding: 9px 10px; border: 1px solid #f0cdcb; border-radius: 8px; background: #fff5f4; color: #a74646; font-size: 11.5px; line-height: 1.55; }
.dialog-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 22px 18px; border-top: 1px solid #eef0f6; }
.spin { animation: consent-spin 850ms linear infinite; }
@keyframes consent-spin { to { transform: rotate(360deg); } }
@media (max-width: 520px) {
  .dialog-head { padding: 18px 18px 10px; }
  .dialog-body { padding: 4px 18px 14px; }
  .dialog-foot { padding: 12px 18px 16px; flex-wrap: wrap; }
}
</style>

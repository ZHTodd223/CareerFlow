<script setup lang="ts">
import { ref } from 'vue'
import { CircleAlert, LoaderCircle, Mail, ShieldCheck } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { formatInstant } from '@/lib/schedule'
import type { MailMessageView } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  message: MailMessageView
  timezone: string
  busy: boolean
  error: string
}>()

const emit = defineEmits<{ close: []; confirm: [] }>()
const agreed = ref(false)

function requestClose(): void {
  if (!props.busy) emit('close')
}

function confirm(): void {
  if (!props.busy && agreed.value) emit('confirm')
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[540px]" data-testid="mail-consent-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon"><ShieldCheck :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">授权识别招聘邮件事件</DialogTitle>
          <DialogDescription class="sched-dialog-desc">同步邮件不会自动调用模型；此步骤需要你针对这封邮件明确授权。</DialogDescription>
        </div>
      </div>
      <div class="sched-dialog-body">
        <div class="mail-target">
          <span class="mail-icon"><Mail :size="15" /></span>
          <div class="min-w-0">
            <strong>{{ message.subject || '（无主题）' }}</strong>
            <p>{{ message.sender || '未知发件人' }} · {{ formatInstant(message.received_at, timezone) }}</p>
          </div>
        </div>
        <div class="consent-explain">
          <p><strong>授权后会发生什么：</strong>系统会把<strong>这一封邮件</strong>的清洗后纯文本正文发送给当前配置的模型，用于识别招聘事件（面试邀请、笔试通知、改期等）。</p>
          <ul>
            <li>只处理你当前选中的这一封邮件，不会批量外发其它邮件。</li>
            <li>识别结果只作为证据展示，并标注需人工确认或警告；不会自动接受邀请、改期、登记日程或发送任何邮件。</li>
            <li>系统不会标记邮件为已读，也不会回复或删除邮件。页面不会展示原始邮件正文。</li>
            <li>若模型未配置或调用失败，会展示真实错误，不会伪造识别结果。</li>
          </ul>
        </div>
        <label class="sched-check">
          <input v-model="agreed" type="checkbox" data-testid="mail-consent-checkbox" :disabled="busy" />
          <span>我已阅读并同意：将所选邮件的纯文本正文发送给当前配置的模型，用于本次招聘事件识别。</span>
        </label>
        <p v-if="error" class="sched-error" role="alert" data-testid="mail-consent-error"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ error }}</span></p>
      </div>
      <div class="sched-dialog-foot">
        <Button variant="outline" :disabled="busy" @click="requestClose">暂不授权</Button>
        <Button :disabled="busy || !agreed" data-testid="mail-consent-confirm" @click="confirm">
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          {{ busy ? '正在识别…' : '同意并识别此邮件' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.mail-target { display: flex; align-items: flex-start; gap: 9px; padding: 9px 11px; border: 1px solid #e6e8f1; border-radius: 10px; background: #fafbfe; }
.mail-icon { display: flex; width: 30px; height: 30px; flex: 0 0 auto; align-items: center; justify-content: center; border-radius: 8px; background: #eef0ff; color: #6366f1; }
.mail-target strong { display: block; color: #30324c; font-size: 12px; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.mail-target p { margin: 2px 0 0; color: #8589a0; font-size: 10.5px; line-height: 1.5; overflow-wrap: anywhere; }
.consent-explain { padding: 10px 12px; border: 1px solid #e3e6f8; border-radius: 10px; background: #f8f9ff; color: #5b5f80; font-size: 11px; line-height: 1.75; }
.consent-explain p { margin: 0; }
.consent-explain strong { color: #474b79; font-weight: 600; }
.consent-explain ul { margin: 6px 0 0; padding-left: 17px; color: #74788f; }
</style>

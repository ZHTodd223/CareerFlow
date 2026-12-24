<script setup lang="ts">
import { computed, ref } from 'vue'
import { KeyRound, Mail, Search } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import SettingsResultBox from './SettingsResultBox.vue'
import SettingsSectionHead from './SettingsSectionHead.vue'
import SettingsTestDialog from './SettingsTestDialog.vue'
import type { SettingsController } from '@/composables/useSettingsWorkspace'

const props = defineProps<{ controller: SettingsController }>()
const controller = props.controller
const state = controller.state
const form = state.forms.mail

const section = computed(() => state.overview?.mail ?? null)
const busy = computed(() => Boolean(state.busy.mail))
const testResult = computed(() => state.testResults.mail)
const saveResult = computed(() => state.saveResults.mail)
const needsReuseConfirm = computed(() => controller.requiresSecretReuse('mail'))
const keyBlocked = computed(() => needsReuseConfirm.value && !form.confirm_secret_reuse)
const canTest = computed(() => !busy.value && !keyBlocked.value && Boolean(form.host.trim() && form.username.trim()))
const canSave = computed(() => !busy.value && !keyBlocked.value && controller.dirtyFlags.value.mail)
const runtime = computed(() => section.value?.runtime ?? null)

const confirmOpen = ref(false)
function openConfirm(): void {
  if (!canTest.value) return
  confirmOpen.value = true
}
function confirmAction(): void {
  confirmOpen.value = false
  void controller.test('mail')
}
</script>

<template>
  <SettingsSectionHead
    category="招聘邮箱"
    title="同步招聘邮件"
    description="选择要同步的邮箱和文件夹，集中查看笔试、面试和录用通知。"
    :configured="section?.configured ?? false"
    show-status
    :pending="section?.pending_restart ?? false"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Mail :size="16" /></span>
        <div>
          <h3 class="settings-card-title">IMAP 邮箱 · 只读同步</h3>
        </div>
      </div>
    </div>

    <div v-if="section?.pending_restart" class="settings-kv-grid" style="margin-top: 12px; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前服务器</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.host }">{{ runtime?.host ? `${runtime.host}:${runtime.port}` : '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">同步文件夹</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.mailbox }">{{ runtime?.mailbox || '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">邮件授权码 / 密码</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.password_configured }">
          {{ runtime?.password_configured ? '已配置' : '未配置' }}
        </span>
      </div>
    </div>

    <div class="settings-form">
      <div class="settings-form-grid">
        <label class="settings-field">
          <span class="settings-label">邮箱地址 / IMAP 用户名</span>
          <input
            v-model="form.username"
            class="settings-input"
            type="email"
            autocomplete="off"
            spellcheck="false"
            placeholder="you@example.com"
            :disabled="busy"
            data-testid="settings-mail-username"
          />
        </label>
        <label class="settings-field">
          <span class="settings-label">IMAP 服务器</span>
          <input
            v-model="form.host"
            class="settings-input is-mono"
            type="text"
            autocomplete="off"
            spellcheck="false"
            placeholder="imap.example.com"
            :disabled="busy"
            data-testid="settings-mail-host"
          />
        </label>
        <label class="settings-field">
          <span class="settings-label">IMAP 端口 <small>SSL/TLS</small></span>
          <input
            v-model="form.port"
            class="settings-input"
            type="text"
            inputmode="numeric"
            placeholder="993"
            :disabled="busy"
            data-testid="settings-mail-port"
          />
        </label>
        <label class="settings-field">
          <span class="settings-label">同步文件夹</span>
          <input
            v-model="form.mailbox"
            class="settings-input"
            type="text"
            autocomplete="off"
            spellcheck="false"
            placeholder="INBOX"
            :disabled="busy"
            data-testid="settings-mail-mailbox"
          />
        </label>
        <label class="settings-field is-full">
          <span class="settings-label">
            <span>邮箱授权码 / 密码</span>
            <span class="settings-status" :class="section?.saved.password_configured ? 'is-ok' : 'is-off'">
              {{ section?.saved.password_configured ? '已配置' : '未配置' }}
            </span>
          </span>
          <input
            v-model="form.password"
            class="settings-input is-mono"
            type="password"
            autocomplete="new-password"
            spellcheck="false"
            :disabled="busy || form.clear_secret"
            :placeholder="section?.saved.password_configured ? '留空保留原值' : '请输入邮箱授权码或密码'"
            data-testid="settings-mail-password"
          />
          <label v-if="section?.saved.password_configured" class="settings-check">
            <input v-model="form.clear_secret" type="checkbox" :disabled="busy" data-testid="settings-mail-clear-secret" />
            <span>清除已保存的邮箱授权码 / 密码</span>
          </label>
        </label>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="form.confirm_secret_reuse" type="checkbox" :disabled="busy" data-testid="settings-mail-confirm-reuse" />
            <span>我确认把已保存的邮箱密码发送到 {{ form.host.trim() || '新服务器' }}（{{ form.username.trim() || '新账户' }}）。</span>
          </label>
        </div>
      </div>

      <SettingsResultBox v-if="saveResult" :ok="saveResult.ok" :message="saveResult.message" @close="state.saveResults.mail = null" />
      <SettingsResultBox v-if="testResult" :ok="testResult.ok" :message="testResult.message" @close="state.testResults.mail = null" />

      <div class="settings-actions">
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="busy || !controller.dirtyFlags.value.mail" data-testid="settings-mail-cancel" @click="controller.reset('mail')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!canTest" data-testid="settings-mail-test" @click="openConfirm">
          <Search :size="13" /> 测试连接
        </Button>
        <Button size="sm" :disabled="!canSave" data-testid="settings-mail-save" @click="void controller.save('mail')">
          {{ state.busy.mail === 'save' ? '保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <SettingsTestDialog
    :open="confirmOpen"
    title="测试招聘邮箱连接"
    target-label="IMAP 目标"
    :target="`${form.host.trim() || '未填写'}:${form.port.trim() || '—'} · 文件夹 ${form.mailbox.trim() || 'INBOX'} · ${form.username.trim() || '未填写账户'}`"
    note="验证登录和文件夹读取权限。"
    :busy="busy"
    @update:open="confirmOpen = $event"
    @confirm="confirmAction"
  />
</template>

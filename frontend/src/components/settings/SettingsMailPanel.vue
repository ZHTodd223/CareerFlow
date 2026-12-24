<script setup lang="ts">
import { computed, ref } from 'vue'
import { CalendarClock, Eye, KeyRound, Mail, Search, ShieldCheck } from 'lucide-vue-next'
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
const isolation = computed(() => section.value?.isolation ?? null)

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
    eyebrow="招聘邮箱"
    title="连接只读招聘邮箱"
    description="通过 SSL/TLS IMAP 只读连接同步招聘邮件；不同邮箱账户与文件夹使用独立的同步游标和事件来源。"
    :configured="section?.configured ?? false"
    show-status
    :pending="section?.pending_restart ?? false"
    :applied="Boolean(section?.configured) && !section?.pending_restart"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Mail :size="16" /></span>
        <div>
          <h3 class="settings-card-title">IMAP 邮箱配置</h3>
          <p class="settings-card-desc">密码/授权码只保存在本地后端，读取接口仅返回是否已配置；默认只读、不发送邮件。</p>
        </div>
      </div>
    </div>

    <div class="settings-callout">
      <ShieldCheck :size="14" />
      <ul>
        <li><strong>邮件服务只读：</strong>仅使用 SSL/TLS 登录、只读访问目标文件夹，不发送真实邮件。</li>
        <li><strong>发模型前需授权：</strong>邮件正文只有在你明确授权后才会发送给模型用于事件识别。</li>
        <li><strong>发送边界：</strong>不会自动接受面试或修改面试时间，不会发送任何邮件。</li>
        <li><strong>同步隔离：</strong>更换邮箱账户会切换账户身份；更换文件夹会使用独立游标。旧邮件与招聘事件保留，不会混用或删除。</li>
      </ul>
    </div>

    <div class="settings-kv-grid" style="margin-top: 12px; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行 IMAP</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.host }">{{ runtime?.host ? `${runtime.host}:${runtime.port}` : '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">同步文件夹</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.mailbox }">{{ runtime?.mailbox || '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">邮件授权码 / 密码</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.password_configured }">
          {{ runtime?.password_configured ? '已配置（不回显）' : '未配置' }}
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
            :placeholder="section?.saved.password_configured ? '已配置，留空保持不变；输入新值表示替换' : '请输入邮箱授权码或密码'"
            data-testid="settings-mail-password"
          />
          <label v-if="section?.saved.password_configured" class="settings-check">
            <input v-model="form.clear_secret" type="checkbox" :disabled="busy" data-testid="settings-mail-clear-secret" />
            <span>清除已保存的邮箱授权码 / 密码</span>
          </label>
          <span class="settings-hint">留空表示保留原密码；输入新值表示替换。该密码不会出现在 URL、localStorage、日志或页面回显中。</span>
        </label>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <p>邮箱账户或 IMAP 服务器已变更，但密码仍留空。继续使用已保存的密码会把它发送到新的邮箱目标：</p>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="form.confirm_secret_reuse" type="checkbox" :disabled="busy" data-testid="settings-mail-confirm-reuse" />
            <span>我确认把已保存的邮箱密码发送到 {{ form.host.trim() || '新服务器' }}（{{ form.username.trim() || '新账户' }}）。</span>
          </label>
        </div>
      </div>

      <div v-if="isolation" class="settings-callout">
        <Eye :size="14" />
        <p>
          同步隔离：账户 <span class="settings-code" style="display: inline; padding: 2px 5px">{{ isolation.account_id || '—' }}</span>
          · 文件夹 <strong>{{ isolation.mailbox || '—' }}</strong>。
          修改后会在后续同步中生效；旧账户/文件夹的邮件、事件与游标保留，不会与新身份混用。
        </p>
      </div>

      <SettingsResultBox v-if="saveResult" :ok="saveResult.ok" :message="saveResult.message" />
      <SettingsResultBox v-if="testResult" :ok="testResult.ok" :message="testResult.message" />

      <div class="settings-actions">
        <span v-if="keyBlocked" class="settings-hint">请先确认密钥复用，才能测试或保存。</span>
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

  <section class="settings-card">
    <div class="settings-card-head">
      <div>
        <h3 class="settings-card-title">这个页面不会做什么</h3>
        <p class="settings-card-desc">邮箱与招聘邮件始终是只读来源，不越过用户授权与人工确认。</p>
      </div>
    </div>
    <ul class="settings-list">
      <li><Eye :size="14" /><span>连接检测只做 IMAP 登录与目标文件夹只读访问（EXAMINE），不拉取邮件正文、不改变已读状态。</span></li>
      <li><CalendarClock :size="14" /><span>不会自动接受面试、修改面试时间、创建日程或改动任何日程安排。</span></li>
      <li><ShieldCheck :size="14" /><span>不会发送真实邮件，也不会把邮件正文自动发送给模型；识别前必须在页面中明确授权。</span></li>
    </ul>
  </section>

  <SettingsTestDialog
    :open="confirmOpen"
    title="确认测试招聘邮箱连接"
    target-label="IMAP 目标"
    :target="`${form.host.trim() || '未填写'}:${form.port.trim() || '—'} · 文件夹 ${form.mailbox.trim() || 'INBOX'} · ${form.username.trim() || '未填写账户'}`"
    note="只验证 IMAP 登录与目标文件夹只读访问；不会同步邮件、修改已读状态或调用模型。"
    :busy="busy"
    @update:open="confirmOpen = $event"
    @confirm="confirmAction"
  />
</template>
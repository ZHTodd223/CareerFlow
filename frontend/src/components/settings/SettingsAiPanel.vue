<script setup lang="ts">
import { computed, ref } from 'vue'
import { Braces, CircleAlert, Image as ImageIcon, KeyRound, MessageSquareText, RefreshCw, Search, Sparkles, Wrench } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import SettingsResultBox from './SettingsResultBox.vue'
import SettingsSectionHead from './SettingsSectionHead.vue'
import SettingsTestDialog from './SettingsTestDialog.vue'
import type { SettingsController } from '@/composables/useSettingsWorkspace'

const props = defineProps<{ controller: SettingsController }>()
const controller = props.controller
const state = controller.state
const form = state.forms.ai

const section = computed(() => state.overview?.ai ?? null)
const busy = computed(() => Boolean(state.busy.ai))
const testResult = computed(() => state.testResults.ai)
const saveResult = computed(() => state.saveResults.ai)
const needsReuseConfirm = computed(() => controller.requiresSecretReuse('ai'))
const keyBlocked = computed(() => needsReuseConfirm.value && !form.confirm_secret_reuse)
const canTest = computed(() => !busy.value && !keyBlocked.value && form.base_url.trim().length > 0 && form.model_name.trim().length > 0)
const canSave = computed(() => !busy.value && !keyBlocked.value && controller.dirtyFlags.value.ai)
const runtime = computed(() => section.value?.runtime ?? null)

const presets = [
  { label: 'OpenAI', url: 'https://api.openai.com/v1' },
  { label: 'DeepSeek', url: 'https://api.deepseek.com' },
  { label: '通义千问', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1' },
  { label: '智谱', url: 'https://open.bigmodel.cn/api/paas/v4' },
  { label: 'Moonshot', url: 'https://api.moonshot.cn/v1' },
]

const capabilityDefs = [
  { key: 'text_generation', label: '文本生成', icon: MessageSquareText },
  { key: 'tool_calling', label: '工具调用', icon: Wrench },
  { key: 'structured_output', label: '结构化输出', icon: Braces },
  { key: 'vision', label: '视觉输入', icon: ImageIcon },
] as const

const confirmOpen = ref(false)
const confirmKind = ref<'test' | 'models'>('test')
const modelOptions = computed(() => state.modelList.models)
const modelListMessage = computed(() => state.modelList.message)
const modelListError = computed(() => state.modelList.error)

function applyPreset(url: string): void {
  if (busy.value) return
  form.base_url = url
}

function openConfirm(kind: 'test' | 'models'): void {
  if (kind === 'test' && !canTest.value) return
  if (kind === 'models' && (busy.value || !form.base_url.trim())) return
  confirmKind.value = kind
  confirmOpen.value = true
}

function confirmAction(): void {
  const kind = confirmKind.value
  confirmOpen.value = false
  if (kind === 'models') void controller.fetchModels()
  else void controller.test('ai')
}

const dialogTitle = computed(() => (confirmKind.value === 'models' ? '获取模型列表' : '确认测试 AI 模型连接'))
const dialogTargetLabel = computed(() => 'API Base URL')
const dialogTarget = computed(() => form.base_url.trim() || '未填写')
const dialogNote = computed(() =>
  confirmKind.value === 'models'
    ? '将向该服务地址请求 /models 模型列表；服务商不支持时仍可手动填写模型名称。不会保存配置。'
    : '将向该服务地址发送 1 次最小模型文本请求，可能产生少量调用费用。仅文本生成会在成功后标记为已验证；其他能力仍为未验证。',
)
</script>

<template>
  <SettingsSectionHead
    eyebrow="AI 模型"
    title="连接你的模型服务"
    description="配置 OpenAI 兼容的聊天模型接口；保存后后续新请求使用新配置，正在执行的旧请求不受影响。"
    :configured="section?.configured ?? false"
    show-status
    :pending="section?.pending_restart ?? false"
    :applied="Boolean(section?.configured) && !section?.pending_restart"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Sparkles :size="16" /></span>
        <div>
          <h3 class="settings-card-title">模型服务</h3>
          <p class="settings-card-desc">API Key 只提交给本地后端，读取接口只返回“已配置 / 未配置”，不会回显明文。</p>
        </div>
      </div>
    </div>

    <div class="settings-kv-grid" style="margin-top: 0; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行 Base URL</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.base_url }">{{ runtime?.base_url || '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行模型</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.model_name }">{{ runtime?.model_name || '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">API Key</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.api_key_configured }">
          {{ runtime?.api_key_configured ? '已配置（不回显）' : '未配置' }}
        </span>
      </div>
    </div>

    <div class="settings-form">
      <div class="settings-field">
        <span class="settings-label"><span>快捷预设</span><small>只填入服务地址；任何 OpenAI 兼容接口都可手动填写</small></span>
        <div class="settings-chip-row">
          <button v-for="preset in presets" :key="preset.label" type="button" class="settings-preset" :disabled="busy" @click="applyPreset(preset.url)">
            {{ preset.label }}
          </button>
        </div>
      </div>

      <div class="settings-form-grid">
        <label class="settings-field is-full">
          <span class="settings-label">API Base URL</span>
          <input
            v-model="form.base_url"
            class="settings-input is-mono"
            type="url"
            inputmode="url"
            autocomplete="off"
            spellcheck="false"
            placeholder="https://api.example.com/v1"
            :disabled="busy"
            data-testid="settings-ai-base-url"
          />
          <span class="settings-hint">仅支持 http/https；不会跟随重定向。更改地址且留空 Key 时，需要明确确认后才复用已保存的密钥。</span>
        </label>

        <label class="settings-field">
          <span class="settings-label"><span>模型名称</span><small>可手动填写</small></span>
          <div class="settings-field-row">
            <input
              v-model="form.model_name"
              class="settings-input"
              type="text"
              autocomplete="off"
              spellcheck="false"
              placeholder="请输入模型名称，例如 deepseek-chat"
              list="settings-ai-model-list"
              :disabled="busy"
              data-testid="settings-ai-model-name"
            />
            <Button
              variant="outline"
              size="sm"
              :disabled="busy || !form.base_url.trim()"
              data-testid="settings-ai-models"
              @click="openConfirm('models')"
            >
              <RefreshCw :size="13" :class="{ 'sched-spin': state.modelList.loading }" />
              {{ state.modelList.loading ? '获取中…' : '获取模型列表' }}
            </Button>
          </div>
          <datalist id="settings-ai-model-list">
            <option v-for="model in modelOptions" :key="model" :value="model" />
          </datalist>
          <span v-if="modelListError" class="settings-result is-error" role="status">
            <CircleAlert :size="13" /><span>{{ modelListError }}</span>
          </span>
          <span v-else-if="modelListMessage" class="settings-hint">{{ modelListMessage }}</span>
        </label>

        <label class="settings-field">
          <span class="settings-label">
            <span>API Key</span>
            <span class="settings-status" :class="section?.saved.api_key_configured ? 'is-ok' : 'is-off'">
              {{ section?.saved.api_key_configured ? '已配置' : '未配置' }}
            </span>
          </span>
          <input
            v-model="form.api_key"
            class="settings-input is-mono"
            type="password"
            autocomplete="new-password"
            spellcheck="false"
            :disabled="busy || form.clear_secret"
            :placeholder="section?.saved.api_key_configured ? '已配置，留空保持不变；输入新值表示替换' : '请输入 API Key'"
            data-testid="settings-ai-api-key"
          />
          <label v-if="section?.saved.api_key_configured" class="settings-check">
            <input v-model="form.clear_secret" type="checkbox" :disabled="busy" data-testid="settings-ai-clear-secret" />
            <span>清除已保存的 API Key（不清除 Base URL 与模型名称，保存前会校验完整性）</span>
          </label>
        </label>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <p>服务地址已变更，但 API Key 仍留空。继续使用已保存的密钥会把它发送到新的服务地址：</p>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="form.confirm_secret_reuse" type="checkbox" :disabled="busy" data-testid="settings-ai-confirm-reuse" />
            <span>我确认把已保存的 API Key 发送到 {{ form.base_url.trim() || '新地址' }}。</span>
          </label>
        </div>
      </div>

      <SettingsResultBox v-if="saveResult" :ok="saveResult.ok" :message="saveResult.message" />
      <SettingsResultBox v-if="testResult" :ok="testResult.ok" :message="testResult.message" />

      <div class="settings-actions">
        <span v-if="keyBlocked" class="settings-hint">请先确认密钥复用，才能测试或保存。</span>
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="busy || !controller.dirtyFlags.value.ai" data-testid="settings-ai-cancel" @click="controller.reset('ai')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!canTest" data-testid="settings-ai-test" @click="openConfirm('test')">
          <Search :size="13" /> 测试连接
        </Button>
        <Button size="sm" :disabled="!canSave" data-testid="settings-ai-save" @click="void controller.save('ai')">
          {{ state.busy.ai === 'save' ? '保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div>
        <h3 class="settings-card-title">模型能力</h3>
        <p class="settings-card-desc">仅展示已由真实配置或实际检测确认的能力；不会仅凭模型名称做推断。普通连接测试只验证文本生成。</p>
      </div>
    </div>
    <div class="settings-capabilities">
      <div v-for="capability in capabilityDefs" :key="capability.key" class="settings-capability">
        <div class="settings-capability-top">
          <span class="flex items-center gap-1.5"><component :is="capability.icon" :size="13" /> {{ capability.label }}</span>
          <span class="settings-status" :class="section?.capabilities[capability.key].status === 'verified' ? 'is-ok' : 'is-off'">
            {{ section?.capabilities[capability.key].status === 'verified' ? '已验证' : '未验证' }}
          </span>
        </div>
        <p class="settings-capability-detail">{{ section?.capabilities[capability.key].detail || '尚未检测。' }}</p>
      </div>
    </div>
  </section>

  <SettingsTestDialog
    :open="confirmOpen"
    :title="dialogTitle"
    :target-label="dialogTargetLabel"
    :target="dialogTarget"
    :note="dialogNote"
    :busy="busy"
    :confirm-label="confirmKind === 'models' ? '确认获取' : '确认测试'"
    @update:open="confirmOpen = $event"
    @confirm="confirmAction"
  />
</template>
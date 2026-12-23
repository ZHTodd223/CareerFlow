<script setup lang="ts">
import { computed, ref } from 'vue'
import { BookOpen, Brain, CircleAlert, KeyRound, Search, ShieldCheck } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import SettingsResultBox from './SettingsResultBox.vue'
import SettingsSectionHead from './SettingsSectionHead.vue'
import SettingsTestDialog from './SettingsTestDialog.vue'
import type { SettingsController } from '@/composables/useSettingsWorkspace'

const props = defineProps<{ controller: SettingsController }>()
const controller = props.controller
const state = controller.state
const embedForm = state.forms.embedding
const memoryForm = state.forms.memory

const embedSection = computed(() => state.overview?.embedding ?? null)
const memorySection = computed(() => state.overview?.memory ?? null)
const embedBusy = computed(() => Boolean(state.busy.embedding))
const memoryBusy = computed(() => Boolean(state.busy.memory))
const embedTest = computed(() => state.testResults.embedding)
const embedSave = computed(() => state.saveResults.embedding)
const memorySave = computed(() => state.saveResults.memory)
const vector = computed(() => embedSection.value?.vector ?? null)
const needsReuseConfirm = computed(() => controller.requiresSecretReuse('embedding'))
const keyBlocked = computed(() => needsReuseConfirm.value && !embedForm.confirm_secret_reuse)
const embedCanTest = computed(() => {
  if (embedBusy.value || keyBlocked.value) return false
  if (embedForm.api_key.trim()) return true
  return Boolean(embedSection.value?.saved.api_key_configured) && !embedForm.clear_secret
})
const embedCanSave = computed(() => !embedBusy.value && !keyBlocked.value && controller.dirtyFlags.value.embedding)
const memoryCanSave = computed(() => !memoryBusy.value && controller.dirtyFlags.value.memory)

const vectorStatusLabel = computed(() => {
  switch (vector.value?.status) {
    case 'ready': return '可用'
    case 'not_indexed': return '尚未建库'
    case 'incompatible': return '需重建 / 独立索引'
    case 'legacy_unverified': return '旧索引身份未验证'
    default: return '未配置'
  }
})
const vectorStatusClass = computed(() => {
  if (vector.value?.status === 'ready') return 'is-ok'
  if (vector.value?.status === 'incompatible' || vector.value?.status === 'legacy_unverified') return 'is-warn'
  return 'is-off'
})
const knowledgeCount = computed(() => vector.value?.collections.knowledge.vector_count ?? 0)
const preferencesCount = computed(() => vector.value?.collections.preferences.vector_count ?? 0)
const embeddingIdentityChanged = computed(() => {
  const saved = embedSection.value?.saved
  if (!saved) return false
  const currentIdentity = `${embedForm.base_url.trim().replace(/\/+$/, '')}|${embedForm.model_name.trim()}`
  const savedIdentity = `${saved.base_url.trim().replace(/\/+$/, '')}|${saved.model_name}`
  return currentIdentity !== savedIdentity && (knowledgeCount.value > 0 || preferencesCount.value > 0)
})

const confirmOpen = ref(false)
function openConfirm(): void {
  if (!embedCanTest.value) return
  confirmOpen.value = true
}
function confirmAction(): void {
  confirmOpen.value = false
  void controller.test('embedding')
}
</script>

<template>
  <SettingsSectionHead
    eyebrow="知识库与记忆"
    title="配置 Embedding 与长期记忆"
    description="Embedding 连接用于知识库与偏好记忆；长期记忆开关真实影响 Agent 的记忆读写工具，而不只是前端显示。"
    :configured="embedSection?.configured ?? false"
    show-status
    :pending="embedSection?.pending_restart ?? false"
    :applied="Boolean(embedSection?.configured) && !embedSection?.pending_restart"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><BookOpen :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">Embedding 服务</h3>
          <p class="settings-card-desc">向量知识库与长期偏好使用同一个 Embedding 身份。连接测试只使用固定、无敏感信息的测试文本。</p>
        </div>
      </div>
    </div>

    <div class="settings-kv-grid" style="margin-top: 0; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行 Embedding</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !embedSection?.runtime.model_name }">
          {{ embedSection?.runtime.model_name || '未配置' }}
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">向量知识库状态</span>
        <span class="settings-kv-value">
          <span class="settings-status" :class="vectorStatusClass">{{ vectorStatusLabel }}</span>
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">向量数量（知识 / 偏好）</span>
        <span class="settings-kv-value" :class="{ 'is-muted': knowledgeCount + preferencesCount === 0 }">{{ knowledgeCount }} / {{ preferencesCount }}</span>
      </div>
    </div>

    <div class="settings-callout" :class="{ 'is-warn': vector?.status === 'incompatible' || vector?.status === 'legacy_unverified' }">
      <CircleAlert :size="14" />
      <div>
        <p>{{ vector?.message || '尚未读取向量状态。' }}</p>
        <p v-if="vector?.status === 'incompatible'" style="margin-top: 4px">
          不同 Embedding 模型即使向量维度相同，也不默认处于同一向量空间。旧索引已保留且不会被自动删除；当前模型使用独立索引，请运行
          <code class="settings-code" style="display: inline; padding: 2px 5px">python main.py --index</code>
          重新构建知识库。
        </p>
        <p v-if="vector?.status === 'legacy_unverified'" style="margin-top: 4px">
          旧索引尚未登记 Embedding 身份；若你曾更换模型，请重新构建或使用独立索引。
        </p>
      </div>
    </div>

    <div class="settings-form" style="margin-top: 14px">
      <div class="settings-form-grid">
        <label class="settings-field is-full">
          <span class="settings-label">Embedding API Base URL</span>
          <input
            v-model="embedForm.base_url"
            class="settings-input is-mono"
            type="url"
            inputmode="url"
            autocomplete="off"
            spellcheck="false"
            placeholder="https://api.example.com/v1"
            :disabled="embedBusy"
            data-testid="settings-embedding-base-url"
          />
        </label>
        <label class="settings-field">
          <span class="settings-label">Embedding 模型名称</span>
          <input
            v-model="embedForm.model_name"
            class="settings-input"
            type="text"
            autocomplete="off"
            spellcheck="false"
            placeholder="请输入 Embedding 模型名称"
            :disabled="embedBusy"
            data-testid="settings-embedding-model-name"
          />
          <span class="settings-hint">模型名称会参与向量索引身份隔离；更改后旧索引不会与新模型混用。</span>
        </label>
        <label class="settings-field">
          <span class="settings-label">
            <span>Embedding API Key</span>
            <span class="settings-status" :class="embedSection?.saved.api_key_configured ? 'is-ok' : 'is-off'">
              {{ embedSection?.saved.api_key_configured ? '已配置' : '未配置' }}
            </span>
          </span>
          <input
            v-model="embedForm.api_key"
            class="settings-input is-mono"
            type="password"
            autocomplete="new-password"
            spellcheck="false"
            :disabled="embedBusy || embedForm.clear_secret"
            :placeholder="embedSection?.saved.api_key_configured ? '已配置，留空保持不变；输入新值表示替换' : '请输入 Embedding API Key'"
            data-testid="settings-embedding-api-key"
          />
          <label v-if="embedSection?.saved.api_key_configured" class="settings-check">
            <input v-model="embedForm.clear_secret" type="checkbox" :disabled="embedBusy" data-testid="settings-embedding-clear-secret" />
            <span>清除已保存的 Embedding API Key</span>
          </label>
        </label>
      </div>

      <div v-if="embeddingIdentityChanged" class="settings-callout is-warn">
        <CircleAlert :size="14" />
        <p>
          Embedding 模型或服务地址已变更。保存后当前模型会使用<strong>独立向量索引</strong>，不会与旧向量混用，也不会自动删除旧索引；
          需要重建知识库（<code class="settings-code" style="display: inline; padding: 2px 5px">python main.py --index</code>）。
        </p>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <p>Embedding 服务地址已变更，但 API Key 仍留空。继续使用已保存的密钥会把它发送到新的服务地址：</p>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="embedForm.confirm_secret_reuse" type="checkbox" :disabled="embedBusy" data-testid="settings-embedding-confirm-reuse" />
            <span>我确认把已保存的 Embedding API Key 发送到 {{ embedForm.base_url.trim() || '新地址' }}。</span>
          </label>
        </div>
      </div>

      <SettingsResultBox v-if="embedSave" :ok="embedSave.ok" :message="embedSave.message" />
      <SettingsResultBox v-if="embedTest" :ok="embedTest.ok" :message="embedTest.message" />

      <div class="settings-actions">
        <span v-if="keyBlocked" class="settings-hint">请先确认密钥复用，才能测试或保存。</span>
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="embedBusy || !controller.dirtyFlags.value.embedding" data-testid="settings-embedding-cancel" @click="controller.reset('embedding')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!embedCanTest" data-testid="settings-embedding-test" @click="openConfirm">
          <Search :size="13" /> 测试 Embedding 连接
        </Button>
        <Button size="sm" :disabled="!embedCanSave" data-testid="settings-embedding-save" @click="void controller.save('embedding')">
          {{ state.busy.embedding === 'save' ? '保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Brain :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">长期记忆</h3>
          <p class="settings-card-desc">控制偏好保存与召回工具（save_memory / recall_memory）是否可用。关闭不会删除已有偏好或向量。</p>
        </div>
      </div>
      <div class="settings-section-status" style="padding-top: 0">
        <span class="settings-status" :class="memorySection?.runtime.long_term_memory_enabled ? 'is-ok' : 'is-off'">
          {{ memorySection?.runtime.long_term_memory_enabled ? '运行中已启用' : '运行中已停用' }}
        </span>
        <span v-if="memorySection?.pending_restart" class="settings-status is-warn">待重启</span>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[#e8eaf3] bg-[#fafbfe] px-3.5 py-3">
      <div>
        <p class="m-0 text-[12px] font-semibold text-[#2f3350]">启用长期记忆</p>
        <p class="settings-hint mt-1">保存后立即影响后续新请求；长驻 Agent 在下一次保存/召回前也会重新检查开关。</p>
      </div>
      <button
        type="button"
        class="settings-switch"
        :class="{ 'is-on': memoryForm.long_term_memory_enabled }"
        role="switch"
        :aria-checked="memoryForm.long_term_memory_enabled"
        aria-label="长期记忆启用开关"
        :disabled="memoryBusy"
        data-testid="settings-memory-toggle"
        @click="memoryForm.long_term_memory_enabled = !memoryForm.long_term_memory_enabled"
      >
        <span class="settings-switch-thumb" />
      </button>
    </div>
    <p v-if="!embedSection?.configured" class="settings-hint" style="margin-top: 8px">
      当前 Embedding 未配置：即使长期记忆开关启用，记忆工具也不会注册；请先完成上方 Embedding 配置。
    </p>
    <div class="settings-callout" style="margin-top: 12px">
      <ShieldCheck :size="14" />
      <p>关闭长期记忆只停用后续记忆读写，不删除已有偏好集合或向量；重新启用后可继续使用已有记忆。</p>
    </div>

    <div style="margin-top: 12px">
      <SettingsResultBox v-if="memorySave" :ok="memorySave.ok" :message="memorySave.message" />
    </div>

    <div class="settings-actions">
      <span class="settings-actions-spacer" />
      <Button variant="outline" size="sm" :disabled="memoryBusy || !controller.dirtyFlags.value.memory" data-testid="settings-memory-cancel" @click="controller.reset('memory')">
        取消修改
      </Button>
      <Button size="sm" :disabled="!memoryCanSave" data-testid="settings-memory-save" @click="void controller.save('memory')">
        {{ state.busy.memory === 'save' ? '保存中…' : '保存长期记忆开关' }}
      </Button>
    </div>
  </section>

  <SettingsTestDialog
    :open="confirmOpen"
    title="确认测试 Embedding 连接"
    target-label="Embedding API Base URL"
    :target="embedForm.base_url.trim() || '未填写'"
    note="将使用固定、无敏感信息的测试文本向该服务地址发送 1 次 Embedding 请求，可能产生少量调用费用；不会使用真实简历、邮件、投递记录或用户记忆。"
    :busy="embedBusy"
    @update:open="confirmOpen = $event"
    @confirm="confirmAction"
  />
</template>
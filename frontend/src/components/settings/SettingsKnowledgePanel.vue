<script setup lang="ts">
import { computed, ref } from 'vue'
import { BookOpen, Brain, CircleAlert, KeyRound, Search, X } from 'lucide-vue-next'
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
    case 'incompatible': return '需重建'
    case 'legacy_unverified': return '旧索引待确认'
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

const hideIndexHint = ref(false)
const indexOpen = ref(false)
const indexLabel = computed(() => vector.value?.status === 'not_indexed' ? '建立知识库' : '重建知识库')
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
    category="知识库与记忆"
    title="管理知识库与偏好"
    description="用 Embedding 模型为资料建立索引，选择是否让助手记住你的求职偏好。"
    :configured="embedSection?.configured ?? false"
    show-status
    :pending="embedSection?.pending_restart ?? false"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><BookOpen :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">Embedding 服务</h3>
        </div>
      </div>
      <Button v-if="embedSection?.configured" size="sm" variant="outline" data-testid="settings-knowledge-index"
        :disabled="embedBusy || embedSection.pending_restart || controller.dirtyFlags.value.embedding"
        @click="indexOpen = true">
        {{ state.busy.embedding === 'index' ? '建库中…' : indexLabel }}
      </Button>
    </div>

    <div class="settings-kv-grid" style="margin-top: 0; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前模型</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !embedSection?.runtime.model_name }">
          {{ embedSection?.runtime.model_name || '未配置' }}
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">知识库</span>
        <span class="settings-kv-value">
          <span class="settings-status" :class="vectorStatusClass">{{ vectorStatusLabel }}</span>
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">向量数（知识 / 偏好）</span>
        <span class="settings-kv-value" :class="{ 'is-muted': knowledgeCount + preferencesCount === 0 }">{{ knowledgeCount }} / {{ preferencesCount }}</span>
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
            :placeholder="embedSection?.saved.api_key_configured ? '留空保留原值' : '请输入 Embedding API Key'"
            data-testid="settings-embedding-api-key"
          />
          <label v-if="embedSection?.saved.api_key_configured" class="settings-check">
            <input v-model="embedForm.clear_secret" type="checkbox" :disabled="embedBusy" data-testid="settings-embedding-clear-secret" />
            <span>清除已保存的 Embedding API Key</span>
          </label>
        </label>
      </div>

      <div v-if="embeddingIdentityChanged && !hideIndexHint" class="settings-callout is-warn">
        <CircleAlert :size="14" /><p>切换模型或地址后，请重建知识库。旧索引将保留。</p>
        <button class="settings-dismiss" type="button" aria-label="关闭提示" @click="hideIndexHint = true">
          <X :size="14" />
        </button>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="embedForm.confirm_secret_reuse" type="checkbox" :disabled="embedBusy" data-testid="settings-embedding-confirm-reuse" />
            <span>我确认把已保存的 Embedding API Key 发送到 {{ embedForm.base_url.trim() || '新地址' }}。</span>
          </label>
        </div>
      </div>

      <SettingsResultBox v-if="embedSave" :ok="embedSave.ok" :message="embedSave.message" @close="state.saveResults.embedding = null" />
      <SettingsResultBox v-if="embedTest" :ok="embedTest.ok" :message="embedTest.message" @close="state.testResults.embedding = null" />

      <div class="settings-actions">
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
        </div>
      </div>
      <div class="settings-section-status" style="padding-top: 0">
        <span class="settings-status" :class="memorySection?.runtime.long_term_memory_enabled ? 'is-ok' : 'is-off'">
          {{ memorySection?.runtime.long_term_memory_enabled ? '已启用' : '已停用' }}
        </span>
        <span v-if="memorySection?.pending_restart" class="settings-status is-warn">待重启</span>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[#e8eaf3] bg-[#fafbfe] px-3.5 py-3">
      <div>
        <p class="m-0 text-[12px] font-semibold text-[#2f3350]">记住我的偏好</p>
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
      请先配置 Embedding 服务。
    </p>

    <div style="margin-top: 12px">
      <SettingsResultBox v-if="memorySave" :ok="memorySave.ok" :message="memorySave.message" @close="state.saveResults.memory = null" />
    </div>

    <div class="settings-actions">
      <span class="settings-actions-spacer" />
      <Button variant="outline" size="sm" :disabled="memoryBusy || !controller.dirtyFlags.value.memory" data-testid="settings-memory-cancel" @click="controller.reset('memory')">
        取消修改
      </Button>
      <Button size="sm" :disabled="!memoryCanSave" data-testid="settings-memory-save" @click="void controller.save('memory')">
        {{ state.busy.memory === 'save' ? '保存中…' : '保存配置' }}
      </Button>
    </div>
  </section>

  <SettingsTestDialog
    v-model:open="indexOpen"
    :title="indexLabel"
    target-label="Embedding 服务"
    :target="embedSection?.runtime.base_url || ''"
    note="将 data/knowledge 中的 TXT、PDF 文本发送到以下服务，可能产生费用。已移除资料的索引片段将同步删除。"
    :busy="embedBusy"
    confirm-label="同意并开始"
    @confirm="indexOpen = false; controller.indexKnowledge()"
  />

  <SettingsTestDialog
    :open="confirmOpen"
    title="测试 Embedding 连接"
    target-label="Embedding API Base URL"
    :target="embedForm.base_url.trim() || '未填写'"
    note="发送一段示例文本，可能产生少量费用。"
    :busy="embedBusy"
    @update:open="confirmOpen = $event"
    @confirm="confirmAction"
  />
</template>

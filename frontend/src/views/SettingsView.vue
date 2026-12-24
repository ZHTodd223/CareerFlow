<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { BookOpen, CircleAlert, Globe, Mail, RefreshCw, Server, Sparkles, TriangleAlert, X } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { formatDateTimeCn } from '@/lib/applications'
import SettingsAiPanel from '@/components/settings/SettingsAiPanel.vue'
import SettingsUnsavedDialog from '@/components/settings/SettingsUnsavedDialog.vue'
import { useSettingsWorkspace } from '@/composables/useSettingsWorkspace'
import type { SettingsGroup, SettingsSectionKey } from '@/types/settings'

const SettingsKnowledgePanel = defineAsyncComponent(() => import('@/components/settings/SettingsKnowledgePanel.vue'))
const SettingsMailPanel = defineAsyncComponent(() => import('@/components/settings/SettingsMailPanel.vue'))
const SettingsSourcesPanel = defineAsyncComponent(() => import('@/components/settings/SettingsSourcesPanel.vue'))
const SettingsSystemPanel = defineAsyncComponent(() => import('@/components/settings/SettingsSystemPanel.vue'))

const controller = useSettingsWorkspace()
const state = controller.state

const sections: Array<{ key: SettingsSectionKey; label: string; index: string; icon: typeof Sparkles }> = [
  { key: 'ai', label: 'AI 模型', index: '01', icon: Sparkles },
  { key: 'mail', label: '招聘邮箱', index: '02', icon: Mail },
  { key: 'sources', label: '岗位数据源', index: '03', icon: Globe },
  { key: 'knowledge', label: '知识库与记忆', index: '04', icon: BookOpen },
  { key: 'system', label: '数据与系统', index: '05', icon: Server },
]
const sectionLabels: Record<SettingsGroup, string> = {
  ai: 'AI 模型',
  mail: '招聘邮箱',
  offerdao: 'OfferDao',
  jobradar: 'Job Radar',
  embedding: 'Embedding',
  memory: '长期记忆',
  database: 'MySQL / 业务存储',
}

const activeSection = ref<SettingsSectionKey>('ai')
const overview = computed(() => state.overview)
const dismissedRevision = ref<number>()
const pendingLabels = computed(() =>
  (overview.value?.pending_restart ?? []).map((group) => sectionLabels[group]).join('、'),
)
const saving = computed(() => Object.values(state.busy).includes('save'))
const anyBusy = computed(() => Object.values(state.busy).some((value) => value !== null))

function resetSection(section: SettingsSectionKey): void {
  if (section === 'ai') controller.reset('ai')
  else if (section === 'mail') controller.reset('mail')
  else if (section === 'sources') {
    controller.reset('offerdao')
    controller.reset('jobradar')
  } else if (section === 'knowledge') {
    controller.reset('embedding')
    controller.reset('memory')
  } else controller.reset('database')
}

const unsavedOpen = ref(false)
const unsavedMessage = ref('')
let unsavedResolve: ((value: boolean) => void) | null = null
function askDiscard(message: string): Promise<boolean> {
  unsavedMessage.value = message
  unsavedOpen.value = true
  return new Promise((resolve) => {
    unsavedResolve = resolve
  })
}
function finishDiscard(discard: boolean): void {
  unsavedOpen.value = false
  const resolve = unsavedResolve
  unsavedResolve = null
  resolve?.(discard)
}

async function selectSection(next: SettingsSectionKey): Promise<void> {
  if (next === activeSection.value || anyBusy.value) return
  if (controller.sectionDirty(activeSection.value)) {
    const label = sections.find((item) => item.key === activeSection.value)?.label ?? '当前分类'
    const discard = await askDiscard(`「${label}」中还有尚未保存的修改。离开后这些修改将丢失。`)
    if (!discard) return
    resetSection(activeSection.value)
  }
  activeSection.value = next
}

async function reloadSettings(): Promise<void> {
  if (anyBusy.value) return
  if (controller.anyDirty.value) {
    const discard = await askDiscard('当前设置页有尚未保存的修改。刷新会丢弃这些修改。')
    if (!discard) return
  }
  await controller.load()
}

function handleBeforeUnload(event: BeforeUnloadEvent): void {
  if (!controller.anyDirty.value) return
  event.preventDefault()
  event.returnValue = ''
}

onMounted(() => {
  window.addEventListener('beforeunload', handleBeforeUnload)
  void controller.load()
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', handleBeforeUnload)
})
onBeforeRouteLeave(async () => {
  if (!controller.anyDirty.value) return true
  return await askDiscard('当前设置页有尚未保存的修改，离开后这些修改将丢失。')
})
</script>

<template>
  <div class="settings-page">
    <header class="settings-intro">
      <div>
        <p class="settings-kicker">系统设置 · Settings</p>
        <h2 class="settings-intro-title">管理你的求职工作空间</h2>
        <p class="settings-intro-sub">连接 AI 服务、招聘邮箱和岗位数据源，管理知识库与本地存储。</p>
      </div>
      <div class="settings-intro-side">
        <span v-if="controller.isMock" class="settings-status is-mock">演示模式</span>
        <template v-else-if="overview?.store_ok">
          <span v-if="saving" class="settings-status is-info">保存中…</span>
          <span v-else-if="controller.anyDirty.value" class="settings-status is-warn">有未保存的修改</span>
          <span v-else class="settings-status is-ok">{{ overview.saved_at ? '设置已保存' : '使用当前配置' }}</span>
          <span v-if="overview.saved_at" class="settings-intro-meta">上次保存 {{ formatDateTimeCn(overview.saved_at) }}</span>
        </template>
        <Button
          variant="ghost"
          size="sm"
          :disabled="state.loading || anyBusy"
          data-testid="settings-reload"
          @click="void reloadSettings()"
        >
          <RefreshCw :size="13" :class="{ 'sched-spin': state.loading }" />
          {{ state.loading ? '读取中…' : '刷新' }}
        </Button>
      </div>
    </header>

    <div v-if="pendingLabels && dismissedRevision !== overview?.revision" class="settings-banner settings-banner--warn" role="status" data-testid="settings-pending-banner">
      <TriangleAlert :size="14" />
      <span>重启后端后生效 · {{ pendingLabels }}</span>
      <button class="settings-dismiss" type="button" aria-label="关闭提示" @click="dismissedRevision = overview?.revision">
        <X :size="14" />
      </button>
    </div>
    <div v-if="overview && !overview.store_ok" class="settings-banner settings-banner--error" role="alert">
      <CircleAlert :size="14" />
      <span>{{ overview.store_message }}</span>
    </div>

    <div v-if="state.loadError && !overview" class="settings-error-state" role="alert">
      <h2>无法读取设置</h2>
      <p>{{ state.loadError }}</p>
      <Button size="sm" :disabled="state.loading" data-testid="settings-retry" @click="void controller.load()">
        <RefreshCw :size="13" /> 重试读取
      </Button>
    </div>

    <div v-else class="settings-layout">
      <aside class="settings-nav" aria-label="设置分类">
        <p class="settings-nav-title">设置分类</p>
        <div class="settings-nav-list" role="tablist" aria-label="系统设置分组">
          <button
            v-for="item in sections"
            :key="item.key"
            type="button"
            role="tab"
            class="settings-nav-item"
            :class="{ 'is-active': activeSection === item.key }"
            :aria-selected="activeSection === item.key"
            :aria-controls="`settings-panel-${item.key}`"
            :disabled="anyBusy"
            :data-testid="`settings-tab-${item.key}`"
            @click="void selectSection(item.key)"
          >
            <component :is="item.icon" :size="15" :stroke-width="1.9" />
            <span>{{ item.label }}</span>
            <span v-if="controller.sectionDirty(item.key)" class="settings-nav-dot" title="有未保存修改" aria-label="有未保存修改" />
            <span v-else class="settings-nav-index">{{ item.index }}</span>
          </button>
        </div>
      </aside>

      <div class="settings-panel">
        <div v-if="state.loading && !overview" class="settings-loading-grid" aria-live="polite">
          <p class="settings-hint">正在加载…</p>
          <div class="settings-skeleton" />
          <div class="settings-skeleton" />
          <div class="settings-skeleton" />
        </div>

        <template v-else-if="overview">
          <div v-if="activeSection === 'ai'" id="settings-panel-ai" role="tabpanel">
            <SettingsAiPanel :controller="controller" />
          </div>
          <div v-if="activeSection === 'mail'" id="settings-panel-mail" role="tabpanel">
            <SettingsMailPanel :controller="controller" />
          </div>
          <div v-if="activeSection === 'sources'" id="settings-panel-sources" role="tabpanel">
            <SettingsSourcesPanel :controller="controller" />
          </div>
          <div v-if="activeSection === 'knowledge'" id="settings-panel-knowledge" role="tabpanel">
            <SettingsKnowledgePanel :controller="controller" />
          </div>
          <div v-if="activeSection === 'system'" id="settings-panel-system" role="tabpanel">
            <SettingsSystemPanel :controller="controller" />
          </div>
        </template>
      </div>
    </div>

    <SettingsUnsavedDialog
      :open="unsavedOpen"
      :message="unsavedMessage"
      @update:open="(open) => { if (!open) finishDiscard(false) }"
      @discard="finishDiscard(true)"
    />
  </div>
</template>

<style scoped>
.settings-panel > [role='tabpanel'] { display: grid; gap: 14px; }
</style>

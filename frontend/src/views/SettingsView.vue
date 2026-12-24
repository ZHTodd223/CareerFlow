<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { BookOpen, CircleAlert, Globe, Mail, RefreshCw, Server, ShieldCheck, Sparkles, TriangleAlert } from 'lucide-vue-next'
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
const pendingLabels = computed(() =>
  (overview.value?.pending_restart ?? []).map((group) => sectionLabels[group]).join('、'),
)
const anyBusy = computed(() => Object.values(state.busy).some((value) => value !== null))
const saving = computed(() => Object.values(state.busy).some((value) => value === 'save'))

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
    const discard = await askDiscard('当前设置页有尚未保存的修改。重新读取会丢弃这些修改。')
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
    <section class="settings-intro">
      <div>
        <p class="settings-intro-kicker">系统设置 · Settings</p>
        <h2 class="settings-intro-title">管理你的求职工作空间。</h2>
        <p class="settings-intro-sub">配置 AI 服务、招聘邮箱、岗位数据源与本地存储。</p>
      </div>
      <div class="settings-intro-side">
        <span class="settings-mode-pill" :class="{ 'is-real': !controller.isMock }">
          {{ controller.isMock ? '合成演示模式' : '真实配置模式' }}
        </span>
        <span class="settings-intro-meta">
          配置版本 v{{ overview?.revision ?? 0 }}
          <template v-if="overview?.saved_at"> · 保存于 {{ formatDateTimeCn(overview.saved_at) }}</template>
        </span>
        <Button
          variant="ghost"
          size="sm"
          :disabled="state.loading || anyBusy"
          data-testid="settings-reload"
          @click="void reloadSettings()"
        >
          <RefreshCw :size="13" :class="{ 'sched-spin': state.loading }" />
          {{ state.loading ? '读取中…' : '重新读取' }}
        </Button>
      </div>
    </section>

    <div v-if="controller.isMock" class="settings-banner settings-banner--mock" role="status">
      <TriangleAlert :size="14" />
      <span>当前为合成演示模式：表单、检测与保存都是前端内存模拟，不会请求真实业务 API，也不会发送任何真实凭据。所有数据均为合成数据。</span>
    </div>
    <div v-if="pendingLabels" class="settings-banner settings-banner--warn" role="status" data-testid="settings-pending-banner">
      <TriangleAlert :size="14" />
      <span>有配置已保存但尚未生效，等待重启后端：<strong>{{ pendingLabels }}</strong>。当前运行仍使用旧配置；重启后以“当前运行”状态为准。</span>
    </div>
    <div v-if="overview && !overview.store_ok" class="settings-banner settings-banner--error" role="alert">
      <CircleAlert :size="14" />
      <span>{{ overview.store_message }}</span>
    </div>

    <div v-if="state.loadError && !overview" class="settings-error-state" role="alert">
      <h2>无法读取设置</h2>
      <p>{{ state.loadError }}。真实模式不会回退到合成数据；请确认本地 FastAPI 后端可访问后重试。</p>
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
        <div class="settings-nav-hint">
          <ShieldCheck :size="13" />
          <p>密钥只提交给本地后端；读取接口只返回“已配置 / 未配置”，不会回显明文。页面不会自动调用外部服务。</p>
        </div>
      </aside>

      <div class="settings-panel">
        <div v-if="state.loading && !overview" class="settings-loading-grid" aria-live="polite">
          <p class="settings-hint">正在读取配置与已有状态…</p>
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
    <p v-if="saving" class="settings-hint" aria-live="polite">正在保存配置，请稍候…</p>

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

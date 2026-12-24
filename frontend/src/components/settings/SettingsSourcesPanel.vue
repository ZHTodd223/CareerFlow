<script setup lang="ts">
import { computed, ref } from 'vue'
import { Database, Globe, RefreshCw, Search } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { formatDateTimeCn } from '@/lib/applications'
import SettingsResultBox from './SettingsResultBox.vue'
import SettingsSectionHead from './SettingsSectionHead.vue'
import SettingsTestDialog from './SettingsTestDialog.vue'
import type { SettingsController } from '@/composables/useSettingsWorkspace'

const props = defineProps<{ controller: SettingsController }>()
const controller = props.controller
const state = controller.state
const offerForm = state.forms.offerdao
const radarForm = state.forms.jobradar

const offerSection = computed(() => state.overview?.offerdao ?? null)
const radarSection = computed(() => state.overview?.jobradar ?? null)
const offerBusy = computed(() => Boolean(state.busy.offerdao))
const radarBusy = computed(() => Boolean(state.busy.jobradar))
const offerTest = computed(() => state.testResults.offerdao)
const radarTest = computed(() => state.testResults.jobradar)
const offerSave = computed(() => state.saveResults.offerdao)
const radarSave = computed(() => state.saveResults.jobradar)
const directory = computed(() => radarSection.value?.directory ?? null)
const snapshot = computed(() => directory.value?.snapshot ?? null)

const offerCanTest = computed(() => {
  if (offerBusy.value) return false
  if (offerForm.api_key.trim()) return true
  return Boolean(offerSection.value?.saved.api_key_configured) && !offerForm.clear_secret
})
const offerCanSave = computed(() => !offerBusy.value && controller.dirtyFlags.value.offerdao)
const radarCanTest = computed(() => !radarBusy.value && Boolean(radarForm.home.trim()))
const updateTime = computed({
  get: () => [radarForm.hour, radarForm.minute].map(n => String(n).padStart(2, '0')).join(':'),
  set: (time: string) => {
    if (!time) return
    const [hour = 6, minute = 0] = time.split(':').map(Number)
    radarForm.hour = hour
    radarForm.minute = minute
  },
})
const radarCanSave = computed(() => !radarBusy.value && controller.dirtyFlags.value.jobradar
  && (!radarForm.auto_update || Boolean(radarForm.home.trim())))
const directoryAvailable = computed(() => Boolean(directory.value?.exists && directory.value.is_dir && directory.value.readable))

const directoryStatusLabel = computed(() => (directoryAvailable.value ? '目录可用' : directory.value?.exists ? '目录不可读' : '目录不可用'))
const snapshotStatusLabel = computed(() => (snapshot.value?.available ? '可读' : '快照不可读'))
const lastRunLabel = computed(() => {
  const outcome = snapshot.value?.last_run_outcome
  if (outcome === 'success') return '更新成功'
  if (outcome === 'no_update') return '无需更新'
  if (outcome === 'failed') return '更新失败'
  return ''
})

const offerConfirmOpen = ref(false)
const radarConfirmOpen = ref(false)
function runOfferTest(): void {
  offerConfirmOpen.value = false
  void controller.test('offerdao')
}
function runRadarTest(): void {
  radarConfirmOpen.value = false
  void controller.test('jobradar')
}
</script>

<template>
  <SettingsSectionHead
    category="岗位数据源"
    title="选择岗位信息来源"
    description="用 OfferDao 在线搜索岗位，或从 Job Radar 本地快照中查找岗位。"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Globe :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">OfferDao · 在线岗位搜索</h3>
        </div>
      </div>
      <div class="settings-section-status" style="padding-top: 0">
        <span class="settings-status" :class="offerSection?.configured ? 'is-ok' : 'is-off'">
          {{ offerSection?.configured ? '已配置' : '未配置' }}
        </span>
        <span v-if="offerSection?.pending_restart" class="settings-status is-warn">待重启</span>
      </div>
    </div>

    <div class="settings-form">
      <label class="settings-field">
        <span class="settings-label">
          <span>OfferDao API Key</span>
        </span>
        <input
          v-model="offerForm.api_key"
          class="settings-input is-mono"
          type="password"
          autocomplete="new-password"
          spellcheck="false"
          :disabled="offerBusy || offerForm.clear_secret"
          :placeholder="offerSection?.saved.api_key_configured ? '留空保留原值' : '请输入 OfferDao 个人 API Key'"
          data-testid="settings-offerdao-api-key"
        />
        <label v-if="offerSection?.saved.api_key_configured" class="settings-check">
          <input v-model="offerForm.clear_secret" type="checkbox" :disabled="offerBusy" data-testid="settings-offerdao-clear-secret" />
          <span>清除已保存的 OfferDao API Key</span>
        </label>
      </label>
      <SettingsResultBox v-if="offerSave" :ok="offerSave.ok" :message="offerSave.message" @close="state.saveResults.offerdao = null" />
      <SettingsResultBox v-if="offerTest" :ok="offerTest.ok" :message="offerTest.message" @close="state.testResults.offerdao = null" />
      <div class="settings-actions">
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="offerBusy || !controller.dirtyFlags.value.offerdao" data-testid="settings-offerdao-cancel" @click="controller.reset('offerdao')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!offerCanTest" data-testid="settings-offerdao-test" @click="offerConfirmOpen = true">
          <Search :size="13" /> 测试连接
        </Button>
        <Button size="sm" :disabled="!offerCanSave" data-testid="settings-offerdao-save" @click="void controller.save('offerdao')">
          {{ state.busy.offerdao === 'save' ? '保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Database :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">Job Radar · 本地岗位快照</h3>
        </div>
      </div>
      <div class="settings-section-status" style="padding-top: 0">
        <span class="settings-status" :class="radarSection?.configured ? 'is-ok' : 'is-off'">
          {{ radarSection?.configured ? '已配置' : '未配置' }}
        </span>
        <span v-if="radarSection?.pending_restart" class="settings-status is-warn">待重启</span>
      </div>
    </div>

    <div class="settings-kv-grid settings-snapshot">
      <div class="settings-kv">
        <span class="settings-kv-label">目录</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !directoryAvailable }">{{ directoryStatusLabel }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">快照状态</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !snapshot?.available }">{{ snapshotStatusLabel }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">采集时间</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !snapshot?.data_as_of }">{{ snapshot?.data_as_of ? formatDateTimeCn(snapshot.data_as_of) : '未知' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">最近更新</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !snapshot?.last_run_finished_at }">
          {{ snapshot?.last_run_finished_at ? formatDateTimeCn(snapshot.last_run_finished_at) : '暂无记录' }}
          <template v-if="lastRunLabel"> · {{ lastRunLabel }}</template>
        </span>
      </div>
    </div>
    <div class="settings-form" style="margin-top: 14px">
      <label class="settings-field">
        <span class="settings-label">本地数据目录 <small>服务器路径</small></span>
        <input
          v-model="radarForm.home"
          class="settings-input is-mono"
          type="text"
          autocomplete="off"
          spellcheck="false"
          placeholder="例如 .runtime/jobradar 或 F:\\data\\jobradar"
          :disabled="radarBusy"
          data-testid="settings-jobradar-home"
        />
      </label>
      <div class="flex flex-wrap items-center gap-3">
        <label class="settings-check">
          <input v-model="radarForm.auto_update" type="checkbox" :disabled="radarBusy" data-testid="settings-jobradar-auto" />
          每日自动更新
        </label>
        <label v-if="radarForm.auto_update" class="flex items-center gap-2">
          <input v-model="updateTime" type="time" required class="settings-input" aria-label="每日更新时间" :disabled="radarBusy" />
          <span class="settings-hint whitespace-nowrap">北京时间</span>
        </label>
        <span v-if="controller.dirtyFlags.value.jobradar" class="settings-hint">保存后可立即更新</span>
        <Button variant="outline" size="sm" class="ml-auto" data-testid="settings-jobradar-update"
          :disabled="radarBusy || !directoryAvailable || controller.dirtyFlags.value.jobradar || radarSection?.pending_restart"
          @click="void controller.updateRadar()">
          <RefreshCw :size="13" :class="{ 'sched-spin': state.busy.jobradar === 'update' }" />
          {{ state.busy.jobradar === 'update' ? '更新中…' : '立即更新' }}
        </Button>
      </div>
      <SettingsResultBox v-if="radarSave" :ok="radarSave.ok" :message="radarSave.message" @close="state.saveResults.jobradar = null" />
      <SettingsResultBox v-if="radarTest" :ok="radarTest.ok" :message="radarTest.message" @close="state.testResults.jobradar = null" />
      <div class="settings-actions">
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="radarBusy || !controller.dirtyFlags.value.jobradar" data-testid="settings-jobradar-cancel" @click="controller.reset('jobradar')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!radarCanTest" data-testid="settings-jobradar-test" @click="radarConfirmOpen = true">
          <RefreshCw :size="13" /> 检查目录
        </Button>
        <Button size="sm" :disabled="!radarCanSave" data-testid="settings-jobradar-save" @click="void controller.save('jobradar')">
          {{ state.busy.jobradar === 'save' ? '保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <SettingsTestDialog
    :open="offerConfirmOpen"
    title="测试 OfferDao 连接"
    target-label="OfferDao 官方搜索接口"
    target="https://offerdao.ai"
    note="向 OfferDao 查询一条岗位信息。"
    :busy="offerBusy"
    @update:open="offerConfirmOpen = $event"
    @confirm="runOfferTest"
  />
  <SettingsTestDialog
    :open="radarConfirmOpen"
    title="检查本地目录"
    target-label="数据目录"
    :target="radarForm.home.trim() || '未填写'"
    note="检查目录和快照是否可读。"
    :busy="radarBusy"
    @update:open="radarConfirmOpen = $event"
    @confirm="runRadarTest"
  />
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { Clock3, Database, Globe, RefreshCw, Search, ShieldCheck } from 'lucide-vue-next'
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
const radarCanSave = computed(() => !radarBusy.value && controller.dirtyFlags.value.jobradar)
const directoryAvailable = computed(() => Boolean(directory.value?.exists && directory.value.is_dir && directory.value.readable))

const directoryStatusLabel = computed(() => (directoryAvailable.value ? '目录可用' : directory.value?.exists ? '目录不可读' : '目录不可用'))
const snapshotStatusLabel = computed(() => (snapshot.value?.available ? '活动快照可读' : '快照不可读'))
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
    eyebrow="岗位数据源"
    title="选择岗位信息来源"
    description="OfferDao 在线搜索与 Job Radar 本地快照是相互独立的来源；分别配置、分别检测，不相互替代成功结果。"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Globe :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">OfferDao · 在线岗位搜索</h3>
          <p class="settings-card-desc">API 地址由现有实现固定为官方服务，不提供可配置地址；仅编辑个人 API Key。</p>
        </div>
      </div>
      <div class="settings-section-status" style="padding-top: 0">
        <span class="settings-status" :class="offerSection?.configured ? 'is-ok' : 'is-off'">
          {{ offerSection?.configured ? '已配置' : '未配置' }}
        </span>
        <span v-if="offerSection?.pending_restart" class="settings-status is-warn">待重启</span>
      </div>
    </div>

    <div class="settings-kv-grid" style="margin-top: 0; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">官方 API 地址（只读）</span>
        <span class="settings-kv-value" style="font-family: ui-monospace, Consolas, monospace; font-size: 11px">https://offerdao.ai</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行 API Key</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !offerSection?.runtime.api_key_configured }">
          {{ offerSection?.runtime.api_key_configured ? '已配置（不回显）' : '未配置' }}
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">在线服务状态</span>
        <span class="settings-kv-value is-muted">未自动检测 · 需手动测试</span>
      </div>
    </div>

    <div class="settings-form">
      <label class="settings-field">
        <span class="settings-label">
          <span>OfferDao API Key</span>
          <span class="settings-status" :class="offerSection?.saved.api_key_configured ? 'is-ok' : 'is-off'">
            {{ offerSection?.saved.api_key_configured ? '已配置' : '未配置' }}
          </span>
        </span>
        <input
          v-model="offerForm.api_key"
          class="settings-input is-mono"
          type="password"
          autocomplete="new-password"
          spellcheck="false"
          :disabled="offerBusy || offerForm.clear_secret"
          :placeholder="offerSection?.saved.api_key_configured ? '已配置，留空保持不变；输入新值表示替换' : '请输入 OfferDao 个人 API Key'"
          data-testid="settings-offerdao-api-key"
        />
        <label v-if="offerSection?.saved.api_key_configured" class="settings-check">
          <input v-model="offerForm.clear_secret" type="checkbox" :disabled="offerBusy" data-testid="settings-offerdao-clear-secret" />
          <span>清除已保存的 OfferDao API Key</span>
        </label>
        <span class="settings-hint">留空表示保留原 Key；输入新值表示替换。测试会向官方搜索接口发送 1 次最小请求（limit=1），不登记岗位、不修改收藏或投递记录。</span>
      </label>
      <SettingsResultBox v-if="offerSave" :ok="offerSave.ok" :message="offerSave.message" />
      <SettingsResultBox v-if="offerTest" :ok="offerTest.ok" :message="offerTest.message" />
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
          <p class="settings-card-desc">目录由后端在服务器本机验证；浏览器文件选择器返回的虚拟路径不会被当作真实服务器路径。</p>
        </div>
      </div>
      <div class="settings-section-status" style="padding-top: 0">
        <span class="settings-status" :class="radarSection?.configured ? 'is-ok' : 'is-off'">
          {{ radarSection?.configured ? '已配置' : '未配置' }}
        </span>
        <span v-if="radarSection?.pending_restart" class="settings-status is-warn">待重启</span>
      </div>
    </div>

    <div class="settings-kv-grid" style="margin-top: 0; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">目录可用性</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !directoryAvailable }">{{ directoryStatusLabel }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">快照状态</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !snapshot?.available }">{{ snapshotStatusLabel }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">数据截至（实际采集时间）</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !snapshot?.data_as_of }">{{ snapshot?.data_as_of ? formatDateTimeCn(snapshot.data_as_of) : '未知' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">最近一次更新记录</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !snapshot?.last_run_finished_at }">
          {{ snapshot?.last_run_finished_at ? formatDateTimeCn(snapshot.last_run_finished_at) : '暂无记录' }}
          <template v-if="lastRunLabel"> · {{ lastRunLabel }}</template>
        </span>
      </div>
      <div class="settings-kv" style="grid-column: span 2">
        <span class="settings-kv-label">快照说明</span>
        <span class="settings-kv-value is-muted">{{ snapshot?.message || '尚未读取到快照状态。' }}</span>
      </div>
    </div>

    <div class="settings-callout is-warn">
      <Clock3 :size="14" />
      <p>快照可读只说明本地快照文件可读取，<strong>不代表招聘信息仍然有效</strong>；在线服务可用也不代表本地快照存在。Job Radar 只读取已有快照，不会自动下载或触发后台刷新。</p>
    </div>

    <div class="settings-form" style="margin-top: 14px">
      <label class="settings-field">
        <span class="settings-label">本地数据目录 <small>后端服务器本机路径</small></span>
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
        <span class="settings-hint">由后端验证目录存在且可读；保存后会用于后续查询。空值表示未配置。</span>
      </label>
      <SettingsResultBox v-if="radarSave" :ok="radarSave.ok" :message="radarSave.message" />
      <SettingsResultBox v-if="radarTest" :ok="radarTest.ok" :message="radarTest.message" />
      <div class="settings-actions">
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="radarBusy || !controller.dirtyFlags.value.jobradar" data-testid="settings-jobradar-cancel" @click="controller.reset('jobradar')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!radarCanTest" data-testid="settings-jobradar-test" @click="radarConfirmOpen = true">
          <RefreshCw :size="13" /> 检测数据目录
        </Button>
        <Button size="sm" :disabled="!radarCanSave" data-testid="settings-jobradar-save" @click="void controller.save('jobradar')">
          {{ state.busy.jobradar === 'save' ? '保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div>
        <h3 class="settings-card-title">数据源检测的边界</h3>
      </div>
    </div>
    <ul class="settings-list">
      <li><ShieldCheck :size="14" /><span>连接检测使用现有数据源能力做最小必要验证，不执行大规模岗位搜索、不触发后台刷新。</span></li>
      <li><ShieldCheck :size="14" /><span>检测与查看不会修改收藏、投递记录、岗位登记或任何业务数据。</span></li>
      <li><Globe :size="14" /><span>OfferDao 是在线服务；Job Radar 是本地快照。两者状态分开显示，不合并成“全部正常”。</span></li>
    </ul>
  </section>

  <SettingsTestDialog
    :open="offerConfirmOpen"
    title="确认测试 OfferDao 连接"
    target-label="OfferDao 官方搜索接口"
    target="https://offerdao.ai"
    note="将使用候选 API Key 向官方搜索接口发送 1 次最小请求（limit=1）；不会登记岗位、修改收藏或投递、也不会触发后台刷新。"
    :busy="offerBusy"
    @update:open="offerConfirmOpen = $event"
    @confirm="runOfferTest"
  />
  <SettingsTestDialog
    :open="radarConfirmOpen"
    title="确认检测 Job Radar 数据目录"
    target-label="后端本机本地目录"
    :target="radarForm.home.trim() || '未填写'"
    note="仅在后端本机检查目录存在性、可读性与本地快照状态；不访问网络、不下载快照、不执行岗位搜索。"
    :busy="radarBusy"
    @update:open="radarConfirmOpen = $event"
    @confirm="runRadarTest"
  />
</template>
<script setup lang="ts">
import { computed, ref } from 'vue'
import { Database, HardDrive, KeyRound, Search, Server } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { formatDateTimeCn } from '@/lib/applications'
import SettingsResultBox from './SettingsResultBox.vue'
import SettingsSectionHead from './SettingsSectionHead.vue'
import SettingsTestDialog from './SettingsTestDialog.vue'
import type { SettingsController } from '@/composables/useSettingsWorkspace'

const props = defineProps<{ controller: SettingsController }>()
const controller = props.controller
const state = controller.state
const form = state.forms.database

const section = computed(() => state.overview?.database ?? null)
const overview = computed(() => state.overview)
const busy = computed(() => Boolean(state.busy.database))
const testResult = computed(() => state.testResults.database)
const saveResult = computed(() => state.saveResults.database)
const needsReuseConfirm = computed(() => controller.requiresSecretReuse('database'))
const keyBlocked = computed(() => needsReuseConfirm.value && !form.confirm_secret_reuse)
const canTest = computed(() => !busy.value && !keyBlocked.value && Boolean(form.host.trim() && form.database.trim() && form.user.trim()))
const canSave = computed(() => !busy.value && !keyBlocked.value && controller.dirtyFlags.value.database && form.acknowledge_no_migration)
const runtime = computed(() => section.value?.runtime ?? null)
const saved = computed(() => section.value?.saved ?? null)
const vector = computed(() => overview.value?.embedding.vector ?? null)
const backendLabel = computed(() => (controller.isMock ? '演示模式' : 'FastAPI 后端运行中'))
const storageLabel = computed(() => {
  const backend = overview.value?.runtime.storage.backend
  if (backend === 'mysql') {
    const mysql = overview.value?.runtime.storage.mysql
    return `MySQL · ${mysql?.host}:${mysql?.port}/${mysql?.database}`
  }
  return '内存'
})
const vectorLabel = computed(() => {
  switch (vector.value?.status) {
    case 'ready': return '可用'
    case 'not_indexed': return '尚未建库'
    case 'incompatible': return '需重建'
    case 'legacy_unverified': return '旧索引待确认'
    default: return '未配置'
  }
})

const dialogOpen = ref(false)
const dialogKind = ref<'test' | 'schema'>('test')
function openDialog(kind: 'test' | 'schema'): void {
  if (!canTest.value || busy.value) return
  dialogKind.value = kind
  dialogOpen.value = true
}
function confirmAction(): void {
  const kind = dialogKind.value
  dialogOpen.value = false
  void controller.test('database', kind)
}
const dialogTitle = computed(() => (dialogKind.value === 'schema' ? '检查表结构' : '测试数据库连接'))
const dialogTarget = computed(() => `${form.host.trim() || '未填写'}:${form.port.trim() || '—'}/${form.database.trim() || '未填写'} · 用户 ${form.user.trim() || '未填写'}`)
const dialogNote = computed(() =>
  dialogKind.value === 'schema'
    ? '只读检查数据库表、字段和索引。'
    : '通过只读查询验证连接。',
)

function formatBytes(value: number | null): string {
  if (value === null || value === undefined) return '—'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 / 1024).toFixed(1)} MB`
}
</script>

<template>
  <SettingsSectionHead
    category="数据与系统"
    title="管理存储与运行状态"
    description="选择求职数据的存储位置，查看系统服务和本地文件状态。"
    :configured="section?.configured ?? false"
    show-status
    :pending="section?.pending_restart ?? false"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Database :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">MySQL 与业务存储</h3>
        </div>
      </div>
    </div>

    <div class="settings-kv-grid" style="margin-top: 12px; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前存储</span>
        <span class="settings-kv-value">{{ overview?.runtime.storage.backend === 'mysql' ? 'MySQL' : '内存 memory' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">当前数据库</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.host }">{{ runtime?.host ? `${runtime.host}:${runtime.port}/${runtime.database}` : '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">当前密码</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.password_configured }">{{ runtime?.password_configured ? '已配置' : '未配置' }}</span>
      </div>
      <template v-if="section?.pending_restart">
        <div class="settings-kv">
          <span class="settings-kv-label">重启后使用</span>
          <span class="settings-kv-value">{{ saved?.storage_backend === 'mysql' ? 'MySQL' : '内存 memory' }} · {{ saved?.host }}:{{ saved?.port }}/{{ saved?.database }}</span>
        </div>
      </template>
    </div>

    <div class="settings-form">
      <div class="settings-form-grid">
        <label class="settings-field">
          <span class="settings-label">业务存储后端 <small>重启后生效</small></span>
          <select v-model="form.storage_backend" class="settings-input" :disabled="busy" data-testid="settings-database-backend">
            <option value="memory">memory · 内存（仅当前进程）</option>
            <option value="mysql">mysql · MySQL 业务主库</option>
          </select>
        </label>
        <label class="settings-field">
          <span class="settings-label">MySQL 主机地址</span>
          <input v-model="form.host" class="settings-input is-mono" type="text" autocomplete="off" spellcheck="false" placeholder="127.0.0.1" :disabled="busy" data-testid="settings-database-host" />
        </label>
        <label class="settings-field">
          <span class="settings-label">端口</span>
          <input v-model="form.port" class="settings-input" type="text" inputmode="numeric" placeholder="3306" :disabled="busy" data-testid="settings-database-port" />
        </label>
        <label class="settings-field">
          <span class="settings-label">数据库名称</span>
          <input v-model="form.database" class="settings-input is-mono" type="text" autocomplete="off" spellcheck="false" placeholder="careerflow" :disabled="busy" data-testid="settings-database-name" />
        </label>
        <label class="settings-field">
          <span class="settings-label">用户名</span>
          <input v-model="form.user" class="settings-input" type="text" autocomplete="off" spellcheck="false" placeholder="root" :disabled="busy" data-testid="settings-database-user" />
        </label>
        <label class="settings-field is-full">
          <span class="settings-label">
            <span>密码</span>
            <span class="settings-status" :class="section?.saved.password_configured ? 'is-ok' : 'is-off'">
              {{ section?.saved.password_configured ? '已配置' : '未配置' }}
            </span>
          </span>
          <input v-model="form.password" class="settings-input is-mono" type="password" autocomplete="new-password" spellcheck="false" :disabled="busy || form.clear_secret" :placeholder="section?.saved.password_configured ? '留空保留原值' : '请输入密码（可选）'" data-testid="settings-database-password" />
          <label v-if="section?.saved.password_configured" class="settings-check">
            <input v-model="form.clear_secret" type="checkbox" :disabled="busy" data-testid="settings-database-clear-secret" />
            <span>清除已保存的 MySQL 密码</span>
          </label>
        </label>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="form.confirm_secret_reuse" type="checkbox" :disabled="busy" data-testid="settings-database-confirm-reuse" />
            <span>我确认把已保存的 MySQL 密码发送到 {{ form.host.trim() || '新主机' }}:{{ form.port.trim() || '—' }}/{{ form.database.trim() || '新数据库' }}。</span>
          </label>
        </div>
      </div>

      <details class="settings-hint">
        <summary class="cursor-pointer">查看必需的 {{ section?.required_tables.length ?? 0 }} 张表</summary>
        <span class="settings-code">{{ (section?.required_tables ?? []).join(', ') }}</span>
      </details>
      <p v-if="section?.schema_contract_error" class="settings-result is-error" role="alert">
        {{ section.schema_contract_error }}
      </p>

      <label class="settings-check">
        <input v-model="form.acknowledge_no_migration" type="checkbox" :disabled="busy" data-testid="settings-database-ack" />
        <span>我已了解，配置在重启后生效，旧数据需手动迁移。</span>
      </label>

      <SettingsResultBox v-if="saveResult" :ok="saveResult.ok" :message="saveResult.message" @close="state.saveResults.database = null" />
      <SettingsResultBox v-if="testResult" :ok="testResult.ok" :message="testResult.message" @close="state.testResults.database = null" />

      <div class="settings-actions">
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="busy || !controller.dirtyFlags.value.database" data-testid="settings-database-cancel" @click="controller.reset('database')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!canTest" data-testid="settings-database-test" @click="openDialog('test')">
          <Search :size="13" /> 测试数据库连接
        </Button>
        <Button variant="outline" size="sm" :disabled="!canTest" data-testid="settings-database-schema" @click="openDialog('schema')">
          <Search :size="13" /> 检查表结构
        </Button>
        <Button size="sm" :disabled="!canSave" data-testid="settings-database-save" @click="void controller.save('database')">
          {{ state.busy.database === 'save' ? '检查并保存中…' : '保存配置' }}
        </Button>
      </div>
    </div>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Server :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">系统状态</h3>
        </div>
      </div>
    </div>
    <div class="settings-kv-grid" style="margin-top: 0">
      <div class="settings-kv">
        <span class="settings-kv-label">FastAPI 后端运行状态</span>
        <span class="settings-kv-value">{{ backendLabel }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">运行模式</span>
        <span class="settings-kv-value">
          <span class="settings-status" :class="controller.isMock ? 'is-mock' : 'is-ok'">{{ controller.isMock ? 'Mock 合成演示' : 'Real 真实业务' }}</span>
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">存储方式</span>
        <span class="settings-kv-value">{{ storageLabel }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">知识库状态</span>
        <span class="settings-kv-value">
          <span class="settings-status" :class="vector?.status === 'ready' ? 'is-ok' : 'is-off'">{{ vectorLabel }}</span>
        </span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">长期记忆</span>
        <span class="settings-kv-value">{{ overview?.runtime.long_term_memory_enabled ? '已启用' : '已停用' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">项目名称与版本</span>
        <span class="settings-kv-value">{{ overview?.runtime.project.name }} · {{ overview?.runtime.project.version }}</span>
      </div>
      <div class="settings-kv is-wide">
        <span class="settings-kv-label">后端启动时间</span>
        <span class="settings-kv-value is-muted">{{ overview?.runtime.started_at ? formatDateTimeCn(overview.runtime.started_at) : '未知' }}（{{ overview?.runtime.backend.status || 'unknown' }}）</span>
      </div>
    </div>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><HardDrive :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">SQLite 本地存储状态</h3>
        </div>
      </div>
    </div>
    <div class="settings-sqlite-list">
      <div v-for="item in overview?.runtime.storage.sqlite ?? []" :key="item.key" class="settings-sqlite-row">
        <div class="settings-sqlite-main">
          <span class="settings-status" :class="item.exists ? 'is-ok' : 'is-off'">{{ item.exists ? '存在' : '未创建' }}</span>
          <span class="text-[11.5px] font-semibold text-[#363a55]">{{ item.label }}</span>
          <span class="settings-sqlite-path">{{ item.path }}</span>
          <span class="settings-sqlite-state">{{ item.exists ? formatBytes(item.size_bytes) : '—' }}</span>
        </div>
      </div>
    </div>
  </section>

  <SettingsTestDialog
    :open="dialogOpen"
    :title="dialogTitle"
    target-label="MySQL 目标"
    :target="dialogTarget"
    :note="dialogNote"
    :busy="busy"
    :confirm-label="dialogKind === 'schema' ? '确认检查' : '测试'"
    @update:open="dialogOpen = $event"
    @confirm="confirmAction"
  />
</template>

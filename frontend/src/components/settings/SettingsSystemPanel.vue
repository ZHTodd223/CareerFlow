<script setup lang="ts">
import { computed, ref } from 'vue'
import { CircleAlert, Database, HardDrive, KeyRound, Search, Server, ShieldCheck } from 'lucide-vue-next'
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
const backendLabel = computed(() => (controller.isMock ? '合成演示（不请求真实后端）' : 'FastAPI 后端运行中'))
const storageLabel = computed(() => {
  const backend = overview.value?.runtime.storage.backend
  if (backend === 'mysql') {
    const mysql = overview.value?.runtime.storage.mysql
    return `MySQL · ${mysql?.host}:${mysql?.port}/${mysql?.database}`
  }
  return '内存（memory，仅当前进程）'
})
const vectorLabel = computed(() => {
  switch (vector.value?.status) {
    case 'ready': return '可用'
    case 'not_indexed': return '尚未建库'
    case 'incompatible': return '需重建 / 独立索引'
    case 'legacy_unverified': return '旧索引身份未验证'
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
const dialogTitle = computed(() => (dialogKind.value === 'schema' ? '确认检查数据库必要表结构' : '确认测试数据库连接'))
const dialogTarget = computed(() => `${form.host.trim() || '未填写'}:${form.port.trim() || '—'}/${form.database.trim() || '未填写'} · 用户 ${form.user.trim() || '未填写'}`)
const dialogNote = computed(() =>
  dialogKind.value === 'schema'
    ? '只读连接后执行 SHOW TABLES，检查项目必需的业务表是否齐全；不会创建表、修改表结构或迁移数据。'
    : '仅建立只读连接并执行 SELECT 1；不会写入数据或执行任何 DDL，也不会改变当前生效数据库。',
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
    eyebrow="数据与系统"
    title="管理存储与运行状态"
    description="MySQL 配置属于高影响操作：保存前由后端验证连接与必要表结构，保存后需重启后端才生效，不自动迁移旧数据。"
    :configured="section?.configured ?? false"
    show-status
    :pending="section?.pending_restart ?? false"
    :applied="Boolean(section?.configured) && !section?.pending_restart"
  />

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><Database :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">MySQL 与业务存储</h3>
          <p class="settings-card-desc">当前运行存储类型：{{ storageLabel }}。配置修改不会自动切换正在运行的仓储、工作流或审批存储。</p>
        </div>
      </div>
    </div>

    <div class="settings-callout is-danger">
      <CircleAlert :size="14" />
      <div>
        <p><strong>高影响操作：</strong>切换到或修改数据库不会自动迁移旧数据库中的业务记录。保存前必须通过连接与必要表结构检查；不会删除、覆盖、迁移原数据库，也不会自动执行破坏性 DDL。</p>
        <p style="margin-top: 4px"><strong>生效方式：</strong>数据库与业务存储后端配置保存后只进入“待重启”状态，当前运行连接保持不变，重启 FastAPI 后端后生效。</p>
      </div>
    </div>

    <div class="settings-kv-grid" style="margin-top: 12px; margin-bottom: 14px">
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行存储后端</span>
        <span class="settings-kv-value">{{ overview?.runtime.storage.backend === 'mysql' ? 'MySQL' : '内存 memory' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行 MySQL 目标</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.host }">{{ runtime?.host ? `${runtime.host}:${runtime.port}/${runtime.database}` : '未配置' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">当前运行 MySQL 密码</span>
        <span class="settings-kv-value" :class="{ 'is-muted': !runtime?.password_configured }">{{ runtime?.password_configured ? '已配置（不回显）' : '未配置' }}</span>
      </div>
      <template v-if="section?.pending_restart">
        <div class="settings-kv">
          <span class="settings-kv-label">已保存待重启后端</span>
          <span class="settings-kv-value">{{ saved?.storage_backend === 'mysql' ? 'MySQL' : '内存 memory' }} · {{ saved?.host }}:{{ saved?.port }}/{{ saved?.database }}</span>
        </div>
        <div class="settings-kv is-wide">
          <span class="settings-kv-label">生效提示</span>
          <span class="settings-kv-value is-muted">新配置尚未生效；请重启 FastAPI 后端后以“当前运行”状态为准。</span>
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
          <input v-model="form.password" class="settings-input is-mono" type="password" autocomplete="new-password" spellcheck="false" :disabled="busy || form.clear_secret" :placeholder="section?.saved.password_configured ? '已配置，留空保持不变；输入新值表示替换' : '请输入 MySQL 密码（如为空可直接保存）'" data-testid="settings-database-password" />
          <label v-if="section?.saved.password_configured" class="settings-check">
            <input v-model="form.clear_secret" type="checkbox" :disabled="busy" data-testid="settings-database-clear-secret" />
            <span>清除已保存的 MySQL 密码</span>
          </label>
        </label>
      </div>

      <div v-if="needsReuseConfirm" class="settings-callout is-warn">
        <KeyRound :size="14" />
        <div>
          <p>MySQL 主机、端口、数据库或用户已变更，但密码仍留空。继续使用已保存的密码会把它发送到新的数据库目标：</p>
          <label class="settings-check" style="margin-top: 6px">
            <input v-model="form.confirm_secret_reuse" type="checkbox" :disabled="busy" data-testid="settings-database-confirm-reuse" />
            <span>我确认把已保存的 MySQL 密码发送到 {{ form.host.trim() || '新主机' }}:{{ form.port.trim() || '—' }}/{{ form.database.trim() || '新数据库' }}。</span>
          </label>
        </div>
      </div>

      <div class="settings-callout">
        <ShieldCheck :size="14" />
        <div>
          <p>
            必要表结构共 <strong>{{ section?.required_tables.length ?? 0 }}</strong> 张（按 DDL 校验字段、主键/索引与外键）；
            <details style="display: inline">
              <summary style="display: inline; cursor: pointer">查看清单</summary>
              <span class="settings-code" style="margin-top: 6px">{{ (section?.required_tables ?? []).join(', ') }}</span>
            </details>
            。只读检查，不创建或修改表；业务写入权限未验证。
          </p>
          <p v-if="section?.schema_contract_error" class="settings-result is-error" role="alert" style="margin-top: 6px">
            {{ section.schema_contract_error }}
          </p>
        </div>
      </div>

      <label class="settings-check">
        <input v-model="form.acknowledge_no_migration" type="checkbox" :disabled="busy" data-testid="settings-database-ack" />
        <span>我已知晓：切换或修改数据库不会自动迁移旧数据库中的业务记录；保存为待生效配置后需要重启后端，重启前当前运行连接保持不变。</span>
      </label>

      <SettingsResultBox v-if="saveResult" :ok="saveResult.ok" :message="saveResult.message" />
      <SettingsResultBox v-if="testResult" :ok="testResult.ok" :message="testResult.message" />

      <div class="settings-actions">
        <span v-if="keyBlocked" class="settings-hint">请先确认密码复用，才能测试或保存。</span>
        <span class="settings-actions-spacer" />
        <Button variant="outline" size="sm" :disabled="busy || !controller.dirtyFlags.value.database" data-testid="settings-database-cancel" @click="controller.reset('database')">
          取消修改
        </Button>
        <Button variant="outline" size="sm" :disabled="!canTest" data-testid="settings-database-test" @click="openDialog('test')">
          <Search :size="13" /> 测试数据库连接
        </Button>
        <Button variant="outline" size="sm" :disabled="!canTest" data-testid="settings-database-schema" @click="openDialog('schema')">
          <Search :size="13" /> 检查必要表结构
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
          <h3 class="settings-card-title">系统运行状态（只读）</h3>
          <p class="settings-card-desc">打开页面只读取配置与已有状态，不会自动调用模型、IMAP、Embedding 或招聘数据源。</p>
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
        <span class="settings-kv-label">当前真实业务存储类型</span>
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
        <span class="settings-kv-value">{{ overview?.runtime.long_term_memory_enabled ? '运行中已启用' : '运行中已停用' }}</span>
      </div>
      <div class="settings-kv">
        <span class="settings-kv-label">项目名称与版本</span>
        <span class="settings-kv-value">{{ overview?.runtime.project.name }} · {{ overview?.runtime.project.version }}</span>
        <span class="settings-hint">版本来源：{{ overview?.runtime.project.source }}</span>
      </div>
      <div class="settings-kv is-wide">
        <span class="settings-kv-label">后端启动时间</span>
        <span class="settings-kv-value is-muted">{{ overview?.runtime.started_at ? formatDateTimeCn(overview.runtime.started_at) : '未知' }}（{{ overview?.runtime.backend.status || 'unknown' }}）</span>
      </div>
    </div>
    <p class="settings-hint" style="margin-top: 10px">{{ vector?.message || '' }}</p>
  </section>

  <section class="settings-card">
    <div class="settings-card-head">
      <div class="flex min-w-0 items-start gap-3">
        <span class="settings-card-icon"><HardDrive :size="16" /></span>
        <div class="min-w-0">
          <h3 class="settings-card-title">SQLite 本地存储状态</h3>
          <p class="settings-card-desc">只读展示文件是否存在与大小，不提供清空数据库、删除用户数据或恢复出厂设置等危险操作。</p>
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
    :confirm-label="dialogKind === 'schema' ? '确认检查' : '确认测试'"
    @update:open="dialogOpen = $event"
    @confirm="confirmAction"
  />
</template>
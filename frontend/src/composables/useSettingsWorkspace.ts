/** P6-C9 系统设置工作区：加载、表单脏检查、候选检测、保存与陈旧响应保护。 */
import { computed, reactive, watch } from 'vue'
import { IS_MOCK_SETTINGS } from '@/config/settingsMode'
import { createMockSettingsTransport } from '@/mocks/settings'
import { settingsApi, settingsErrorMessage } from '@/services/settingsApi'
import {
  emptySettingsForms,
  type SettingsBusyKind,
  type SettingsGroup,
  type SettingsModelsResult,
  type SettingsOverview,
  type SettingsSectionKey,
  type SettingsTestGroup,
  type SettingsTestResult,
  type SettingsTransport,
} from '@/types/settings'

const GROUPS: SettingsGroup[] = ['ai', 'mail', 'offerdao', 'jobradar', 'embedding', 'memory', 'database']
const transport: SettingsTransport = IS_MOCK_SETTINGS ? createMockSettingsTransport() : settingsApi

function newGroupRecord<T>(factory: () => T): Record<SettingsGroup, T> {
  return { ai: factory(), mail: factory(), offerdao: factory(), jobradar: factory(), embedding: factory(), memory: factory(), database: factory() }
}

function normUrl(value: string): string {
  return value.trim().replace(/\/+$/, '')
}

function parseIntPort(value: string): number | null {
  const trimmed = value.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const port = Number(trimmed)
  return Number.isInteger(port) && port >= 1 && port <= 65535 ? port : null
}

export interface GroupResult { ok: boolean; message: string; target?: string }

export function useSettingsWorkspace() {
  const state = reactive({
    overview: null as SettingsOverview | null,
    loading: true,
    loadError: '',
    forms: emptySettingsForms(),
    busy: newGroupRecord<SettingsBusyKind>(() => null),
    testResults: newGroupRecord<SettingsTestResult | null>(() => null),
    saveResults: newGroupRecord<GroupResult | null>(() => null),
    versions: newGroupRecord<number>(() => 0),
    modelList: {
      loading: false,
      models: [] as string[],
      message: '',
      error: '',
      target: '',
    },
  })

  let hydrating = false

  const dirtyFlags = computed<Record<SettingsGroup, boolean>>(() => {
    const overview = state.overview
    const forms = state.forms
    if (!overview) return newGroupRecord<boolean>(() => false)
    return {
      ai: Boolean(
        normUrl(forms.ai.base_url) !== normUrl(overview.ai.saved.base_url) ||
        forms.ai.model_name.trim() !== overview.ai.saved.model_name ||
        forms.ai.api_key.trim() ||
        forms.ai.clear_secret,
      ),
      mail: Boolean(
        forms.mail.username.trim() !== overview.mail.saved.username ||
        forms.mail.host.trim() !== overview.mail.saved.host ||
        forms.mail.port.trim() !== String(overview.mail.saved.port) ||
        forms.mail.mailbox.trim() !== overview.mail.saved.mailbox ||
        forms.mail.password.trim() ||
        forms.mail.clear_secret,
      ),
      offerdao: Boolean(forms.offerdao.api_key.trim() || forms.offerdao.clear_secret),
      jobradar: forms.jobradar.home.trim() !== overview.jobradar.saved.home
        || forms.jobradar.auto_update !== overview.jobradar.saved.auto_update
        || forms.jobradar.hour !== overview.jobradar.saved.hour
        || forms.jobradar.minute !== overview.jobradar.saved.minute,
      embedding: Boolean(
        normUrl(forms.embedding.base_url) !== normUrl(overview.embedding.saved.base_url) ||
        forms.embedding.model_name.trim() !== overview.embedding.saved.model_name ||
        forms.embedding.api_key.trim() ||
        forms.embedding.clear_secret,
      ),
      memory: forms.memory.long_term_memory_enabled !== overview.memory.saved.long_term_memory_enabled,
      database: Boolean(
        forms.database.storage_backend !== overview.database.saved.storage_backend ||
        forms.database.host.trim() !== overview.database.saved.host ||
        forms.database.port.trim() !== String(overview.database.saved.port) ||
        forms.database.database.trim() !== overview.database.saved.database ||
        forms.database.user.trim() !== overview.database.saved.user ||
        forms.database.password.trim() ||
        forms.database.clear_secret,
      ),
    }
  })

  const anyDirty = computed(() => GROUPS.some((group) => dirtyFlags.value[group]))

  function sectionDirty(section: SettingsSectionKey): boolean {
    if (section === 'ai') return dirtyFlags.value.ai
    if (section === 'mail') return dirtyFlags.value.mail
    if (section === 'sources') return dirtyFlags.value.offerdao || dirtyFlags.value.jobradar
    if (section === 'knowledge') return dirtyFlags.value.embedding || dirtyFlags.value.memory
    return dirtyFlags.value.database
  }

  function hydrateGroup(group: SettingsGroup): void {
    const overview = state.overview
    if (!overview) return
    hydrating = true
    try {
      const forms = state.forms
      if (group === 'ai') {
        forms.ai.base_url = overview.ai.saved.base_url
        forms.ai.model_name = overview.ai.saved.model_name
        forms.ai.api_key = ''
        forms.ai.clear_secret = false
        forms.ai.confirm_secret_reuse = false
      } else if (group === 'mail') {
        forms.mail.username = overview.mail.saved.username
        forms.mail.host = overview.mail.saved.host
        forms.mail.port = String(overview.mail.saved.port)
        forms.mail.mailbox = overview.mail.saved.mailbox
        forms.mail.password = ''
        forms.mail.clear_secret = false
        forms.mail.confirm_secret_reuse = false
      } else if (group === 'offerdao') {
        forms.offerdao.api_key = ''
        forms.offerdao.clear_secret = false
      } else if (group === 'jobradar') {
        const { home, auto_update, hour, minute } = overview.jobradar.saved
        Object.assign(forms.jobradar, { home, auto_update, hour, minute })
      } else if (group === 'embedding') {
        forms.embedding.base_url = overview.embedding.saved.base_url
        forms.embedding.model_name = overview.embedding.saved.model_name
        forms.embedding.api_key = ''
        forms.embedding.clear_secret = false
        forms.embedding.confirm_secret_reuse = false
      } else if (group === 'memory') {
        forms.memory.long_term_memory_enabled = overview.memory.saved.long_term_memory_enabled
      } else if (group === 'database') {
        forms.database.storage_backend = overview.database.saved.storage_backend
        forms.database.host = overview.database.saved.host
        forms.database.port = String(overview.database.saved.port)
        forms.database.database = overview.database.saved.database
        forms.database.user = overview.database.saved.user
        forms.database.password = ''
        forms.database.clear_secret = false
        forms.database.confirm_secret_reuse = false
        forms.database.acknowledge_no_migration = false
      }
    } finally {
      hydrating = false
    }
  }

  for (const group of GROUPS) {
    watch(
      () => state.forms[group],
      () => {
        if (hydrating) return
        state.versions[group] += 1
        state.testResults[group] = null
        state.saveResults[group] = null
        if (group === 'ai') {
          state.modelList.models = []
          state.modelList.message = ''
          state.modelList.error = ''
        }
      },
      { deep: true, flush: 'sync' },
    )
  }

  // 目标字段变化后，旧的「允许复用密钥到新目标」确认自动失效。
  watch(
    () => [state.forms.ai.base_url, state.forms.ai.api_key, state.forms.ai.clear_secret],
    () => { if (!hydrating) state.forms.ai.confirm_secret_reuse = false },
    { flush: 'sync' },
  )
  watch(
    () => [state.forms.embedding.base_url, state.forms.embedding.api_key, state.forms.embedding.clear_secret],
    () => { if (!hydrating) state.forms.embedding.confirm_secret_reuse = false },
    { flush: 'sync' },
  )
  watch(
    () => [state.forms.mail.host, state.forms.mail.port, state.forms.mail.username, state.forms.mail.password, state.forms.mail.clear_secret],
    () => { if (!hydrating) state.forms.mail.confirm_secret_reuse = false },
    { flush: 'sync' },
  )
  watch(
    () => [state.forms.database.host, state.forms.database.port, state.forms.database.database, state.forms.database.user, state.forms.database.password, state.forms.database.clear_secret],
    () => {
      if (hydrating) return
      state.forms.database.confirm_secret_reuse = false
      state.forms.database.acknowledge_no_migration = false
    },
    { flush: 'sync' },
  )

  function requiresSecretReuse(group: SettingsGroup): boolean {
    const overview = state.overview
    if (!overview) return false
    const forms = state.forms
    if (group === 'ai') {
      return Boolean(
        normUrl(forms.ai.base_url) !== normUrl(overview.ai.saved.base_url) &&
        !forms.ai.api_key.trim() && !forms.ai.clear_secret && overview.ai.saved.api_key_configured,
      )
    }
    if (group === 'embedding') {
      return Boolean(
        normUrl(forms.embedding.base_url) !== normUrl(overview.embedding.saved.base_url) &&
        !forms.embedding.api_key.trim() && !forms.embedding.clear_secret && overview.embedding.saved.api_key_configured,
      )
    }
    if (group === 'mail') {
      const port = parseIntPort(forms.mail.port)
      const changed =
        forms.mail.host.trim().toLowerCase() !== overview.mail.saved.host.toLowerCase() ||
        port !== overview.mail.saved.port ||
        forms.mail.username.trim() !== overview.mail.saved.username
      return Boolean(changed && !forms.mail.password.trim() && !forms.mail.clear_secret && overview.mail.saved.password_configured)
    }
    if (group === 'database') {
      const port = parseIntPort(forms.database.port)
      const changed =
        forms.database.host.trim().toLowerCase() !== overview.database.saved.host.toLowerCase() ||
        port !== overview.database.saved.port ||
        forms.database.database.trim() !== overview.database.saved.database ||
        forms.database.user.trim() !== overview.database.saved.user
      return Boolean(changed && !forms.database.password.trim() && !forms.database.clear_secret && overview.database.saved.password_configured)
    }
    return false
  }

  function candidatePayload(group: SettingsGroup): Record<string, unknown> {
    const forms = state.forms
    if (group === 'ai') {
      return {
        base_url: forms.ai.base_url.trim(), model_name: forms.ai.model_name.trim(), api_key: forms.ai.api_key.trim(),
        clear_secret: forms.ai.clear_secret, confirm_secret_reuse: forms.ai.confirm_secret_reuse,
      }
    }
    if (group === 'mail') {
      return {
        username: forms.mail.username.trim(), host: forms.mail.host.trim(), port: parseIntPort(forms.mail.port) ?? 0,
        mailbox: forms.mail.mailbox.trim() || 'INBOX', password: forms.mail.password.trim(),
        clear_secret: forms.mail.clear_secret, confirm_secret_reuse: forms.mail.confirm_secret_reuse,
      }
    }
    if (group === 'offerdao') {
      return { api_key: forms.offerdao.api_key.trim(), clear_secret: forms.offerdao.clear_secret }
    }
    if (group === 'jobradar') return { home: forms.jobradar.home.trim() }
    if (group === 'embedding') {
      return {
        base_url: forms.embedding.base_url.trim(), model_name: forms.embedding.model_name.trim(), api_key: forms.embedding.api_key.trim(),
        clear_secret: forms.embedding.clear_secret, confirm_secret_reuse: forms.embedding.confirm_secret_reuse,
      }
    }
    if (group === 'database') {
      return {
        storage_backend: forms.database.storage_backend,
        host: forms.database.host.trim(), port: parseIntPort(forms.database.port) ?? 0,
        database: forms.database.database.trim(), user: forms.database.user.trim(), password: forms.database.password.trim(),
        clear_secret: forms.database.clear_secret, confirm_secret_reuse: forms.database.confirm_secret_reuse,
      }
    }
    return { long_term_memory_enabled: forms.memory.long_term_memory_enabled }
  }

  function portValidation(group: SettingsGroup): string {
    if (group === 'mail' && parseIntPort(state.forms.mail.port) === null) return 'IMAP 端口必须是 1–65535 的整数。'
    if (group === 'database' && parseIntPort(state.forms.database.port) === null) return 'MySQL 端口必须是 1–65535 的整数。'
    return ''
  }

  async function load(): Promise<void> {
    state.loading = true
    state.loadError = ''
    try {
      const overview = await transport.getOverview()
      state.overview = overview
      for (const group of GROUPS) hydrateGroup(group)
      for (const group of GROUPS) state.testResults[group] = null
      for (const group of GROUPS) state.saveResults[group] = null
    } catch (error) {
      state.loadError = settingsErrorMessage(error)
      state.overview = null
    } finally {
      state.loading = false
    }
  }

  function reset(group: SettingsGroup): void {
    if (state.busy[group]) return
    hydrateGroup(group)
    state.versions[group] += 1
    state.testResults[group] = null
    state.saveResults[group] = null
    if (group === 'ai') {
      state.modelList.models = []
      state.modelList.message = ''
      state.modelList.error = ''
    }
  }

  async function test(group: SettingsTestGroup, kind: 'test' | 'schema' = 'test'): Promise<void> {
    if (state.busy[group]) return
    const validation = portValidation(group)
    if (validation) {
      state.testResults[group] = { ok: false, message: validation, target: '', details: {} }
      return
    }
    const version = state.versions[group]
    state.testResults[group] = null
    state.busy[group] = kind
    const payload = candidatePayload(group)
    try {
      const result = kind === 'schema'
        ? await transport.checkDatabaseSchema(payload)
        : await transport.test(group, payload)
      if (state.versions[group] !== version) return
      if (result.ok) {
        let message = kind === 'schema' ? '表结构检查通过。' : '连接成功。'
        if (group === 'jobradar') {
          const snapshot = result.details.snapshot as { available?: boolean } | undefined
          message = snapshot?.available ? '目录和快照可用。' : '目录可用，暂无可读快照。'
        }
        state.testResults[group] = { ...result, message }
      } else {
        state.testResults[group] = result
      }
    } catch (error) {
      if (state.versions[group] !== version) return
      state.testResults[group] = { ok: false, message: settingsErrorMessage(error), target: '', details: {} }
    } finally {
      if (state.busy[group] === kind) state.busy[group] = null
    }
  }

  async function fetchModels(): Promise<void> {
    if (state.busy.ai) return
    const version = state.versions.ai
    state.busy.ai = 'models'
    state.modelList.loading = true
    state.modelList.error = ''
    state.modelList.message = ''
    try {
      const result: SettingsModelsResult = await transport.listModels(candidatePayload('ai'))
      if (state.versions.ai !== version) return
      state.modelList.models = result.models
      state.modelList.message = result.message
      state.modelList.error = result.ok ? '' : result.message
      state.modelList.target = result.target
    } catch (error) {
      if (state.versions.ai !== version) return
      state.modelList.error = settingsErrorMessage(error)
      state.modelList.models = []
    } finally {
      state.modelList.loading = false
      if (state.busy.ai === 'models') state.busy.ai = null
    }
  }

  async function save(group: SettingsGroup): Promise<void> {
    if (state.busy[group] || !state.overview) return
    const validation = portValidation(group)
    if (validation) {
      state.saveResults[group] = { ok: false, message: validation }
      return
    }
    const version = state.versions[group]
    state.busy[group] = 'save'
    state.saveResults[group] = null
    const payload = candidatePayload(group)
    if (group === 'jobradar') Object.assign(payload, state.forms.jobradar)
    payload.expected_revision = state.overview.revision
    if (group === 'database') payload.acknowledge_no_migration = state.forms.database.acknowledge_no_migration
    try {
      const response = await transport.save(group, payload)
      if (state.versions[group] !== version) return
      state.overview = response.overview
      hydrateGroup(group)
      state.versions[group] += 1
      state.testResults[group] = null
      state.saveResults[group] = {
        ok: true,
        message: response.result.restart_required ? '已保存，重启后生效。' : '已保存。',
      }
      if (group === 'ai') state.modelList.models = []
    } catch (error) {
      state.saveResults[group] = { ok: false, message: settingsErrorMessage(error) }
    } finally {
      if (state.busy[group] === 'save') state.busy[group] = null
    }
  }

  async function indexKnowledge(): Promise<void> {
    if (!state.overview || state.busy.embedding || dirtyFlags.value.embedding) return
    state.busy.embedding = 'index'
    state.saveResults.embedding = null
    state.testResults.embedding = null
    try {
      const { count, vector } = await transport.indexKnowledge(state.overview.revision)
      state.overview.embedding.vector = vector
      state.saveResults.embedding = { ok: true, message: `已同步 ${count} 个知识片段。` }
    } catch (error) {
      state.saveResults.embedding = { ok: false, message: settingsErrorMessage(error) }
    } finally {
      state.busy.embedding = null
    }
  }

  async function updateRadar(): Promise<void> {
    if (!state.overview || state.busy.jobradar || dirtyFlags.value.jobradar) return
    state.busy.jobradar = 'update'
    state.saveResults.jobradar = null
    state.testResults.jobradar = null
    try {
      const { outcome, directory } = await transport.updateRadar(state.overview.revision)
      state.overview.jobradar.directory = directory
      const labels = { success: '更新完成。', no_update: '已是最新版本。', failed: '更新失败，请稍后重试。' }
      state.saveResults.jobradar = { ok: outcome !== 'failed', message: labels[outcome] }
    } catch (error) {
      state.saveResults.jobradar = { ok: false, message: settingsErrorMessage(error) }
    } finally {
      state.busy.jobradar = null
    }
  }

  function applySelectedModel(model: string): void {
    if (!model) return
    state.forms.ai.model_name = model
  }

  const controller = {
    state,
    dirtyFlags,
    anyDirty,
    isMock: IS_MOCK_SETTINGS,
    sectionDirty,
    requiresSecretReuse,
    load,
    reset,
    test,
    save,
    fetchModels,
    indexKnowledge,
    updateRadar,
    applySelectedModel,
  }
  return controller
}

export type SettingsController = ReturnType<typeof useSettingsWorkspace>
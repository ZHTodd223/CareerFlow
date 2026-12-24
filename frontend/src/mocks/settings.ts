/** P6-C9 合成演示设置：内存模拟完整表单/检测/保存，不请求真实 API，不写浏览器存储。 */
import { SettingsApiError } from '@/services/settingsApi'
import type {
  CapabilityKey,
  SettingsGroup,
  SettingsModelsResult,
  SettingsOverview,
  SettingsSaveResponse,
  SettingsTestGroup,
  SettingsTestResult,
  SettingsTransport,
} from '@/types/settings'

interface MockSaved {
  ai: { base_url: string; model_name: string; api_key: string }
  mail: { username: string; host: string; port: number; mailbox: string; password: string; account_id: string }
  offerdao: { api_key: string }
  jobradar: { home: string; auto_update: boolean; hour: number; minute: number }
  embedding: { base_url: string; model_name: string; api_key: string }
  memory: { long_term_memory_enabled: boolean }
  database: { storage_backend: 'memory' | 'mysql'; host: string; port: number; database: string; user: string; password: string }
}

const INITIAL_SAVED: MockSaved = {
  ai: { base_url: 'https://api.demo.invalid/v1', model_name: 'offerpilot-demo-chat', api_key: 'mock-chat-key' },
  mail: { username: 'demo@example.invalid', host: 'imap.example.invalid', port: 993, mailbox: 'INBOX', password: 'mock-mail-password', account_id: 'mail-demo' },
  offerdao: { api_key: 'mock-offerdao-key' },
  jobradar: { home: '.runtime/jobradar-demo', auto_update: false, hour: 6, minute: 0 },
  embedding: { base_url: 'https://embed.demo.invalid/v1', model_name: 'offerpilot-demo-embed', api_key: 'mock-embed-key' },
  memory: { long_term_memory_enabled: true },
  database: { storage_backend: 'memory', host: '127.0.0.1', port: 3306, database: 'careerflow_demo', user: 'root', password: 'mock-db-password' },
}

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T
const normUrl = (value: string): string => value.trim().replace(/\/+$/, '')
const identityOf = (embedding: MockSaved['embedding']): string => `${normUrl(embedding.base_url)}|${embedding.model_name.trim()}`
const textPresent = (value: unknown): boolean => typeof value === 'string' && value.trim().length > 0
const fakeHash = (value: string): string => {
  let hash = 0
  for (let index = 0; index < value.length; index += 1) hash = (hash * 31 + value.charCodeAt(index)) >>> 0
  return hash.toString(16).padStart(8, '0')
}

function failed(status: number, code: string, message: string): never {
  throw new SettingsApiError(status, code, message)
}

export function createMockSettingsTransport(): SettingsTransport {
  let saved: MockSaved = clone(INITIAL_SAVED)
  let runtime: MockSaved = clone(INITIAL_SAVED)
  let revision = 0
  let updatedAt: string | null = null
  const verifications = new Set<string>()
  const indexed = new Set([identityOf(INITIAL_SAVED.embedding)])
  const vectorCounts = { knowledge: 6, preferences: 2 }
  const startedAt = new Date().toISOString()

  function vectorStatus() {
    const current = saved.embedding
    const configured = Boolean(current.base_url && current.model_name && current.api_key)
    if (!configured) {
      return {
        status: 'unconfigured' as const,
        message: '合成演示：尚未完整配置 Embedding；知识库与长期记忆不可用。',
        identity: null, model: '', target: '',
        collections: {
          knowledge: { collection: null, vector_count: 0, state: 'missing' as const },
          preferences: { collection: null, vector_count: 0, state: 'missing' as const },
        },
        legacy_unverified: false,
        incompatible_vectors_exist: false,
      }
    }
    const identity = identityOf(current)
    const incompatible = !indexed.has(identity) && vectorCounts.knowledge > 0
    if (incompatible) {
      return {
        status: 'incompatible' as const,
        message: '合成演示：当前 Embedding 身份与旧向量索引不一致，将使用独立索引，旧索引保留。请重新构建知识库。',
        identity, model: current.model_name, target: normUrl(current.base_url),
        collections: {
          knowledge: { collection: null, vector_count: 0, state: 'incompatible' as const },
          preferences: { collection: null, vector_count: 0, state: 'incompatible' as const },
        },
        legacy_unverified: false,
        incompatible_vectors_exist: true,
      }
    }
    return {
      status: 'ready' as const,
      message: '合成演示：向量知识库可用于当前 Embedding 身份。',
      identity, model: current.model_name, target: normUrl(current.base_url),
      collections: {
        knowledge: { collection: `knowledge__${fakeHash(identity)}`, vector_count: vectorCounts.knowledge, state: 'ready' as const },
        preferences: { collection: `preferences__${fakeHash(identity)}`, vector_count: vectorCounts.preferences, state: 'ready' as const },
      },
      legacy_unverified: false,
      incompatible_vectors_exist: false,
    }
  }

  function jobradarDirectory(home: string) {
    const trimmed = home.trim()
    if (!trimmed) {
      return {
        home: '', resolved_path: null, exists: false, is_dir: false, readable: false,
        snapshot: {
          available: false, active_version: null, data_as_of: null,
          message: '合成演示：Job Radar 尚未配置数据目录。', last_run_finished_at: null, last_run_outcome: null,
        },
      }
    }
    const missing = trimmed.toLowerCase().includes('missing')
    return {
      home: trimmed,
      resolved_path: `/synthetic/server/${trimmed.replace(/^\.\//, '')}`,
      exists: !missing, is_dir: !missing, readable: !missing,
      snapshot: missing
        ? {
            available: false, active_version: null, data_as_of: null,
            message: '合成演示：目录不存在或不可读。', last_run_finished_at: null, last_run_outcome: null,
          }
        : {
            available: true, active_version: 'demo-20261220', data_as_of: '2026-12-20T06:00:00Z',
            message: '合成演示：活动快照可读。', last_run_finished_at: '2026-12-20T06:02:00Z', last_run_outcome: 'success',
          },
    }
  }

  function capabilities() {
    const fingerprint = `${normUrl(saved.ai.base_url)}|${saved.ai.model_name.trim()}`
    const verified = verifications.has(fingerprint)
    const unverified = (detail: string) => ({ status: 'unverified' as const, detail, verified_at: null })
    const result: Record<CapabilityKey, { status: 'verified' | 'unverified'; detail: string; verified_at: string | null }> = {
      text_generation: verified
        ? { status: 'verified', detail: '已通过一次真实文本补全连接测试（合成演示）。', verified_at: new Date().toISOString() }
        : unverified('尚未通过真实文本补全检测。'),
      tool_calling: unverified('需要实际工具调用检测；普通连接测试不代表工具调用已验证。'),
      structured_output: unverified('尚未进行结构化输出检测。'),
      vision: unverified('尚未进行视觉输入检测。'),
    }
    return result
  }

  function pendingGroups(): SettingsGroup[] {
    return (['ai', 'mail', 'offerdao', 'jobradar', 'embedding', 'memory', 'database'] as SettingsGroup[]).filter(
      (group) => JSON.stringify(saved[group]) !== JSON.stringify(runtime[group]),
    )
  }

  function sqliteStatus() {
    return [
      { key: 'assistant', label: '助手会话与授权', path: '.runtime/assistant.db', exists: true, size_bytes: 24576 },
      { key: 'resume', label: '简历草稿与确认快照', path: '.runtime/resume.db', exists: true, size_bytes: 32768 },
      { key: 'mail', label: '邮件与招聘事件', path: '.runtime/mail.db', exists: true, size_bytes: 40960 },
      { key: 'workflow', label: '工作流检查点', path: '.runtime/workflows/checkpoint.db', exists: false, size_bytes: null },
    ]
  }

  function buildOverview(): SettingsOverview {
    const pending = pendingGroups()
    const publicAi = (value: MockSaved['ai']) => ({
      configured: Boolean(value.base_url && value.model_name && value.api_key),
      base_url: value.base_url, model_name: value.model_name, api_key_configured: Boolean(value.api_key),
    })
    const publicMail = (value: MockSaved['mail']) => ({
      configured: Boolean(value.host && value.username && value.password && value.mailbox),
      username: value.username, host: value.host, port: value.port, mailbox: value.mailbox,
      account_id: value.account_id, password_configured: Boolean(value.password),
    })
    const publicOfferdao = (value: MockSaved['offerdao']) => ({
      configured: Boolean(value.api_key), api_key_configured: Boolean(value.api_key),
    })
    const publicJobradar = (value: MockSaved['jobradar']) => ({ configured: Boolean(value.home), ...value })
    const publicDatabase = (value: MockSaved['database']) => ({
      configured: Boolean(value.host && value.database && value.user),
      storage_backend: value.storage_backend, host: value.host, port: value.port,
      database: value.database, user: value.user, password_configured: Boolean(value.password),
    })
    const requiredTables = [
      'applications', 'application_status_events', 'materials', 'job_favorites',
      'application_approval_tasks', 'application_approval_receipts', 'application_feedback',
      'schedules', 'schedule_write_locks', 'schedule_mail_sources', 'planning_tasks',
      'planning_reply_consumptions', 'planning_registrations',
      'course_drafts', 'course_tables', 'course_table_schedules',
    ]
    return {
      revision,
      saved_at: updatedAt,
      store_ok: true,
      store_message: '',
      pending_restart: pending,
      runtime: {
        mode: 'real',
        started_at: startedAt,
        backend: { status: 'running' },
        project: { name: 'OfferPilot 合成演示', version: 'mock-0.1.0', source: '合成演示（不调用真实后端）' },
        storage: {
          backend: runtime.database.storage_backend,
          mysql: {
            host: runtime.database.host, port: runtime.database.port, database: runtime.database.database,
            user: runtime.database.user, password_configured: Boolean(runtime.database.password),
          },
          sqlite: sqliteStatus(),
        },
        long_term_memory_enabled: runtime.memory.long_term_memory_enabled,
      },
      ai: {
        configured: Boolean(saved.ai.base_url && saved.ai.model_name && saved.ai.api_key),
        saved: publicAi(saved.ai), runtime: publicAi(runtime.ai),
        pending_restart: pending.includes('ai'), capabilities: capabilities(),
      },
      mail: {
        configured: Boolean(saved.mail.host && saved.mail.username && saved.mail.password && saved.mail.mailbox),
        saved: publicMail(saved.mail), runtime: publicMail(runtime.mail),
        pending_restart: pending.includes('mail'),
        isolation: {
          account_id: saved.mail.account_id, mailbox: saved.mail.mailbox,
          changes_account_identity: saved.mail.account_id !== runtime.mail.account_id,
        },
      },
      offerdao: {
        configured: Boolean(saved.offerdao.api_key),
        saved: publicOfferdao(saved.offerdao), runtime: publicOfferdao(runtime.offerdao),
        pending_restart: pending.includes('offerdao'), endpoint: 'https://offerdao.ai',
      },
      jobradar: {
        configured: Boolean(saved.jobradar.home),
        saved: publicJobradar(saved.jobradar), runtime: publicJobradar(runtime.jobradar),
        pending_restart: pending.includes('jobradar'), directory: jobradarDirectory(runtime.jobradar.home),
      },
      embedding: {
        configured: Boolean(saved.embedding.base_url && saved.embedding.model_name && saved.embedding.api_key),
        saved: publicAi(saved.embedding), runtime: publicAi(runtime.embedding),
        pending_restart: pending.includes('embedding'), vector: vectorStatus(),
      },
      memory: {
        saved: { long_term_memory_enabled: saved.memory.long_term_memory_enabled },
        runtime: { long_term_memory_enabled: runtime.memory.long_term_memory_enabled },
        pending_restart: pending.includes('memory'),
      },
      database: {
        configured: Boolean(saved.database.host && saved.database.database && saved.database.user),
        saved: publicDatabase(saved.database), runtime: publicDatabase(runtime.database),
        pending_restart: pending.includes('database'), required_tables: requiredTables,
        schema_contract_error: '', write_permission_verified: false,
        note: '切换或修改数据库配置不会自动迁移旧业务记录；保存后需重启后端生效。',
      },
    }
  }

  function resolveSecret(input: unknown, clear: unknown, savedSecret: string): { value: string; reused: boolean } {
    if (clear === true) return { value: '', reused: false }
    const text = typeof input === 'string' ? input.trim() : ''
    if (text) return { value: text, reused: false }
    return { value: savedSecret, reused: true }
  }

  function checkReuse(reused: boolean, secret: string, targetChanged: boolean, confirmed: unknown, code = 'settings_secret_target_confirmation_required'): void {
    if (reused && secret && targetChanged && confirmed !== true) {
      failed(409, code, '服务地址或账户已变更。请确认是否将已保存的密钥发送到新目标，或填写新的密钥。')
    }
  }

  interface CandidateResult {
    values: Record<string, unknown>
    target: string
  }

  function candidate(group: SettingsGroup, payload: Record<string, unknown>): CandidateResult {
    if (group === 'ai' || group === 'embedding') {
      const current = saved[group]
      const secret = resolveSecret(payload.api_key, payload.clear_secret, current.api_key)
      const base = normUrl(String(payload.base_url ?? ''))
      const model = String(payload.model_name ?? '').trim()
      if (group === 'ai' && (!base || !model)) failed(422, 'settings_invalid', '请完整填写 API Base URL 与模型名称。')
      const targetChanged = base !== normUrl(current.base_url)
      checkReuse(secret.reused, secret.value, targetChanged, payload.confirm_secret_reuse)
      if (group === 'ai' && (!base || !model || !secret.value)) failed(422, 'settings_invalid', 'AI 模型需要同时填写 API Base URL、API Key 与模型名称。')
      const fields = [base, model, secret.value]
      if (group === 'embedding' && fields.some(Boolean) && !fields.every(Boolean)) {
        failed(422, 'settings_invalid', 'Embedding 三项需同时填写；如需停用，请同时清空 Base URL、模型名称并清除已保存的 API Key。')
      }
      return { values: { base_url: base, model_name: model, api_key: secret.value }, target: base }
    }
    if (group === 'mail') {
      const current = saved.mail
      const secret = resolveSecret(payload.password, payload.clear_secret, current.password)
      const username = String(payload.username ?? '').trim()
      const host = String(payload.host ?? '').trim()
      const mailbox = String(payload.mailbox ?? '').trim() || 'INBOX'
      const port = Number(payload.port)
      if (!username || !host || !mailbox || !secret.value) failed(422, 'settings_invalid', '请完整填写邮箱地址、IMAP 服务器、端口、授权码与同步文件夹。')
      if (!Number.isInteger(port) || port < 1 || port > 65535) failed(422, 'settings_invalid', 'IMAP 端口必须是 1–65535 的整数。')
      const targetChanged = host.toLowerCase() !== current.host.toLowerCase() || port !== current.port || username !== current.username
      checkReuse(secret.reused, secret.value, targetChanged, payload.confirm_secret_reuse)
      const sameIdentity = host.toLowerCase() === current.host.toLowerCase() && username === current.username
      const identity = `${host.toLowerCase()}|${username.toLowerCase()}`
      const accountId = sameIdentity ? current.account_id : `mail-${fakeHash(identity).slice(0, 8)}`
      return {
        values: { username, host, port, mailbox, password: secret.value, account_id: accountId },
        target: `${host}:${port} · ${mailbox}`,
      }
    }
    if (group === 'offerdao') {
      const secret = resolveSecret(payload.api_key, payload.clear_secret, saved.offerdao.api_key)
      return { values: { api_key: secret.value }, target: 'https://offerdao.ai' }
    }
    if (group === 'jobradar') {
      const home = String(payload.home ?? '').trim()
      if (home && jobradarDirectory(home).exists === false) failed(422, 'settings_invalid', '合成演示：该本地目录不存在或不可读。')
      if (payload.auto_update && !home) failed(422, 'settings_invalid', '请填写数据目录。')
      return { values: { home, auto_update: Boolean(payload.auto_update), hour: Number(payload.hour), minute: Number(payload.minute) }, target: home || '未填写' }
    }
    if (group === 'database') {
      const current = saved.database
      const secret = resolveSecret(payload.password, payload.clear_secret, current.password)
      const host = String(payload.host ?? '').trim()
      const database = String(payload.database ?? '').trim()
      const user = String(payload.user ?? '').trim()
      const port = Number(payload.port)
      const backend = payload.storage_backend === 'mysql' ? 'mysql' : 'memory'
      if (!host || !database || !user) failed(422, 'settings_invalid', '请完整填写 MySQL 主机、数据库名称与用户名。')
      if (!Number.isInteger(port) || port < 1 || port > 65535) failed(422, 'settings_invalid', 'MySQL 端口必须是 1–65535 的整数。')
      const targetChanged = host.toLowerCase() !== current.host.toLowerCase() || port !== current.port || database !== current.database || user !== current.user
      checkReuse(secret.reused, secret.value, targetChanged, payload.confirm_secret_reuse)
      return {
        values: { storage_backend: backend, host, port, database, user, password: secret.value },
        target: `${host}:${port}/${database}`,
      }
    }
    if (group === 'memory') {
      return { values: { long_term_memory_enabled: payload.long_term_memory_enabled === true }, target: '长期记忆开关' }
    }
    failed(422, 'settings_invalid', '未知设置分组。')
  }

  function databaseProbe(payload: Record<string, unknown>, checkSchema: boolean): SettingsTestResult {
    const result = candidate('database', payload)
    const values = result.values as { host: string; database: string }
    const missing = values.database.toLowerCase().includes('missing') || values.host.toLowerCase().includes('fail')
    if (missing) {
      return checkSchema
        ? { ok: false, message: '连接成功，但目标数据库缺少必要表结构（合成演示）：applications、schedules 等。', target: result.target, details: { missing_tables: ['applications', 'schedules'], required_count: 16, connected: true } }
        : { ok: false, message: 'MySQL 目标数据库不存在（合成演示）。', target: result.target, details: { connected: false } }
    }
    return checkSchema
      ? { ok: true, message: '数据库连接成功（合成演示），16 张必要表全部存在。', target: result.target, details: { missing_tables: [], required_count: 16, connected: true } }
      : { ok: true, message: '数据库连接成功（合成演示）。', target: result.target, details: { connected: true } }
  }

  return {
    async indexKnowledge(version) {
      if (version !== revision) failed(409, 'settings_revision_conflict', '请刷新设置。')
      indexed.add(identityOf(saved.embedding))
      return { count: vectorCounts.knowledge, vector: vectorStatus() }
    },
    async updateRadar(version) {
      if (version !== revision) failed(409, 'settings_revision_conflict', '请刷新设置。')
      const directory = jobradarDirectory(runtime.jobradar.home)
      directory.snapshot.last_run_finished_at = new Date().toISOString()
      return { outcome: 'success', directory }
    },
    async getOverview(): Promise<SettingsOverview> {
      return clone(buildOverview())
    },
    async save(group: SettingsGroup, payload: Record<string, unknown>): Promise<SettingsSaveResponse> {
      if (Number(payload.expected_revision) !== revision) {
        failed(409, 'settings_revision_conflict', `配置已被其他页面更新（当前版本 ${revision}），请重新加载后再保存。`)
      }
      if (group === 'database' && payload.acknowledge_no_migration !== true) {
        failed(422, 'settings_invalid', '请先确认：切换或修改数据库不会自动迁移旧数据库中的业务记录。')
      }
      if (group === 'database') {
        const probe = databaseProbe(payload, true)
        if (!probe.ok) failed(400, 'settings_candidate_invalid', `未保存数据库配置：${probe.message}`)
      }
      const result = candidate(group, payload)
      ;(saved as unknown as Record<string, unknown>)[group] = { ...(saved as unknown as Record<string, Record<string, unknown>>)[group], ...result.values }
      if (group !== 'database') {
        ;(runtime as unknown as Record<string, unknown>)[group] = clone((saved as unknown as Record<string, unknown>)[group])
      }
      revision += 1
      updatedAt = new Date().toISOString()
      const overview = buildOverview()
      const restartRequired = group === 'database' && JSON.stringify(saved.database) !== JSON.stringify(runtime.database)
      let message = '配置已保存并生效（合成演示）。'
      if (group === 'database') message = restartRequired ? '数据库配置已保存为待生效配置（合成演示）；请重启 FastAPI 后端后生效。旧数据库不会被自动迁移或修改。' : '数据库配置已保存（合成演示），无需重启。'
      if (group === 'memory') message = saved.memory.long_term_memory_enabled ? '长期记忆已启用（合成演示）。' : '长期记忆已停用（合成演示）；已有偏好向量和知识库保留，未删除。'
      if (group === 'embedding') message = overview.embedding.vector.status === 'incompatible' ? 'Embedding 配置已保存（合成演示）。检测到旧向量索引与当前模型不兼容：将使用独立索引，旧索引保留；请重新构建知识库。' : 'Embedding 配置已保存并生效（合成演示）。'
      if (group === 'mail') message = `邮箱配置已保存并生效（合成演示）。当前同步隔离标识：${saved.mail.account_id} / ${saved.mail.mailbox}。`
      return { overview, result: { ok: true, group, message, restart_required: restartRequired, applied: !restartRequired } }
    },
    async test(group: SettingsTestGroup, payload: Record<string, unknown>): Promise<SettingsTestResult> {
      if (group === 'database') return databaseProbe(payload, false)
      const result = candidate(group, payload)
      const values = result.values as Record<string, unknown>
      if (group === 'ai') {
        const fingerprint = `${normUrl(String(values.base_url))}|${String(values.model_name)}`
        verifications.add(fingerprint)
        return {
          ok: true,
          message: '连接成功（合成演示）：模型返回了文本响应。仅文本生成已通过本次检测。',
          target: result.target,
          details: { model: values.model_name, text_generation_verified: true },
        }
      }
      if (group === 'embedding') {
        return { ok: true, message: 'Embedding 连接成功（合成演示）：固定测试文本返回 16 维向量。', target: result.target, details: { dimension: 16, test_text: 'fixed-public-text' } }
      }
      if (group === 'mail') {
        return { ok: true, message: 'IMAP 登录成功（合成演示），目标文件夹可只读访问（未同步邮件、未修改已读状态）。', target: result.target, details: {} }
      }
      if (group === 'offerdao') {
        if (!textPresent(values.api_key)) return { ok: false, message: 'OfferDao 尚未配置 API Key（合成演示）。', target: result.target, details: {} }
        return { ok: true, message: 'OfferDao 认证成功（合成演示），官方岗位搜索服务可用（仅检测，未登记岗位）。', target: result.target, details: {} }
      }
      if (group === 'jobradar') {
        const home = String(values.home ?? '')
        const directory = jobradarDirectory(home)
        if (!directory.exists) return { ok: false, message: '合成演示：目录不存在、不是目录或当前不可读。', target: home, details: {} }
        if (!home) return { ok: false, message: '请先填写 Job Radar 本地数据目录。', target: '', details: {} }
        const snapshot = directory.snapshot
        return {
          ok: true,
          message: `目录可用（合成演示）；活动快照可读，数据截至 ${snapshot.data_as_of ?? '未知时间'}。`,
          target: directory.resolved_path ?? home,
          details: directory as unknown as Record<string, unknown>,
        }
      }
      return { ok: false, message: '未知检测类型。', target: '', details: {} }
    },
    async listModels(payload: Record<string, unknown>): Promise<SettingsModelsResult> {
      const base = String(payload.base_url ?? '').trim()
      if (!base) return { ok: false, models: [], message: '请先填写 API Base URL。', target: '' }
      return {
        ok: true,
        models: ['offerpilot-demo-chat', 'offerpilot-demo-reasoner', 'offerpilot-demo-fast'],
        message: '获取到 3 个模型（合成演示）；选择后仍需测试连接。',
        target: base,
      }
    },
    async checkDatabaseSchema(payload: Record<string, unknown>): Promise<SettingsTestResult> {
      return databaseProbe(payload, true)
    },
  }
}
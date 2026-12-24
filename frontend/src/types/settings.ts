/** P6-C9 系统设置：真实配置中心与合成演示共用的接口类型。 */

export type SettingsGroup = 'ai' | 'mail' | 'offerdao' | 'jobradar' | 'embedding' | 'memory' | 'database'
export type SettingsSectionKey = 'ai' | 'mail' | 'sources' | 'knowledge' | 'system'
export type SettingsTestGroup = 'ai' | 'mail' | 'offerdao' | 'jobradar' | 'embedding' | 'database'

export interface AiSettingsPublic {
  configured: boolean
  base_url: string
  model_name: string
  api_key_configured: boolean
}

export interface MailSettingsPublic {
  configured: boolean
  username: string
  host: string
  port: number
  mailbox: string
  account_id: string
  password_configured: boolean
}

export interface OfferDaoSettingsPublic {
  configured: boolean
  api_key_configured: boolean
}

export interface OfferDaoSection {
  configured: boolean
  saved: OfferDaoSettingsPublic
  runtime: OfferDaoSettingsPublic
  pending_restart: boolean
  endpoint: string
}

export interface JobRadarSettingsPublic extends JobRadarForm {
  configured: boolean
}

export interface EmbeddingSettingsPublic {
  configured: boolean
  base_url: string
  model_name: string
  api_key_configured: boolean
}

export interface DatabaseSettingsPublic {
  configured: boolean
  storage_backend: 'memory' | 'mysql'
  host: string
  port: number
  database: string
  user: string
  password_configured: boolean
}

export interface CapabilityState {
  status: 'verified' | 'unverified'
  detail: string
  verified_at: string | null
}

export type CapabilityKey = 'text_generation' | 'tool_calling' | 'structured_output' | 'vision'

export interface AiSection {
  configured: boolean
  saved: AiSettingsPublic
  runtime: AiSettingsPublic
  pending_restart: boolean
  capabilities: Record<CapabilityKey, CapabilityState>
}

export interface MailSection {
  configured: boolean
  saved: MailSettingsPublic
  runtime: MailSettingsPublic
  pending_restart: boolean
  isolation: { account_id: string; mailbox: string; changes_account_identity: boolean }
}

export interface JobRadarSnapshotInfo {
  available: boolean
  active_version: string | null
  data_as_of: string | null
  message: string
  last_run_finished_at: string | null
  last_run_outcome: string | null
}

export interface JobRadarDirectory {
  home: string
  resolved_path: string | null
  exists: boolean
  is_dir: boolean
  readable: boolean
  snapshot: JobRadarSnapshotInfo
}

export interface JobRadarSection {
  configured: boolean
  saved: JobRadarSettingsPublic
  runtime: JobRadarSettingsPublic
  pending_restart: boolean
  directory: JobRadarDirectory
}

export interface VectorCollectionState {
  collection: string | null
  vector_count: number
  state: 'ready' | 'empty' | 'legacy_unverified' | 'incompatible' | 'missing'
}

export interface VectorIndexStatus {
  status: 'unconfigured' | 'legacy_unverified' | 'incompatible' | 'ready' | 'not_indexed'
  message: string
  identity: string | null
  model: string
  target: string
  collections: { knowledge: VectorCollectionState; preferences: VectorCollectionState }
  legacy_unverified: boolean
  incompatible_vectors_exist: boolean
}

export interface EmbeddingSection {
  configured: boolean
  saved: EmbeddingSettingsPublic
  runtime: EmbeddingSettingsPublic
  pending_restart: boolean
  vector: VectorIndexStatus
}

export interface MemorySection {
  saved: { long_term_memory_enabled: boolean }
  runtime: { long_term_memory_enabled: boolean }
  pending_restart: boolean
}

export interface DatabaseSection {
  configured: boolean
  saved: DatabaseSettingsPublic
  runtime: DatabaseSettingsPublic
  pending_restart: boolean
  required_tables: string[]
  schema_contract_error: string
  write_permission_verified: boolean
  note: string
}

export interface SqliteStorageStatus {
  key: string
  label: string
  path: string
  exists: boolean
  size_bytes: number | null
}

export interface SettingsOverview {
  revision: number
  saved_at: string | null
  store_ok: boolean
  store_message: string
  pending_restart: SettingsGroup[]
  runtime: {
    mode: 'real'
    started_at: string
    backend: { status: string }
    project: { name: string; version: string; source: string }
    storage: {
      backend: 'memory' | 'mysql' | string
      mysql: { host: string; port: number; database: string; user: string; password_configured: boolean }
      sqlite: SqliteStorageStatus[]
    }
    long_term_memory_enabled: boolean
  }
  ai: AiSection
  mail: MailSection
  offerdao: OfferDaoSection
  jobradar: JobRadarSection
  embedding: EmbeddingSection
  memory: MemorySection
  database: DatabaseSection
}

export interface SettingsTestResult {
  ok: boolean
  message: string
  target: string
  details: Record<string, unknown>
}

export interface SettingsModelsResult {
  ok: boolean
  models: string[]
  message: string
  target: string
}

export interface SettingsSaveResult {
  ok: boolean
  group: SettingsGroup
  message: string
  restart_required: boolean
  applied: boolean
}

export interface SettingsSaveResponse {
  overview: SettingsOverview
  result: SettingsSaveResult
}

export interface SettingsTransport {
  indexKnowledge(revision: number): Promise<{ count: number; vector: VectorIndexStatus }>
  updateRadar(revision: number): Promise<{ outcome: 'success' | 'failed' | 'no_update'; directory: JobRadarDirectory }>
  getOverview(): Promise<SettingsOverview>
  save(group: SettingsGroup, payload: Record<string, unknown>): Promise<SettingsSaveResponse>
  test(group: SettingsTestGroup, payload: Record<string, unknown>): Promise<SettingsTestResult>
  listModels(payload: Record<string, unknown>): Promise<SettingsModelsResult>
  checkDatabaseSchema(payload: Record<string, unknown>): Promise<SettingsTestResult>
}

export interface AiForm {
  base_url: string
  model_name: string
  api_key: string
  clear_secret: boolean
  confirm_secret_reuse: boolean
}

export interface MailForm {
  username: string
  host: string
  port: string
  mailbox: string
  password: string
  clear_secret: boolean
  confirm_secret_reuse: boolean
}

export interface OfferDaoForm {
  api_key: string
  clear_secret: boolean
}

export interface JobRadarForm { home: string; auto_update: boolean; hour: number; minute: number }

export interface EmbeddingForm {
  base_url: string
  model_name: string
  api_key: string
  clear_secret: boolean
  confirm_secret_reuse: boolean
}

export interface MemoryForm { long_term_memory_enabled: boolean }

export interface DatabaseForm {
  storage_backend: 'memory' | 'mysql'
  host: string
  port: string
  database: string
  user: string
  password: string
  clear_secret: boolean
  confirm_secret_reuse: boolean
  acknowledge_no_migration: boolean
}

export interface SettingsForms {
  ai: AiForm
  mail: MailForm
  offerdao: OfferDaoForm
  jobradar: JobRadarForm
  embedding: EmbeddingForm
  memory: MemoryForm
  database: DatabaseForm
}

export type SettingsBusyKind = 'test' | 'save' | 'models' | 'schema' | 'index' | 'update' | null

export function emptySettingsForms(): SettingsForms {
  return {
    ai: { base_url: '', model_name: '', api_key: '', clear_secret: false, confirm_secret_reuse: false },
    mail: { username: '', host: '', port: '993', mailbox: 'INBOX', password: '', clear_secret: false, confirm_secret_reuse: false },
    offerdao: { api_key: '', clear_secret: false },
    jobradar: { home: '', auto_update: false, hour: 6, minute: 0 },
    embedding: { base_url: '', model_name: '', api_key: '', clear_secret: false, confirm_secret_reuse: false },
    memory: { long_term_memory_enabled: true },
    database: {
      storage_backend: 'memory', host: '', port: '3306', database: '', user: '', password: '',
      clear_secret: false, confirm_secret_reuse: false, acknowledge_no_migration: false,
    },
  }
}
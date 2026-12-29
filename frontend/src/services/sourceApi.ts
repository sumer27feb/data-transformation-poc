import type { JSONSchema, SourceFile, SourceConfigCreate, SavedSourceConfig, SourceConfigSummary, SourceConfigVersionCreate, SourceConfigListResponse, SourceConfigVersionsResponse } from '../types/schema'

export class ApiError extends Error {
  readonly status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    const validation = Array.isArray(detail) ? detail.map((issue: { loc?: unknown[]; msg?: string }) => `${issue.loc?.slice(1).join('.') || 'Request'}: ${issue.msg || 'Invalid value'}`).join('; ') : ''
    throw new ApiError(typeof detail === 'string' ? detail : typeof detail?.message === 'string' ? detail.message : validation || `Request failed (${response.status}). Check that the backend is running.`, response.status)
  }
  return response.json() as Promise<T>
}

function isSummary(value: unknown): value is SourceConfigSummary {
  if (!value || typeof value !== 'object') return false
  const v = value as Partial<SourceConfigSummary>
  return typeof v.source_id === 'string' && !!v.source_id && typeof v.version === 'number' && Number.isInteger(v.version) && v.version >= 1 &&
    typeof v.name === 'string' && typeof v.description === 'string' && typeof v.created_at === 'string' && Number.isFinite(Date.parse(v.created_at)) &&
    typeof v.updated_at === 'string' && Number.isFinite(Date.parse(v.updated_at)) &&
    (v.parent_version == null || (Number.isInteger(v.parent_version) && v.parent_version >= 1 && v.parent_version < v.version)) &&
    (v.change_note === undefined || typeof v.change_note === 'string')
}
function assertConfig(value: unknown, operation: 'load' | 'save'): SavedSourceConfig {
  if (!isSummary(value) || !('schema' in value) || !value.schema || typeof value.schema !== 'object' || Array.isArray(value.schema)) {
    throw new Error(operation === 'save' ? 'Unexpected save response. The configuration may already have been written.' : 'Unexpected configuration response from the backend.')
  }
  return value as SavedSourceConfig
}
const root = '/api/source-configs'
const configUrl = (id: string) => `${root}/${encodeURIComponent(id)}`
const jsonPost = (payload: unknown, signal?: AbortSignal): RequestInit => ({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal})

export async function listSources(signal?: AbortSignal): Promise<SourceFile[]> {
  const data = await request<{ files: SourceFile[] }>('/api/sources', { signal })
  if (!Array.isArray(data.files)) throw new Error('Unexpected dataset list response.')
  return data.files.filter(file => file.key.toLowerCase().endsWith('.ndjson'))
}
export async function inferSourceSchema(key: string, limit: number, signal?: AbortSignal): Promise<JSONSchema> {
  const result = await request<{ schema: JSONSchema }>(`${root}/infer`, jsonPost({key,limit},signal))
  if (typeof result.schema !== 'boolean' && (!result.schema || typeof result.schema !== 'object' || Array.isArray(result.schema))) throw new Error('The backend did not return a JSON Schema.')
  return result.schema
}
export async function createSourceConfig(payload: SourceConfigCreate, signal?: AbortSignal): Promise<SavedSourceConfig> {
  const config = assertConfig(await request<unknown>(root, jsonPost(payload,signal)), 'save')
  if (config.version !== 1) throw new Error('Unexpected initial version returned. The configuration may already have been created.')
  return config
}
export async function listSourceConfigs(signal?: AbortSignal): Promise<SourceConfigSummary[]> {
  const data = await request<SourceConfigListResponse>(root, {signal})
  if (!data || !Array.isArray(data.configs) || !data.configs.every(isSummary) || data.count !== data.configs.length) throw new Error('Unexpected saved configurations response.')
  return data.configs
}
export async function getSourceConfig(id: string, version?: number, signal?: AbortSignal): Promise<SavedSourceConfig> {
  const config = assertConfig(await request<unknown>(configUrl(id)+(version===undefined?'':`?version=${version}`), {signal}), 'load')
  if (config.source_id !== id || (version!==undefined && config.version!==version)) throw new Error('The backend returned a different configuration or version.')
  return config
}
export async function listSourceConfigVersions(id: string, signal?: AbortSignal): Promise<SourceConfigVersionsResponse> {
  const data = await request<SourceConfigVersionsResponse>(`${configUrl(id)}/versions`, {signal})
  if (!data || data.source_id!==id || !Array.isArray(data.versions) || !data.versions.length || data.count!==data.versions.length || !data.versions.every(v=>isSummary(v)&&v.source_id===id) || data.latest_version!==Math.max(...data.versions.map(v=>v.version))) throw new Error('Unexpected version history response.')
  return {...data,versions:[...data.versions].sort((a,b)=>b.version-a.version)}
}
export async function createSourceConfigVersion(id: string, payload: SourceConfigVersionCreate, signal?: AbortSignal): Promise<SavedSourceConfig> {
  const config = assertConfig(await request<unknown>(`${configUrl(id)}/versions`,jsonPost(payload,signal)), 'save')
  if (config.source_id!==id || ![payload.base_version,payload.base_version+1].includes(config.version)) throw new Error('Unexpected revision returned. The write may already have succeeded.')
  return config
}


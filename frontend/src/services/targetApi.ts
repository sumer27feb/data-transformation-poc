import type { SchemaObject, TargetTemplate, TargetConfigCreate, SavedTargetConfig, TargetConfigSummary, TargetConfigVersionCreate, TargetConfigListResponse, TargetConfigVersionsResponse } from '../types/schema'

import { ApiError } from './sourceApi'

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

function isSummary(value: unknown): value is TargetConfigSummary {
  if (!value || typeof value !== 'object') return false
  const v = value as Partial<TargetConfigSummary>
  return typeof v.target_id === 'string' && !!v.target_id && typeof v.version === 'number' && Number.isInteger(v.version) && v.version >= 1 &&
    typeof v.name === 'string' && typeof v.description === 'string' && typeof v.created_at === 'string' && Number.isFinite(Date.parse(v.created_at)) &&
    typeof v.updated_at === 'string' && Number.isFinite(Date.parse(v.updated_at)) &&
    (v.parent_version == null || (Number.isInteger(v.parent_version) && v.parent_version >= 1 && v.parent_version < v.version)) &&
    (v.change_note === undefined || typeof v.change_note === 'string')
}
function assertConfig(value: unknown, operation: 'load' | 'save'): SavedTargetConfig {
  if (!isSummary(value) || !('schema' in value) || !value.schema || typeof value.schema !== 'object' || Array.isArray(value.schema)) {
    throw new Error(operation === 'save' ? 'Unexpected save response. The configuration may already have been written.' : 'Unexpected configuration response from the backend.')
  }
  return value as SavedTargetConfig
}
const root = '/api/target-configs'
const configUrl = (id: string) => `${root}/${encodeURIComponent(id)}`
const jsonPost = (payload: unknown, signal?: AbortSignal): RequestInit => ({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal})

export async function validateTargetSchema(schema: unknown, signal?: AbortSignal): Promise<SchemaObject> {
  const result = await request<{schema: SchemaObject}>(root + '/validate', jsonPost({schema}, signal))
  return result.schema
}
export async function listTargetTemplates(signal?: AbortSignal): Promise<TargetTemplate[]> {
  return request<TargetTemplate[]>(root + '/templates', {signal})
}
export async function createTargetConfig(payload: TargetConfigCreate, signal?: AbortSignal): Promise<SavedTargetConfig> {
  const config = assertConfig(await request<unknown>(root, jsonPost(payload,signal)), 'save')
  if (config.version !== 1) throw new Error('Unexpected initial version returned. The configuration may already have been created.')
  return config
}
export async function listTargetConfigs(signal?: AbortSignal): Promise<TargetConfigSummary[]> {
  const data = await request<TargetConfigListResponse>(root, {signal})
  if (!data || !Array.isArray(data.configs) || !data.configs.every(isSummary) || data.count !== data.configs.length) throw new Error('Unexpected saved configurations response.')
  return data.configs
}
export async function getTargetConfig(id: string, version?: number, signal?: AbortSignal): Promise<SavedTargetConfig> {
  const config = assertConfig(await request<unknown>(configUrl(id)+(version===undefined?'':`?version=${version}`), {signal}), 'load')
  if (config.target_id !== id || (version!==undefined && config.version!==version)) throw new Error('The backend returned a different configuration or version.')
  return config
}
export async function listTargetConfigVersions(id: string, signal?: AbortSignal): Promise<TargetConfigVersionsResponse> {
  const data = await request<TargetConfigVersionsResponse>(`${configUrl(id)}/versions`, {signal})
  if (!data || data.target_id!==id || !Array.isArray(data.versions) || !data.versions.length || data.count!==data.versions.length || !data.versions.every(v=>isSummary(v)&&v.target_id===id) || data.latest_version!==Math.max(...data.versions.map(v=>v.version))) throw new Error('Unexpected version history response.')
  return {...data,versions:[...data.versions].sort((a,b)=>b.version-a.version)}
}
export async function createTargetConfigVersion(id: string, payload: TargetConfigVersionCreate, signal?: AbortSignal): Promise<SavedTargetConfig> {
  const config = assertConfig(await request<unknown>(`${configUrl(id)}/versions`,jsonPost(payload,signal)), 'save')
  if (config.target_id!==id || ![payload.base_version,payload.base_version+1].includes(config.version)) throw new Error('Unexpected revision returned. The write may already have succeeded.')
  return config
}


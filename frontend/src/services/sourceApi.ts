import type { JSONSchema, SourceFile, SourceConfigCreate, SavedSourceConfig } from '../types/schema'

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    const validation = Array.isArray(detail) ? detail.map((issue: { loc?: unknown[]; msg?: string }) => `${issue.loc?.slice(1).join('.') || 'Request'}: ${issue.msg || 'Invalid value'}`).join('; ') : ''
    throw new Error(typeof detail === 'string' ? detail : validation || `Request failed (${response.status}). Check that the backend is running.`)
  }
  return response.json() as Promise<T>
}
export async function listSources(signal?: AbortSignal): Promise<SourceFile[]> {
  const data = await request<{ files: SourceFile[] }>('/api/sources', { signal })
  if (!Array.isArray(data.files)) throw new Error('Unexpected dataset list response.')
  return data.files.filter(file => file.key.toLowerCase().endsWith('.ndjson'))
}
export async function inferSourceSchema(key: string, limit: number, signal?: AbortSignal): Promise<JSONSchema> {
  const result = await request<{ schema: JSONSchema }>('/api/source-configs/infer', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, limit }), signal,
  })
  if (typeof result.schema !== 'boolean' && (!result.schema || typeof result.schema !== 'object' || Array.isArray(result.schema))) {
    throw new Error('The backend did not return a JSON Schema.')
  }
  return result.schema
}

export async function createSourceConfig(payload: SourceConfigCreate, signal?: AbortSignal): Promise<SavedSourceConfig> {
  const result = await request<SavedSourceConfig>('/api/source-configs', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload), signal,
  })
  if (!result || typeof result.source_id !== 'string' || !result.source_id ||
      !Number.isInteger(result.version) || result.version < 1 ||
      typeof result.created_at !== 'string' || !Number.isFinite(Date.parse(result.created_at)) ||
      typeof result.updated_at !== 'string' || !Number.isFinite(Date.parse(result.updated_at)) ||
      typeof result.name !== 'string' || typeof result.description !== 'string' ||
      !result.schema || typeof result.schema !== 'object' || Array.isArray(result.schema)) {
    throw new Error('The backend returned an unexpected save response. The configuration may already have been created.')
  }
  return result
}

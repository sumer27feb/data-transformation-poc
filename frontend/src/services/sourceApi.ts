import type { JSONSchema, SourceFile } from '../types/schema'

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${response.status}). Check that the backend is running.`)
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

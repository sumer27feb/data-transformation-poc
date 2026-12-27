import type { MappingReference, TransformationArtifact, TransformationArtifactResult } from '../types/artifact'

export class TransformationApiError extends Error {
  readonly status: number
  readonly details: Record<string, string>
  constructor(message: string, status: number, details: Record<string, string> = {}) {
    super(message)
    this.name = 'TransformationApiError'
    this.status = status
    this.details = details
  }
}

async function request(path: string, options?: RequestInit): Promise<Response> {
  const response = await fetch(path, { cache: 'no-store', ...options })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    const fields: Record<string, string> = {}
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      for (const key of ['code', 'stage', 'node_id', 'operation', 'field_pointer']) {
        if (typeof detail[key] === 'string' && detail[key]) fields[key] = detail[key]
      }
    }
    const message = typeof detail === 'string' ? detail
      : typeof detail?.message === 'string' ? detail.message
      : Array.isArray(detail) ? detail.map((issue: {loc?: unknown[]; msg?: string}) =>
          (issue.loc?.slice(1).join('.') || 'Request') + ': ' + (issue.msg || 'Invalid value')).join('; ')
      : 'Request failed (' + response.status + '). Check the backend connection.'
    throw new TransformationApiError(message, response.status, fields)
  }
  return response
}

const integer = (v: unknown, min: number) => typeof v === 'number' && Number.isInteger(v) && v >= min
const string = (v: unknown) => typeof v === 'string' && v.length > 0

function artifact(value: unknown): TransformationArtifact {
  if (!value || typeof value !== 'object') throw new Error('Unexpected artifact response.')
  const v = value as TransformationArtifact
  if (!string(v.artifact_id) || !integer(v.version, 1) ||
    v.parent_version !== (v.version === 1 ? null : v.version - 1) ||
    !string(v.name) || typeof v.description !== 'string' ||
    !string(v.source?.source_id) || !integer(v.source?.version, 1) ||
    !string(v.target?.target_id) || !integer(v.target?.version, 1) ||
    !string(v.mapping?.mapping_id) || !integer(v.mapping?.version, 1) ||
    ![v.compiler_version, v.spark_version, v.data_type_registry_version, v.transformation_registry_version].every(string) ||
    typeof v.checksum !== 'string' || !/^[a-f0-9]{64}$/.test(v.checksum) ||
    ![v.node_count, v.size_bytes, v.line_count].every(n => integer(n, 1)) ||
    ![v.target_field_count, v.validation_check_count, v.native_obligation_count].every(n => integer(n, 0)) ||
    !v.spark_settings || typeof v.spark_settings !== 'object' || Array.isArray(v.spark_settings) ||
    !Object.values(v.spark_settings).every(s => typeof s === 'string') ||
    !string(v.created_at) || !Number.isFinite(Date.parse(v.created_at))) {
    throw new Error('Unexpected artifact metadata from backend.')
  }
  return v
}

function list(value: unknown): TransformationArtifact[] {
  if (!Array.isArray(value)) throw new Error('Unexpected artifact list response.')
  return value.map(artifact)
}

const root = '/api/artifacts'
const url = (id: string) => root + '/' + encodeURIComponent(id)
const revision = (id: string, version: number) => url(id) + '/' + version

export async function listArtifacts(signal?: AbortSignal) {
  return list(await (await request(root, { signal })).json())
}
export async function listArtifactVersions(id: string, signal?: AbortSignal) {
  const items = list(await (await request(url(id) + '/versions', { signal })).json())
  if (!items.length || items.some(a => a.artifact_id !== id)) throw new Error('Unexpected artifact version history.')
  return items.sort((a, b) => b.version - a.version)
}
export async function getArtifact(id: string, version: number, signal?: AbortSignal) {
  const item = artifact(await (await request(revision(id, version), { signal })).json())
  if (item.artifact_id !== id || item.version !== version) throw new Error('Backend returned a different artifact revision.')
  return item
}
export async function getArtifactCode(id: string, version: number, signal?: AbortSignal) {
  const response = await request(revision(id, version) + '/code', { signal })
  if (!response.headers.get('content-type')?.includes('text/plain')) throw new Error('Unexpected PySpark preview response.')
  return response.text()
}
export async function downloadArtifact(id: string, version: number) {
  const response = await request(revision(id, version) + '/download')
  if (!response.headers.get('content-type')?.includes('application/octet-stream')) throw new Error('Unexpected PySpark download response.')
  return response.blob()
}
export async function generateArtifact(mapping: MappingReference): Promise<TransformationArtifactResult> {
  const response = await request('/api/transformations/generate', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mapping }),
  })
  const body = await response.json()
  const item = artifact(body?.artifact)
  if (typeof body?.created !== 'boolean' || body.created !== (response.status === 201) ||
    item.mapping.mapping_id !== mapping.mapping_id || item.mapping.version !== mapping.version) {
    throw new Error('Unexpected generation response. Refresh artifacts before retrying; the write may have completed.')
  }
  return { artifact: item, created: body.created }
}

import { EXECUTION_STATUSES, isTerminal, type ExecutionStatus, type JobExecution, type JobExecutionCreate, type ExecutionResults } from '../types/execution'

export class ExecutionApiError extends Error {
  readonly status: number
  readonly code?: string
  constructor(message: string, status: number, code?: string) {
    super(message)
    this.name = 'ExecutionApiError'
    this.status = status
    this.code = code
  }
}

const root = '/api/executions'
const pathFor = (id: string) => root + '/' + encodeURIComponent(id)

async function request(path: string, options?: RequestInit): Promise<Response> {
  const response = await fetch(path, { cache: 'no-store', ...options })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    const message = typeof detail === 'string' ? detail
      : typeof detail?.message === 'string' ? detail.message
      : Array.isArray(detail) ? detail.map((issue: { loc?: unknown[]; msg?: string }) =>
          (issue.loc?.slice(1).join('.') || 'Request') + ': ' + (issue.msg || 'Invalid value')).join('; ')
      : 'Request failed (' + response.status + '). Check the backend connection.'
    throw new ExecutionApiError(message, response.status, typeof detail?.code === 'string' ? detail.code : undefined)
  }
  return response
}

const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const str = (v: unknown): v is string => typeof v === 'string' && v.length > 0
const int = (v: unknown, min = 0): v is number => typeof v === 'number' && Number.isInteger(v) && v >= min
const stamp = (v: unknown) => str(v) && Number.isFinite(Date.parse(v))
const sha = (v: unknown) => str(v) && /^[a-f0-9]{64}$/.test(v)
const optional = (v: unknown, check: (x: unknown) => boolean) => v === null || check(v)
const ref = (v: unknown, key: string) => record(v) && str(v[key]) && int(v.version, 1)
const status = (v: unknown): v is ExecutionStatus => typeof v === 'string' && EXECUTION_STATUSES.includes(v as ExecutionStatus)
const summary = (v: unknown) => record(v) && int(v.input_count) && int(v.accepted_count) && int(v.rejected_count) && v.input_count === v.accepted_count + v.rejected_count
const output = (v: unknown) => record(v) && str(v.key) && int(v.size_bytes) && sha(v.checksum) && str(v.content_type)
const outputs = (v: unknown) => record(v) && output(v.accepted) && output(v.rejected) && output(v.summary)
function parseJob(v: unknown): JobExecution {
  if (!record(v) || !str(v.execution_id) || !str(v.name) || typeof v.description !== 'string' ||
      !ref(v.artifact, 'artifact_id') || !sha(v.artifact_checksum) || !ref(v.source, 'source_id') ||
      !ref(v.target, 'target_id') || !ref(v.mapping, 'mapping_id') ||
      !record(v.input) || !str(v.input.bucket) || !str(v.input.key) || !int(v.input.size_bytes) ||
      !str(v.input.etag) || !optional(v.input.version_id, str) || !stamp(v.input.last_modified) || !optional(v.input.checksum, sha) ||
      !record(v.runtime) || ![v.runtime.docker_image,v.runtime.spark_version,v.runtime.spark_master,v.runtime.docker_memory,v.runtime.driver_memory,v.runtime.container_name].every(str) ||
      !int(v.runtime.docker_cpus,1) || !int(v.runtime.timeout_seconds,1) || !optional(v.runtime.container_id,str) ||
      !status(v.status) || typeof v.cancel_requested !== 'boolean' ||
      !optional(v.summary,summary) || !optional(v.outputs,outputs) || !optional(v.log_file,output) ||
      !optional(v.failure, x => record(x) && status(x.stage) && !isTerminal(x.stage) && str(x.code) && str(x.message) && stamp(x.occurred_at) &&
          optional(x.exit_code, n => typeof n === 'number' && Number.isInteger(n))) ||
      !stamp(v.created_at) || !stamp(v.updated_at) || !optional(v.started_at,stamp) || !optional(v.finished_at,stamp) ||
      (v.status === 'SUCCEEDED' && (!v.summary || !v.outputs)) || (isTerminal(v.status) && !v.finished_at)) {
    throw new Error('Unexpected execution metadata from backend.')
  }
  return v as unknown as JobExecution
}

export async function listExecutions(signal?: AbortSignal, filter?: ExecutionStatus): Promise<JobExecution[]> {
  const data: unknown = await (await request(root + (filter ? '?status=' + filter : ''), { signal })).json()
  if (!Array.isArray(data)) throw new Error('Unexpected execution history from backend.')
  return data.map(parseJob).sort((a,b) => Date.parse(b.created_at) - Date.parse(a.created_at))
}
export async function getExecution(id: string, signal?: AbortSignal) {
  const job = parseJob(await (await request(pathFor(id), { signal })).json())
  if (job.execution_id !== id) throw new Error('Backend returned a different execution.')
  return job
}
export async function submitExecution(payload: JobExecutionCreate) {
  const response = await request(root, { method: 'POST', headers: { 'Content-Type':'application/json' }, body: JSON.stringify(payload) })
  const job = parseJob(await response.json())
  if (response.status !== 202 || job.artifact.artifact_id !== payload.artifact.artifact_id || job.artifact.version !== payload.artifact.version || job.input.key !== payload.input_key)
    throw new Error('Unexpected submission response. Check history before submitting again.')
  return job
}
export async function cancelExecution(id: string) {
  const response = await request(pathFor(id) + '/cancel', { method: 'POST' })
  const job = parseJob(await response.json())
  if (![200,202].includes(response.status) || job.execution_id !== id) throw new Error('Unexpected cancellation response. Refresh the execution before retrying.')
  return job
}
export async function getExecutionResults(id: string, signal?: AbortSignal): Promise<ExecutionResults> {
  const v: unknown = await (await request(pathFor(id) + '/results', { signal })).json()
  if (!record(v) || v.execution_id !== id || v.status !== 'SUCCEEDED' || !summary(v.summary) || !outputs(v.outputs))
    throw new Error('Unexpected execution results response.')
  return v as unknown as ExecutionResults
}
export async function getExecutionLogs(id: string, signal?: AbortSignal): Promise<string> {
  const response = await request(pathFor(id) + '/logs', { signal })
  if (!response.headers.get('content-type')?.includes('text/plain')) throw new Error('Unexpected execution log response.')
  return response.text()
}

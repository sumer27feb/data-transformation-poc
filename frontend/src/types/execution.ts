import type { TransformationArtifact } from './artifact'

export const EXECUTION_STATUSES = ['QUEUED', 'PREPARING', 'RUNNING', 'PERSISTING', 'SUCCEEDED', 'FAILED', 'CANCELLED'] as const
export type ExecutionStatus = typeof EXECUTION_STATUSES[number]
export type ActiveExecutionStatus = 'QUEUED' | 'PREPARING' | 'RUNNING' | 'PERSISTING'
export interface ArtifactReference { artifact_id: string; version: number }
export interface JobExecutionCreate {
  name: string
  description: string
  artifact: ArtifactReference
  input_key: string
}
export interface ExecutionInput {
  bucket: string
  key: string
  size_bytes: number
  etag: string
  version_id: string | null
  last_modified: string
  checksum: string | null
}
export interface ExecutionRuntime {
  docker_image: string
  spark_version: string
  spark_master: string
  docker_cpus: number
  docker_memory: string
  driver_memory: string
  timeout_seconds: number
  container_name: string
  container_id: string | null
}
export interface ExecutionSummary {
  input_count: number
  accepted_count: number
  rejected_count: number
}
export interface ExecutionOutputFile {
  key: string
  size_bytes: number
  checksum: string
  content_type: string
}
export interface ExecutionOutputs {
  accepted: ExecutionOutputFile
  rejected: ExecutionOutputFile
  summary: ExecutionOutputFile
}
export interface ExecutionFailure {
  stage: ActiveExecutionStatus
  code: string
  message: string
  exit_code: number | null
  occurred_at: string
}
export interface JobExecution {
  execution_id: string
  name: string
  description: string
  artifact: ArtifactReference
  artifact_checksum: string
  source: TransformationArtifact['source']
  target: TransformationArtifact['target']
  mapping: TransformationArtifact['mapping']
  input: ExecutionInput
  runtime: ExecutionRuntime
  status: ExecutionStatus
  cancel_requested: boolean
  summary: ExecutionSummary | null
  outputs: ExecutionOutputs | null
  failure: ExecutionFailure | null
  log_file: ExecutionOutputFile | null
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
}
export interface ExecutionResults {
  execution_id: string
  status: 'SUCCEEDED'
  summary: ExecutionSummary
  outputs: ExecutionOutputs
}
export const isTerminal = (status: ExecutionStatus) => ['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(status)
export const canCancel = (job: JobExecution) => !job.cancel_requested && ['QUEUED', 'PREPARING', 'RUNNING'].includes(job.status)

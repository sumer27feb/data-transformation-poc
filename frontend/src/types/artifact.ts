/** Mirrors the backend TransformationArtifact response; no new persistence model. */
export interface MappingReference {
  mapping_id: string
  version: number
}

export interface TransformationArtifact {
  artifact_id: string
  version: number
  parent_version: number | null
  name: string
  description: string
  source: { source_id: string; version: number }
  target: { target_id: string; version: number }
  mapping: MappingReference
  compiler_version: string
  spark_version: string
  data_type_registry_version: string
  transformation_registry_version: string
  checksum: string
  size_bytes: number
  line_count: number
  node_count: number
  target_field_count: number
  validation_check_count: number
  native_obligation_count: number
  spark_settings: Record<string, string>
  created_at: string
}

export interface TransformationArtifactResult {
  artifact: TransformationArtifact
  created: boolean
}

// Standard JSON Schema keywords used by GenSON. Other keywords are preserved.
export type JSONSchema = boolean | SchemaObject
export interface SchemaObject {
  $schema?: string
  type?: string | string[]
  properties?: Record<string, JSONSchema>
  required?: string[]
  items?: JSONSchema
  anyOf?: JSONSchema[]
  oneOf?: JSONSchema[]
  allOf?: JSONSchema[]
  prefixItems?: JSONSchema[]
  description?: string
  [keyword: string]: unknown
}
export interface SourceFile {
  name: string
  key: string
  size_bytes: number
  last_modified: string
}

// User-entered metadata for the unsaved SourceConfig draft.
export interface SourceConfigDetails {
  name: string
  description: string
}

// POST /api/source-configs accepts an object-valued JSON Schema.
export interface SourceConfigCreate extends SourceConfigDetails {
  schema: SchemaObject
}
export interface SavedSourceConfig extends SourceConfigCreate, SourceConfigSummary {}

// Immutable revisions share the same source_id. Older artifacts may omit these fields.
export interface SourceConfigSummary extends SourceConfigDetails {
  source_id: string
  version: number
  parent_version?: number | null
  change_note?: string
  created_at: string
  updated_at: string
}
export interface SourceConfigVersionCreate extends SourceConfigCreate {
  base_version: number
  change_note: string
}
export interface SourceConfigListResponse {
  count: number
  configs: SourceConfigSummary[]
}
export interface SourceConfigVersionsResponse {
  source_id: string
  latest_version: number
  count: number
  versions: SourceConfigSummary[]
}


// User-entered metadata for the unsaved TargetConfig draft.
export interface TargetConfigDetails {
  name: string
  description: string
}

// POST /api/target-configs accepts an object-valued JSON Schema.
export interface TargetConfigCreate extends TargetConfigDetails {
  schema: SchemaObject
}
export interface SavedTargetConfig extends TargetConfigCreate, TargetConfigSummary {}

// Immutable revisions share the same target_id. Older artifacts may omit these fields.
export interface TargetConfigSummary extends TargetConfigDetails {
  target_id: string
  version: number
  parent_version?: number | null
  change_note?: string
  created_at: string
  updated_at: string
}
export interface TargetConfigVersionCreate extends TargetConfigCreate {
  base_version: number
  change_note: string
}
export interface TargetConfigListResponse {
  count: number
  configs: TargetConfigSummary[]
}
export interface TargetConfigVersionsResponse {
  target_id: string
  latest_version: number
  count: number
  versions: TargetConfigSummary[]
}


export interface TargetTemplate extends TargetConfigCreate { template_id: string }
export type ConfigKind = 'source' | 'target'
export type ConfigSummary = SourceConfigSummary | TargetConfigSummary
export type SavedConfig = SavedSourceConfig | SavedTargetConfig
export const configId = (config: ConfigSummary) => 'target_id' in config ? config.target_id : config.source_id

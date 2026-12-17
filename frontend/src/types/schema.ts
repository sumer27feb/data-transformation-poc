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
export interface SavedSourceConfig extends SourceConfigCreate {
  source_id: string
  version: number
  created_at: string
  updated_at: string
}

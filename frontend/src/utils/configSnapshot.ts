import type { JSONSchema, SourceConfigDetails, SavedSourceConfig } from '../types/schema'

// Compare JSON values independently of property insertion order. Array ordering is preserved.
function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical)
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).sort(([a],[b])=>a<b?-1:a>b?1:0).map(([key,v])=>[key,canonical(v)]))
  }
  return value
}
export function configSnapshot(details: SourceConfigDetails, schema: JSONSchema | null): string {
  return JSON.stringify(canonical({name:details.name.trim(),description:details.description,schema}))
}
export function savedSnapshot(config: SavedSourceConfig): string { return configSnapshot(config,config.schema) }
export function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'}).format(new Date(value))
}

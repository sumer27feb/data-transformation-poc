export type MappingBinding =
  | {kind:'source'|'node'; ref:string; metadata:Record<string,unknown>}
  | {kind:'literal'; value:unknown; metadata:Record<string,unknown>}

export interface MappingNode {
  id:string
  operation:string
  version:number
  bindings:Record<string,MappingBinding[]>
  parameters:Record<string,unknown>
  null_policy:string
  error_policy:string
  target:string|null
}
export interface MappingConfigCreate {
  name:string
  description:string
  source:{source_id:string; version:number}
  target:{target_id:string; version:number}
  data_type_registry_version:string
  transformation_registry_version:string
  nodes:MappingNode[]
}
export interface MappingConfigVersionCreate extends MappingConfigCreate {
  base_version:number
  change_note:string
}
export interface SavedMappingConfig extends MappingConfigCreate {
  mapping_id:string
  version:number
  parent_version:number|null
  change_note:string
  created_at:string
  updated_at:string
}
export interface MappingSummary extends Omit<SavedMappingConfig,'nodes'> {
  node_count:number
}
export interface MappingHistory {
  mapping_id:string
  latest_version:number
  count:number
  versions:MappingSummary[]
}

import type { MappingConfigCreate, MappingConfigVersionCreate, SavedMappingConfig, MappingSummary, MappingHistory } from '../types/mapping'
import {ApiError} from './sourceApi'

const root='/api/mapping-configs'
const url=(id:string)=>root+'/'+encodeURIComponent(id)
async function request<T>(path:string, options?:RequestInit):Promise<T>{
  const response=await fetch(path,options)
  const body=await response.json().catch(()=>null)
  if(!response.ok){
    const detail=body?.detail
    const validation=Array.isArray(detail)?detail.map((issue:{loc?:unknown[],msg?:string})=>`${issue.loc?.slice(1).join('.')||'Request'}: ${issue.msg||'Invalid value'}`).join('; '):''
    throw new ApiError(typeof detail==='string'?detail:typeof detail?.message==='string'?detail.message:validation||`Request failed (${response.status}). Check backend connectivity.`,response.status)
  }
  if(body===null)throw new Error('Unexpected API response. Refresh saved mappings before retrying a save.')
  return body as T
}
const post=(payload:unknown):RequestInit=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
const validVersion=(v:number)=>Number.isInteger(v)&&v>=1
function validSummary(v:MappingSummary|SavedMappingConfig){
  return !!v&&typeof v.mapping_id==='string'&&validVersion(v.version)&&typeof v.name==='string'&&typeof v.description==='string'&&typeof v.source?.source_id==='string'&&validVersion(v.source.version)&&typeof v.target?.target_id==='string'&&validVersion(v.target.version)&&typeof v.transformation_registry_version==='string'&&typeof v.data_type_registry_version==='string'
}
function assertConfig(v:SavedMappingConfig){
  if(!validSummary(v)||!Array.isArray(v.nodes)||!v.nodes.length||!v.nodes.every(n=>typeof n.id==='string'&&typeof n.operation==='string'&&validVersion(n.version)&&n.bindings&&Object.values(n.bindings).every(Array.isArray)))throw new Error('Unexpected MappingConfig response; refresh saved mappings before retrying.')
  return v
}
export async function listMappingConfigs(signal?:AbortSignal){
  const data=await request<{configs:MappingSummary[],count:number}>(root,{signal})
  if(!Array.isArray(data.configs)||data.count!==data.configs.length||!data.configs.every(validSummary))throw new Error('Unexpected saved mapping list.')
  return data.configs
}
export async function listMappingVersions(id:string,signal?:AbortSignal){
  const data=await request<MappingHistory>(url(id)+'/versions',{signal})
  if(data.mapping_id!==id||!Array.isArray(data.versions)||!data.versions.length||data.count!==data.versions.length||!data.versions.every(v=>validSummary(v)&&v.mapping_id===id)||data.latest_version!==Math.max(...data.versions.map(v=>v.version)))throw new Error('Unexpected mapping history.')
  return {...data,versions:[...data.versions].sort((a,b)=>b.version-a.version)}
}
export async function getMappingConfig(id:string,version:number){
  const v=assertConfig(await request<SavedMappingConfig>(url(id)+'?version='+version))
  if(v.mapping_id!==id||v.version!==version)throw new Error('Backend returned a different mapping or version.')
  return v
}
export async function createMappingConfig(data:MappingConfigCreate){
  const v=assertConfig(await request<SavedMappingConfig>(root,post(data)))
  if(v.version!==1)throw new Error('Unexpected initial revision; refresh saved mappings.')
  return v
}
export async function createMappingVersion(id:string,data:MappingConfigVersionCreate){
  const v=assertConfig(await request<SavedMappingConfig>(url(id)+'/versions',post(data)))
  if(v.mapping_id!==id||![data.base_version,data.base_version+1].includes(v.version))throw new Error('Unexpected saved revision; refresh saved mappings.')
  return v
}


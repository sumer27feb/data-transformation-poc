import type { JSONSchema, SavedConfig } from '../../types/schema'
import {configId} from '../../types/schema'
import type { MappingBinding, MappingConfigCreate, SavedMappingConfig } from '../../types/mapping'
import type { DraftNode, Registry } from './registry'

const child=(parent:string,name:string)=>parent+'/properties/'+name.replace(/~/g,'~0').replace(/\//g,'~1')
const unsupported=['$ref','allOf','anyOf','oneOf','if','dependentRequired','dependentSchemas']
export function targetCoverage(schema:JSONSchema, mapped:Set<string>){
  const missing:string[]=[]
  const issues:string[]=[]
  let total=0, satisfied=0
  const below=(p:string)=>[...mapped].some(x=>x.startsWith(p+'/'))
  function visit(s:JSONSchema,p:string){
    if(mapped.has(p))return
    if(typeof s==='boolean'){issues.push('Unsupported target scope: '+p);return}
    if(unsupported.some(k=>Object.hasOwn(s,k))){issues.push('Unsupported target coverage scope: '+p+' (map the entire object where possible)');return}
    const props=s.properties??{}
    const required=new Set(s.required??[])
    for(const name of required){
      const q=child(p,name)
      const sub=Object.hasOwn(props,name)?props[name]:undefined
      total++
      if(mapped.has(q)){satisfied++;continue}
      if(sub&&typeof sub==='object'&&sub.properties&&below(q)){
        const count=missing.length+issues.length
        visit(sub,q)
        if(missing.length+issues.length===count)satisfied++
      }else missing.push(q)
    }
    for(const [name,sub] of Object.entries(props)){
      if(!required.has(name)&&below(child(p,name)))visit(sub,child(p,name))
    }
  }
  visit(schema,'#')
  return {missing,issues,total,satisfied}
}
export function orphanNodes(nodes:DraftNode[]){
  const consumed=new Set(nodes.flatMap(n=>Object.values(n.bindings).flat().filter(b=>b.kind==='node').map(b=>b.ref)))
  return nodes.filter(n=>!n.target&&!consumed.has(n.id))
}
export function assertFinite(value:unknown){
  if(typeof value==='number'&&!Number.isFinite(value))throw new Error('Non-finite number is not valid JSON.')
  if(value&&typeof value==='object')Object.values(value).forEach(assertFinite)
}
export function serializeMapping(name:string,description:string,source:SavedConfig,target:SavedConfig,registry:Registry,nodes:DraftNode[]):MappingConfigCreate{
  const data:MappingConfigCreate={
    name:name.trim(),description,
    source:{source_id:configId(source),version:source.version},
    target:{target_id:configId(target),version:target.version},
    data_type_registry_version:registry.metadata.data_type_registry_version,
    transformation_registry_version:registry.metadata.version,
    nodes:nodes.map(n=>({
      id:n.id,operation:n.operation,version:n.version,
      bindings:Object.fromEntries(Object.entries(n.bindings).map(([port,bs])=>[port,bs.map((b):MappingBinding=>{
        if(b.kind==='unset')throw new Error('Unbound input in '+n.id)
        return b.kind==='literal'?{kind:'literal',value:JSON.parse(b.literal),metadata:b.metadata}:{kind:b.kind,ref:b.ref,metadata:b.metadata}
      })])),
      parameters:n.parameters,null_policy:n.nullPolicy,error_policy:n.errorPolicy,target:n.target||null
    }))
  }
  assertFinite(data)
  return data
}
export function deserializeMapping(config:SavedMappingConfig,registry:Registry):DraftNode[]{
  if(config.transformation_registry_version!==registry.metadata.version||config.data_type_registry_version!==registry.metadata.data_type_registry_version)throw new Error('This mapping uses a different registry version; load the matching registry before editing.')
  return config.nodes.map(n=>{
    const t=registry.transformations.find(t=>t.id===n.operation&&t.version===n.version&&t.enabled)
    if(!t)throw new Error('Unavailable transformation: '+n.operation+'@'+n.version)
    const bindings=Object.fromEntries(t.inputs.map(p=>[p.id,[]])) as DraftNode['bindings']
    for(const [p,bs] of Object.entries(n.bindings)){
      if(!Object.hasOwn(bindings,p))throw new Error('Unknown saved input port: '+p)
      bindings[p]=bs.map(b=>b.kind==='literal'?{kind:'literal',literal:JSON.stringify(b.value),ref:'',metadata:b.metadata??{}}:{kind:b.kind,ref:b.ref,literal:'',metadata:b.metadata??{}})
    }
    return {id:n.id,operation:n.operation,version:n.version,bindings,parameters:n.parameters,nullPolicy:n.null_policy,errorPolicy:n.error_policy,target:n.target??''}
  })
}

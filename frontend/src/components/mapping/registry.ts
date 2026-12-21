// View-specific types only. The registry file is the source of truth.
import type { JSONSchema } from '../../types/schema'
import type { FieldView } from '../../utils/schema'
import { schemaTypes } from '../../utils/schema'

export type Descriptor = {type:string, parameters?:Record<string, unknown>, nullable?:boolean}
export type ParameterSchema = {type?:string|string[], $ref?:string, enum?:unknown[], default?:unknown, properties?:Record<string,ParameterSchema>, required?:string[], items?:ParameterSchema, minLength?:number, minItems?:number, minimum?:number, maximum?:number, additionalProperties?:boolean, description?:string}
export type Port = {id:string,label:string,accepted_types:string[],min_occurrences:number,max_occurrences:number|null,ordered:boolean,allow_literal:boolean,binding_metadata?:ParameterSchema}
export type Output = {id:string,label:string,type_resolution:Record<string,unknown>}
export type Transformation = {id:string,name:string,description:string,category:string,version:number,enabled:boolean,inputs:Port[],outputs:Output[],parameters:ParameterSchema, constraints:Record<string,unknown>[],behavior:{supported_null_policies:string[],default_null_policy:string,supported_error_policies:string[],default_error_policy:string,execution_scope:string},execution:{pyspark:{handler_id:string,functions:string[],implementation_status:string}},presentation?:{example?:unknown}}
export type Registry = {metadata:{name:string,version:string,data_type_registry_version:string,status:string,spark_baseline_version:string},$defs:Record<string,ParameterSchema>,categories:{id:string,name:string}[],transformations:Transformation[]}
// Local editor state, not a committed MappingConfig/API model.
export type Binding = {kind:'source'|'node'|'literal'|'unset',ref:string,literal:string,metadata:Record<string,unknown>}
export type DraftNode = {id:string,operation:string,version:number,bindings:Record<string,Binding[]>,parameters:Record<string,unknown>,nullPolicy:string,errorPolicy:string,target:string}
export type TypeInfo={type:string,element?:TypeInfo,fields?:Record<string,TypeInfo>}
export const unknownType:TypeInfo={type:'unknown'}
export const blankBinding=():Binding=>({kind:'unset',ref:'',literal:'',metadata:{}})
export const numeric=['integer','long','float','double','decimal','number']
export function accepted(t:TypeInfo, types:string[]) {
  if(types.includes('any')||t.type==='unknown'||t.type==='combined'||t.type==='null')return true
  return types.includes(t.type)||types.includes('numeric')&&numeric.includes(t.type)||
    types.includes('temporal')&&['date','timestamp'].includes(t.type)||
    types.includes('scalar')&&!['array','object','map'].includes(t.type)||
    types.includes('orderable_scalar')&&![ 'array','object','map'].includes(t.type)||
    types.includes('complex')&&['array','object','map'].includes(t.type)
}
export function schemaType(s:JSONSchema):TypeInfo {
  if(typeof s==='boolean')return unknownType
  const types=schemaTypes(s).filter(t=>t!=='null')
  if(types.length!==1)return {type:types.length>1?'combined':types.length===0&&schemaTypes(s).includes('null')?'null':'unknown'}
  const type=types[0]
  if(type==='string'&&s.format==='date')return {type:'date'}
  if(type==='string'&&s.format==='date-time')return {type:'timestamp'}
  if(type==='array')return {type,element:s.items===undefined?unknownType:schemaType(s.items)}
  if(type==='object')return {type,fields:Object.fromEntries(Object.entries(s.properties??{}).map(([k,v])=>[k,schemaType(v)]))}
  return {type}
}
export function labelType(t:TypeInfo):string{return t.type==='array'?('array<'+labelType(t.element??unknownType)+'>'):t.type}
export function descriptorType(v:unknown):TypeInfo {
  if(!v||typeof v!=='object'||!('type' in v)||typeof v.type!=='string')return unknownType
  const d=v as Descriptor, p=d.parameters??{}
  return {type:d.type, ...(d.type==='array'?{element:descriptorType(p.element_type)}:{})}
}
export function literalType(v:unknown):TypeInfo {
  if(v===null)return {type:'null'}
  if(Array.isArray(v))return {type:'array',element:common(v.map(literalType))}
  if(typeof v==='object')return {type:'object',fields:Object.fromEntries(Object.entries(v as Record<string,unknown>).map(([k,x])=>[k,literalType(x)]))}
  return {type:typeof v==='number'?(Number.isInteger(v)?'integer':'number'):typeof v}
}
function common(types:TypeInfo[]):TypeInfo {
  const t=types.filter(x=>x.type!=='null')
  if(!t.length||t.some(x=>['unknown','combined'].includes(x.type)))return unknownType
  if(t.every(x=>x.type===t[0].type))return t[0].type==='array'?{type:'array',element:common(t.map(x=>x.element??unknownType))}:t[0]
  if(t.every(x=>numeric.includes(x.type)))return {type:'number'}
  return {type:'combined'}
}
export function fieldSelectable(f:FieldView) {
  // Array-item and union variants are schema contexts, not independent record values.
  return f.pointer.length>0&&f.pointer.every((part,i)=>i%2===0?part==='properties':true)
}
export function resolveParam(reg:Registry,s:ParameterSchema):ParameterSchema {
  return s.$ref?.startsWith('#/$defs/')?reg.$defs[s.$ref.slice(8)]??s:s
}
export function validateParam(reg:Registry,s:ParameterSchema,value:unknown,path:string):string[] {
  if(value===undefined)return []
  s=resolveParam(reg,s)
  const errors:string[]=[]
  const actual=value===null?'null':Array.isArray(value)?'array':typeof value
  const choices=Array.isArray(s.type)?s.type:s.type?[s.type]:[]
  if(choices.length&&!choices.some(t=>t===actual||t==='integer'&&actual==='number'&&Number.isInteger(value)))return [path+': expected '+choices.join(' or ')]
  if(s.enum&&!s.enum.some(x=>JSON.stringify(x)===JSON.stringify(value)))errors.push(path+': choose an allowed value')
  if(typeof value==='number'&&(!Number.isFinite(value)||s.minimum!==undefined&&value<s.minimum||s.maximum!==undefined&&value>s.maximum))errors.push(path+': number out of range')
  if(typeof value==='string'&&s.minLength!==undefined&&value.length<s.minLength)errors.push(path+': too short')
  if(Array.isArray(value)){
    if(s.minItems!==undefined&&value.length<s.minItems)errors.push(path+': requires '+s.minItems+' items')
    if(s.items)value.forEach((v,i)=>errors.push(...validateParam(reg,s.items!,v,path+'['+i+']')))
  }else if(value&&typeof value==='object'){
    const obj=value as Record<string,unknown>
    for(const k of s.required??[])if(!Object.hasOwn(obj,k))errors.push(path+'.'+k+': required')
    for(const [k,v] of Object.entries(obj)){
      if(s.properties?.[k])errors.push(...validateParam(reg,s.properties[k],v,path+'.'+k))
      else if(s.additionalProperties===false)errors.push(path+'.'+k+': unexpected property')
    }
  }
  return errors
}
export function initialNode(t:Transformation,id:string,sourceRefs:string[],target:string):DraftNode {
  let next=0
  return {id,operation:t.id,version:t.version,bindings:Object.fromEntries(t.inputs.map(p=>{
    const count=p.max_occurrences===null?Math.max(p.min_occurrences,sourceRefs.length-next):p.min_occurrences
    return [p.id,Array.from({length:count},()=>{const ref=sourceRefs[next++];return ref?{...blankBinding(),kind:'source',ref}:blankBinding()})]
  })),parameters:Object.fromEntries(Object.entries(t.parameters.properties??{}).filter(([,s])=>Object.hasOwn(s,'default')).map(([k,s])=>[k,structuredClone(s.default)])),nullPolicy:t.behavior.default_null_policy,errorPolicy:t.behavior.default_error_policy,target}
}
export function bindingType(b:Binding,fields:FieldView[],types:Map<string,TypeInfo>):TypeInfo{
  if(b.kind==='source'){const f=fields.find(x=>x.id===b.ref);return f?schemaType(f.schema):unknownType}
  if(b.kind==='node')return types.get(b.ref)??unknownType
  if(b.kind==='literal'){try{return literalType(JSON.parse(b.literal))}catch{return unknownType}}
  return unknownType
}
export function outputType(t:Transformation,n:DraftNode,fields:FieldView[],types:Map<string,TypeInfo>):TypeInfo {
  const r=t.outputs[0]?.type_resolution??{}, byPort=(p:unknown)=>(n.bindings[String(p)]??[]).map(b=>bindingType(b,fields,types))
  const all=(ports:unknown)=>Array.isArray(ports)?ports.flatMap(byPort):[]
  switch(r.strategy){
    case 'fixed':return {type:String(r.type)}
    case 'same_as_input':return byPort(r.input)[0]??unknownType
    case 'from_parameter':case 'from_schema':return descriptorType(n.parameters[String(r.parameter)])
    case 'common_type':return common(all(r.inputs))
    case 'numeric_result':return {type:'number'}
    case 'element_type':return byPort(r.input)[0]?.element??unknownType
    case 'construct_type':{
      if(r.type==='array')return {type:'array',element:r.element_type?{type:String(r.element_type)}:common(all((r.element_resolution as Record<string,unknown>|undefined)?.inputs))}
      if(r.type==='object')return {type:'object',fields:Object.fromEntries((n.bindings[String(r.input)]??[]).filter(b=>typeof b.metadata.field_name==='string').map(b=>[String(b.metadata.field_name),bindingType(b,fields,types)]))}
      if(r.type==='map')return {type:'map',element:common(all((r.value_resolution as Record<string,unknown>|undefined)?.inputs))}
      return {type:String(r.type)}
    }
    case 'field_type':{
      let v=byPort(r.input)[0]??unknownType
      const path=n.parameters[String(r.parameter)]
      if(!Array.isArray(path))return unknownType
      for(const k of path)v=v.fields?.[String(k)]??unknownType
      return v
    }
    default:return unknownType
  }
}
export function targetCompatible(out:TypeInfo,target:TypeInfo):boolean {
  if(['unknown','combined','null'].includes(out.type)||['unknown','combined'].includes(target.type))return true
  if(out.type===target.type)return out.type!=='array'||targetCompatible(out.element??unknownType,target.element??unknownType)
  if(target.type==='number'&&numeric.includes(out.type))return true
  if(out.type==='number'&&numeric.includes(target.type))return true // exact Spark numeric type deferred
  if(target.type==='string'&&['date','timestamp'].includes(out.type))return true // JSON serializes temporal values
  return false
}
export async function loadRegistry(signal?:AbortSignal):Promise<Registry> {
  const url=import.meta.env.VITE_TRANSFORMATION_REGISTRY_URL||import.meta.env.BASE_URL+'registry/transformation_registry.json'
  const response=await fetch(url,{signal})
  if(!response.ok)throw new Error('Registry request failed ('+response.status+').')
  const r=await response.json() as Registry
  if(!r?.metadata?.version||!r.metadata.data_type_registry_version||!r.$defs||!Array.isArray(r.categories)||!Array.isArray(r.transformations)||!r.transformations.every(t=>t.id&&t.version&&Array.isArray(t.inputs)&&Array.isArray(t.outputs)&&t.parameters&&t.behavior&&t.execution?.pyspark))throw new Error('Incompatible transformation registry response.')
  if(new Set(r.transformations.map(t=>t.id+'@'+t.version)).size!==r.transformations.length)throw new Error('Duplicate registry entries.')
  return r
}


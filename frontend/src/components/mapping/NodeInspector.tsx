import { useState } from 'react'
import { Plus, Trash2, ArrowUp, ArrowDown, ArrowRight, Settings2 } from 'lucide-react'
import type { FieldView } from '../../utils/schema'
import type { Binding,DraftNode,Registry,Transformation,ParameterSchema,TypeInfo } from './registry'
import { accepted,blankBinding,labelType,schemaType,fieldSelectable,resolveParam } from './registry'

const title=(s:string)=>s.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase())
function JsonValue({value,onChange,label}:{value:unknown,onChange:(v:unknown)=>void,label:string}){
  const [raw,setRaw]=useState(()=>value===undefined?'':JSON.stringify(value,null,2))
  const [bad,setBad]=useState(false)
  return <><textarea aria-label={label} className="map-json-input" rows={3} value={raw} placeholder='Enter JSON, e.g. "text" or [1, 2]' onChange={e=>{const s=e.target.value;setRaw(s);if(!s.trim()){setBad(false);onChange(undefined);return}try{onChange(JSON.parse(s));setBad(false)}catch{setBad(true);onChange(Number.NaN)}}}/>{bad&&<small className="map-error">Invalid JSON.</small>}</>
}
function Parameter({name,schema,value,change,registry,required}: {name:string,schema:ParameterSchema,value:unknown,change:(v:unknown)=>void,registry:Registry,required:boolean}){
  const s=resolveParam(registry,schema)
  const label=title(name)
  const refType=schema.$ref==='#/$defs/logical_type_descriptor'
  const descriptor=value&&typeof value==='object'?value as {type?:string,parameters?:unknown,nullable?:boolean}:{}
  const descriptorOptions=registry.$defs.logical_type_descriptor?.properties?.type?.enum??[]
  const options=s.enum
  return <label className="map-param"><span>{label}{required?' *':''}</span>
    {refType?<><select aria-label={label} value={descriptor.type??''} onChange={e=>change(e.target.value?{type:e.target.value}:undefined)}><option value="">Select type…</option>{descriptorOptions.map(t=><option key={String(t)}>{String(t)}</option>)}</select>
      {descriptor.type&&['decimal','array','map','object'].includes(descriptor.type)&&<><small>Type parameters (JSON, optional; descriptor checked before persistence)</small><JsonValue key={descriptor.type} label={label+' parameters'} value={descriptor.parameters} onChange={v=>change(v===undefined?{type:descriptor.type}:{type:descriptor.type,parameters:v})}/></>}
    </>:options?<select aria-label={label} value={value===undefined?'':JSON.stringify(value)} onChange={e=>change(e.target.value===''?undefined:JSON.parse(e.target.value))}><option value="">Select…</option>{options.map(v=><option key={JSON.stringify(v)} value={JSON.stringify(v)}>{String(v)}</option>)}</select>
      :s.type==='boolean'?<select aria-label={label} value={value===undefined?'':String(value)} onChange={e=>change(e.target.value===''?undefined:e.target.value==='true')}><option value="">Not set</option><option value="true">True</option><option value="false">False</option></select>
      :s.type==='string'?<input aria-label={label} value={typeof value==='string'?value:''} placeholder={s.default!==undefined?String(s.default):label} onChange={e=>change(e.target.value)}/>
      :s.type==='integer'||s.type==='number'?<input aria-label={label} type="number" step={s.type==='integer'?1:'any'} min={s.minimum} max={s.maximum} value={typeof value==='number'?value:''} onChange={e=>change(e.target.value===''?undefined:Number(e.target.value))}/>
      :<JsonValue label={label} value={value} onChange={change}/>}
  </label>
}

export default function NodeInspector({node,definition,registry,sourceFields,targetFields,previous,types,issues,onChange,onRemove,onChain}:{
  node:DraftNode,definition:Transformation,registry:Registry,sourceFields:FieldView[],targetFields:FieldView[],previous:DraftNode[],types:Map<string,TypeInfo>,issues:string[],onChange:(n:DraftNode)=>void,onRemove:()=>void,onChain:()=>void
}){
  function updateBinding(port:string,index:number,b:Binding){const rows=[...node.bindings[port]];rows[index]=b;onChange({...node,bindings:{...node.bindings,[port]:rows}})}
  function reorder(port:string,i:number,j:number){const rows=[...node.bindings[port]];[rows[i],rows[j]]=[rows[j],rows[i]];onChange({...node,bindings:{...node.bindings,[port]:rows}})}
  function setParam(k:string,v:unknown){const p={...node.parameters};if(v===undefined)delete p[k];else p[k]=v;onChange({...node,parameters:p})}
  return <section className="map-inspector">
    <header className="map-inspector-head"><div><small>Configure transformation</small><h3><Settings2 size={17}/>{definition.name}</h3></div><button className="icon-button map-danger" aria-label="Delete transformation" title="Delete transformation" onClick={onRemove}><Trash2 size={17}/></button></header>
    <p className="map-description">{definition.description}</p>
    <h4>Inputs <span>Ordered, named ports</span></h4>
    {!definition.inputs.length&&<p className="muted map-description">No input fields required.</p>}
    {definition.inputs.map(port=><div className="map-input-group" key={port.id}><div className="map-port-heading"><strong>{port.label}</strong><small>{port.accepted_types.join(' / ')} · {port.min_occurrences}–{port.max_occurrences??'∞'}</small></div>
      {(node.bindings[port.id]??[]).map((b,i)=><div className="map-binding" key={i}>
        <div className="map-binding-line">
          <select aria-label={port.label+' input '+(i+1)+' kind'} value={b.kind} onChange={e=>updateBinding(port.id,i,{...blankBinding(),kind:e.target.value as Binding['kind'],metadata:b.metadata})}>
            <option value="unset">Choose input…</option><option value="source">Source field</option><option value="node">Node output</option>{port.allow_literal&&<option value="literal">Literal value</option>}
          </select>
          {b.kind==='source'&&<select aria-label={port.label+' source '+(i+1)} value={b.ref} onChange={e=>updateBinding(port.id,i,{...b,ref:e.target.value})}><option value="">Select field…</option>{sourceFields.filter(f=>fieldSelectable(f)&&(accepted(schemaType(f.schema),port.accepted_types)||f.id===b.ref)).map(f=><option key={f.id} value={f.id}>{f.path} ({labelType(schemaType(f.schema))})</option>)}</select>}
          {b.kind==='node'&&<select aria-label={port.label+' node '+(i+1)} value={b.ref} onChange={e=>updateBinding(port.id,i,{...b,ref:e.target.value})}><option value="">Select earlier output…</option>{previous.filter(n=>accepted(types.get(n.id)??{type:'unknown'},port.accepted_types)||n.id===b.ref).map(n=><option key={n.id} value={n.id}>{registry.transformations.find(t=>t.id===n.operation&&t.version===n.version)?.name} · #{previous.indexOf(n)+1} ({labelType(types.get(n.id)??{type:'unknown'})})</option>)}</select>}
          {b.kind==='literal'&&<input aria-label={port.label+' literal '+(i+1)} value={b.literal} onChange={e=>updateBinding(port.id,i,{...b,literal:e.target.value})} placeholder='JSON literal, e.g. "text" or 0'/>}
          {port.ordered&&node.bindings[port.id].length>1&&<><button className="icon-button" title="Move up" aria-label={'Move '+port.label+' '+(i+1)+' up'} disabled={i===0} onClick={()=>reorder(port.id,i,i-1)}><ArrowUp size={13}/></button><button className="icon-button" title="Move down" aria-label={'Move '+port.label+' '+(i+1)+' down'} disabled={i===node.bindings[port.id].length-1} onClick={()=>reorder(port.id,i,i+1)}><ArrowDown size={13}/></button></>}
          <button className="icon-button" title="Remove input" aria-label={'Remove '+port.label+' '+(i+1)} disabled={node.bindings[port.id].length<=port.min_occurrences} onClick={()=>onChange({...node,bindings:{...node.bindings,[port.id]:node.bindings[port.id].filter((_,j)=>i!==j)}})}><Trash2 size={13}/></button>
        </div>
        {Object.entries(port.binding_metadata?.properties??{}).map(([k,s])=><Parameter key={k} registry={registry} name={k} schema={s} value={b.metadata[k]} required={port.binding_metadata?.required?.includes(k)??false} change={v=>{const metadata={...b.metadata};if(v===undefined)delete metadata[k];else metadata[k]=v;updateBinding(port.id,i,{...b,metadata})}}/>)}
      </div>)}
      <button className="text-button" disabled={port.max_occurrences!==null&&node.bindings[port.id].length>=port.max_occurrences} onClick={()=>onChange({...node,bindings:{...node.bindings,[port.id]:[...node.bindings[port.id],blankBinding()]}})}><Plus size={14}/> Add input</button>
    </div>)}
    {!!Object.keys(definition.parameters.properties??{}).length&&<><h4>Parameters</h4><div className="map-params">{Object.entries(definition.parameters.properties??{}).map(([k,s])=><Parameter key={k} name={k} schema={s} value={node.parameters[k]} change={v=>setParam(k,v)} registry={registry} required={definition.parameters.required?.includes(k)??false}/>)}</div></>}
    <h4>Behavior</h4><div className="map-params two"><label className="map-param">Null policy<select value={node.nullPolicy} onChange={e=>onChange({...node,nullPolicy:e.target.value})}>{definition.behavior.supported_null_policies.map(v=><option key={v}>{v}</option>)}</select></label><label className="map-param">Error policy<select value={node.errorPolicy} onChange={e=>onChange({...node,errorPolicy:e.target.value})}>{definition.behavior.supported_error_policies.map(v=><option key={v}>{v}</option>)}</select></label></div>
    <h4>Output <span>{labelType(types.get(node.id)??{type:'unknown'})}</span></h4>
    <label className="map-param">Target field<select aria-label="Output target field" value={node.target} onChange={e=>onChange({...node,target:e.target.value})}><option value="">Intermediate result (no target)</option>{targetFields.filter(fieldSelectable).map(f=><option value={f.id} key={f.id}>{f.path} ({labelType(schemaType(f.schema))}){f.required?' · required':''}</option>)}</select></label>
    <button className="button outline compact map-chain" onClick={onChain}><ArrowRight size={15}/> Chain another transformation</button>
    {issues.length>0?<div className="map-issues" role="status">{issues.map((msg,i)=><div key={i}>{msg}</div>)}</div>:<p className="map-ok">Inputs and parameters configured.</p>}
    <details className="map-example"><summary>Registry details and example</summary><small>PySpark: {definition.execution.pyspark.functions.join(', ')} · {definition.execution.pyspark.implementation_status}</small><pre>{JSON.stringify(definition.presentation?.example??{},null,2)}</pre></details>
  </section>
}


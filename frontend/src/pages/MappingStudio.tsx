import { useEffect,useMemo,useState } from 'react'
import { ArrowRight, ArrowLeftRight, Workflow, Plus, Search, Code, Check, AlertCircle, X, Link2, RotateCcw } from 'lucide-react'
import { configId } from '../types/schema'
import type { SavedConfig } from '../types/schema'
import { buildTree,flattenTree } from '../utils/schema'
import type { FieldView } from '../utils/schema'
import { ConfigPicker,MappingFields } from '../components/mapping/MappingFields'
import NodeInspector from '../components/mapping/NodeInspector'
import { accepted,bindingType,fieldSelectable,initialNode,labelType,loadRegistry,outputType,schemaType,targetCompatible,unknownType,validateParam } from '../components/mapping/registry'
import type { DraftNode,Registry,Transformation,TypeInfo } from '../components/mapping/registry'
import '../styles/mapping.css'
import MappingPersistence from '../components/mapping/MappingPersistence'
import {targetCoverage,orphanNodes,serializeMapping,deserializeMapping,assertFinite} from '../components/mapping/persistence'
import {createMappingConfig,createMappingVersion,getMappingConfig} from '../services/mappingApi'
import {getSourceConfig} from '../services/sourceApi'
import {getTargetConfig} from '../services/targetApi'
import type {SavedMappingConfig} from '../types/mapping'

const fields=(config:SavedConfig|null):FieldView[]=>config?flattenTree(buildTree(config.schema)):[]
const message=(e:unknown)=>e instanceof Error?e.message:String(e)
const nextId=()=>globalThis.crypto?.randomUUID?.()??'node-'+Date.now()+'-'+Math.random().toString(36).slice(2)

export default function MappingStudio(){
  const [registry,setRegistry]=useState<Registry|null>(null)
  const [registryError,setRegistryError]=useState('')
  const [registryRefresh,setRegistryRefresh]=useState(0)
  const [source,setSource]=useState<SavedConfig|null>(null)
  const [target,setTarget]=useState<SavedConfig|null>(null)
  const [sourceSelection,setSourceSelection]=useState<string[]>([])
  const [targetSelection,setTargetSelection]=useState('')
  const [nodes,setNodes]=useState<DraftNode[]>([])
  const [selected,setSelected]=useState('')
  const [search,setSearch]=useState('')
  const [contextual,setContextual]=useState(true)
  const [operation,setOperation]=useState('basic.direct@1')
  const [chain,setChain]=useState('')
  const [notice,setNotice]=useState('')
  const [showJson,setShowJson]=useState(false)
  const [saved,setSaved]=useState<SavedMappingConfig|null>(null)
  const [name,setName]=useState('')
  const [description,setDescription]=useState('')
  const [changeNote,setChangeNote]=useState('')
  const [busy,setBusy]=useState(false)
  const [refresh,setRefresh]=useState(0)
  const [saveError,setSaveError]=useState('')
  const [success,setSuccess]=useState('')
  const [baseline,setBaseline]=useState('')
  const fingerprint=JSON.stringify({name,description,source:source&&[configId(source),source.version],target:target&&[configId(target),target.version],nodes})
  const dirty=saved?fingerprint!==baseline||!!changeNote:!!(name||description||nodes.length)
  useEffect(()=>{
    if(!dirty)return
    const handler=(event:BeforeUnloadEvent)=>{event.preventDefault();event.returnValue=''}
    window.addEventListener('beforeunload',handler)
    return ()=>window.removeEventListener('beforeunload',handler)
  },[dirty])
  useEffect(()=>{
    const ctl=new AbortController()
    loadRegistry(ctl.signal).then(r=>{if(!ctl.signal.aborted){setRegistry(r);setRegistryError('')}}).catch(e=>{if(!ctl.signal.aborted)setRegistryError(message(e))})
    return ()=>ctl.abort()
  },[registryRefresh])
  const sourceFields=useMemo(()=>fields(source),[source])
  const targetFields=useMemo(()=>fields(target),[target])
  const definition=(n:DraftNode)=>registry?.transformations.find(t=>t.id===n.operation&&t.version===n.version&&t.enabled)
  const types=new Map<string,TypeInfo>()
  for(const n of nodes){const t=definition(n);types.set(n.id,t?outputType(t,n,sourceFields,types):unknownType)}
  const active=nodes.find(n=>n.id===selected)
  const activeDefinition=active?definition(active):undefined
  const sourcePath=(id:string)=>sourceFields.find(f=>f.id===id)?.path??'Missing source'
  const targetPath=(id:string)=>targetFields.find(f=>f.id===id)?.path??id
  const mappedSource=new Set(nodes.flatMap(n=>Object.values(n.bindings).flat().filter(b=>b.kind==='source'&&b.ref).map(b=>b.ref)))
  const mappedTarget=new Set(nodes.filter(n=>n.target).map(n=>n.target))
  const inputContext=chain?[types.get(chain)??unknownType]:sourceSelection.map(id=>schemaType(sourceFields.find(f=>f.id===id)?.schema??true))
  const targetContext=targetSelection?schemaType(targetFields.find(f=>f.id===targetSelection)?.schema??true):null
  const visible=(registry?.transformations??[]).filter(t=>t.enabled&&(!search||[t.name,t.id,t.category].join(' ').toLowerCase().includes(search.toLowerCase()))&&(!contextual||(
    (!inputContext.length||inputContext.every(x=>t.inputs.some(p=>accepted(x,p.accepted_types))))&&
    (!targetContext||t.outputs[0]?.type_resolution.strategy!=='fixed'||targetCompatible({type:String(t.outputs[0].type_resolution.type)},targetContext))
  )))
  const selectedOperation=visible.find(t=>t.id+'@'+t.version===operation)??visible[0]
  const isReady=!!source&&!!target&&!!registry
  function load(kind:'source'|'target',config:SavedConfig){
    if(busy)return
    const old=kind==='source'?source:target
    if(old&&configId(old)===configId(config)&&old.version===config.version)return
    if(nodes.length&&!window.confirm('Changing a schema clears the current transformation nodes. The saved revision remains unchanged. Continue?'))return
    setNodes([]);setSelected('');setChain('');setSourceSelection([]);setTargetSelection('');setNotice('')
    if(kind==='source')setSource(config);else setTarget(config)
  }
  function add(t:Transformation,src=sourceSelection,tgt=targetSelection,from=chain){
    if(!isReady||busy)return
    // Retain ordered inputs; prefill only accepted types, other slots remain explicit.
    const id=nextId()
    const node=initialNode(t,id,[],tgt)
    const queue=from?[]:[...src]
    for(const p of t.inputs){
      const rows=node.bindings[p.id]
      const limit=p.max_occurrences===null?Math.max(rows.length,queue.length+(from?1:0)):rows.length
      for(let i=0;i<limit;i++){
        const fieldIndex=queue.findIndex(ref=>accepted(schemaType(sourceFields.find(f=>f.id===ref)?.schema??true),p.accepted_types))
        if(from&&accepted(types.get(from)??unknownType,p.accepted_types)){
          if(i>=rows.length)rows.push({kind:'node',ref:from,literal:'',metadata:{}})
          else rows[i]={...rows[i],kind:'node',ref:from}
          from=''
        }else if(fieldIndex>=0){
          const ref=queue.splice(fieldIndex,1)[0]
          const value={kind:'source' as const,ref,literal:'',metadata:{}}
          if(i>=rows.length)rows.push(value);else rows[i]=value
        }
      }
    }
    setNodes(old=>[...old,node]);setSelected(id);setSourceSelection([]);setTargetSelection('');setChain('');setNotice(queue.length?'Some selected source fields did not fit the chosen ports. Review the inputs.':'')
  }
  function direct(s:string,t:string){
    const op=registry?.transformations.find(x=>x.id==='basic.direct'&&x.enabled)
    if(!op||!isReady||!sourceFields.some(f=>f.id===s&&fieldSelectable(f))||!targetFields.some(f=>f.id===t&&fieldSelectable(f)))return
    add(op,[s],t,'')
  }
  function remove(id:string){
    if(nodes.some(n=>Object.values(n.bindings).flat().some(b=>b.kind==='node'&&b.ref===id))&&!window.confirm('This result is used by another node. Remove it and clear those inputs?'))return
    setNodes(old=>old.filter(n=>n.id!==id).map(n=>({...n,bindings:Object.fromEntries(Object.entries(n.bindings).map(([k,v])=>[k,v.map(b=>b.kind==='node'&&b.ref===id?{...b,kind:'unset' as const,ref:''}:b)]))})))
    if(selected===id)setSelected('')
    if(chain===id)setChain('')
  }
  function issues(n:DraftNode):string[]{
    const t=definition(n), result:string[]=[]
    if(!t||!registry)return ['Transformation definition unavailable.']
    if(!t.behavior.supported_null_policies.includes(n.nullPolicy))result.push('Unsupported null policy')
    if(!t.behavior.supported_error_policies.includes(n.errorPolicy))result.push('Unsupported error policy')
    if(Object.keys(n.bindings).some(p=>!t.inputs.some(i=>i.id===p)))result.push('Unknown input port')
    try{assertFinite(n.parameters)}catch(e){result.push(message(e))}
    const earlier=nodes.slice(0,nodes.indexOf(n))
    for(const p of t.inputs){
      const bs=n.bindings[p.id]??[]
      if(bs.length<p.min_occurrences||p.max_occurrences!==null&&bs.length>p.max_occurrences)result.push(p.label+': incorrect input count')
      bs.forEach((b,i)=>{
        const label=p.label+' '+(i+1)
        if(b.kind==='unset'||b.kind!=='literal'&&!b.ref){result.push(label+': select an input');return}
        if(b.kind==='source'&&!sourceFields.some(f=>f.id===b.ref&&fieldSelectable(f)))result.push(label+': source field is unavailable')
        if(b.kind==='node'&&!earlier.some(x=>x.id===b.ref))result.push(label+': must reference an earlier node')
        if(b.kind==='literal'){if(!p.allow_literal)result.push(label+': literal not allowed');try{assertFinite(JSON.parse(b.literal))}catch{result.push(label+': enter valid JSON')}}
        if(!accepted(bindingType(b,sourceFields,types),p.accepted_types))result.push(label+': incompatible input type')
        try{assertFinite(b.metadata)}catch(e){result.push(message(e))}
        if(p.binding_metadata)result.push(...validateParam(registry,p.binding_metadata,b.metadata,label));else if(Object.keys(b.metadata).length)result.push(label+': unexpected metadata')
      })
    }
    result.push(...validateParam(registry,t.parameters,n.parameters,'Parameters'))
    for(const c of t.constraints){
      const rows=n.bindings[String(c.input)]??[]
      if(c.rule==='unique_binding_names'){
        const names=rows.map(b=>b.metadata.field_name).filter(Boolean)
        if(new Set(names).size!==names.length)result.push('Object field names must be unique.')
      }
      if(c.rule==='equal_occurrences'&&Array.isArray(c.inputs)&&new Set(c.inputs.map(p=>(n.bindings[String(p)]??[]).length)).size>1)result.push('Key and value ports must have equal occurrences.')
      if(c.rule==='parameter_type_in'&&Array.isArray(c.types)){
        const v=n.parameters[String(c.parameter)] as {type?:string}|undefined
        if(v?.type&&!c.types.includes(v.type))result.push(String(c.parameter)+': incompatible descriptor type')
      }
      if(c.rule==='array_element_type'&&Array.isArray(c.accepted_types)){
        const element=bindingType(rows[0]??{kind:'unset',ref:'',literal:'',metadata:{}},sourceFields,types).element
        if(element&&!accepted(element,c.accepted_types as string[]))result.push('Array element type is incompatible.')
      }
    }
    if(!n.target&&orphanNodes(nodes).some(x=>x.id===n.id))result.push('Connect this intermediate result to another transformation or a target.')
    if(n.target){
      const f=targetFields.find(f=>f.id===n.target)
      if(!f||!fieldSelectable(f))result.push('Target field is unavailable in this scope.')
      else if(!targetCompatible(types.get(n.id)??unknownType,schemaType(f.schema)))result.push('Output and target field types differ. Add a conversion.')
      if(nodes.filter(x=>x.target===n.target).length>1)result.push('Another node writes to the same target field.')
      if(f&&nodes.some(x=>x.id!==n.id&&x.target&&(f.ancestors.includes(x.target)||targetFields.find(y=>y.id===x.target)?.ancestors.includes(n.target))))result.push('Another node writes to an overlapping parent or child target.')
    }
    return result
  }
  const problemCount=nodes.reduce((sum,n)=>sum+issues(n).length,0)
  const coverage=target?targetCoverage(target.schema,mappedTarget):{missing:[],issues:[],total:0,satisfied:0}
  const blockers:string[]=[]
  if(!isReady||registryError)blockers.push('Load both saved schemas and the transformation registry.')
  if(!name.trim())blockers.push('Enter a mapping name.')
  if(!mappedTarget.size)blockers.push('Assign at least one target field.')
  if(problemCount)blockers.push(problemCount+' transformation issues — select the highlighted nodes to fix them.')
  if(new Set(nodes.map(n=>n.id)).size!==nodes.length)blockers.push('Duplicate transformation IDs.')
  blockers.push(...coverage.issues,...coverage.missing.map(p=>'Required: '+targetPath(p)))
  const canSave=blockers.length===0
  let draftPreview='Complete the mappings to view the API payload.'
  if(isReady&&source&&target&&registry){try{draftPreview=JSON.stringify(serializeMapping(name,description,source,target,registry,nodes),null,2)}catch{/* incomplete editor state */}}
  function reset(){if(!nodes.length||window.confirm('Clear all current transformations? Saved revisions remain unchanged.')){setNodes([]);setSelected('');setSourceSelection([]);setTargetSelection('');setChain('');setNotice('')}}
  function newMapping(){
    if(dirty&&!window.confirm('Discard unsaved changes and start a new mapping?'))return
    setSaved(null);setBaseline('');setName('');setDescription('');setChangeNote('');setNodes([]);setSelected('');setSourceSelection([]);setTargetSelection('');setChain('');setNotice('');setSaveError('');setSuccess('')
  }
  function applySaved(config:SavedMappingConfig,src:SavedConfig,tgt:SavedConfig,restored:DraftNode[]){
    setSource(src);setTarget(tgt);setNodes(restored);setName(config.name);setDescription(config.description);setChangeNote('');setSaved(config)
    setBaseline(JSON.stringify({name:config.name,description:config.description,source:[configId(src),src.version],target:[configId(tgt),tgt.version],nodes:restored}))
    setSelected('');setChain('');setSourceSelection([]);setTargetSelection('');setNotice('')
  }
  async function loadSaved(id:string,version:number){
    if(busy)return
    if(!registry){setSaveError('Wait for the transformation registry to load.');return}
    if(dirty&&!window.confirm('Loading a saved mapping discards unsaved changes. Continue?'))return
    setBusy(true);setSaveError('');setSuccess('')
    try{
      const config=await getMappingConfig(id,version)
      const restored=deserializeMapping(config,registry)
      const [src,tgt]=await Promise.all([getSourceConfig(config.source.source_id,config.source.version),getTargetConfig(config.target.target_id,config.target.version)])
      applySaved(config,src,tgt,restored)
      setSuccess('Loaded '+config.name+' · v'+config.version)
    }catch(e){setSaveError(message(e))}finally{setBusy(false)}
  }
  async function save(asNew=false){
    if(!source||!target||!registry||!canSave||busy)return
    if(asNew&&!window.confirm('Create an independent MappingConfig with a new ID?'))return
    setBusy(true);setSaveError('');setSuccess('')
    try{
      const payload=serializeMapping(name,description,source,target,registry,nodes)
      const result=saved&&!asNew?await createMappingVersion(saved.mapping_id,{...payload,base_version:saved.version,change_note:changeNote}):await createMappingConfig(payload)
      const restored=deserializeMapping(result,registry)
      applySaved(result,source,target,restored)
      setSuccess(saved&&!asNew&&result.version===saved.version?'No changes; existing version retained.':'Saved '+result.name+' · v'+result.version+' to S3.')
      setRefresh(v=>v+1)
    }catch(e){setSaveError(message(e))}finally{setBusy(false)}
  }
  return <div className="mapping-page">
    <div className="map-page-heading"><div className="page-title"><h1>Mapping Studio</h1><p>Connect source fields to your target schema and configure transformation steps.</p></div><div className="map-header-actions"><button className="button outline compact" disabled={!nodes.length} onClick={()=>setShowJson(v=>!v)}><Code size={15}/>{showJson?'Hide JSON':'View JSON'}</button><button className="button outline compact" disabled={!nodes.length||busy} onClick={reset}><RotateCcw size={15}/> Clear</button></div></div>
    <MappingPersistence saved={saved} name={name} description={description} changeNote={changeNote} onName={setName} onDescription={setDescription} onChangeNote={setChangeNote} busy={busy} refresh={refresh} onRefresh={()=>setRefresh(v=>v+1)} onLoad={loadSaved} onSave={()=>save()} onNew={newMapping} onSaveAsNew={()=>save(true)} canSave={canSave} blockers={blockers} coverage={coverage} dirty={dirty}/>
    {saveError&&<div className="error-banner map-persist-feedback" role="alert"><AlertCircle size={18}/><span>{saveError}</span><button className="text-button" onClick={()=>setSaveError('')}>Dismiss</button></div>}
    {success&&<div className="map-ok map-persist-feedback" role="status"><Check size={16}/>{success}</div>}
    <fieldset className="map-workspace" disabled={busy}>
    <div className="map-configs"><ConfigPicker key={source?configId(source)+source.version:"source-empty"} kind="source" loaded={source} onLoad={c=>load('source',c)}/><ConfigPicker key={target?configId(target)+target.version:"target-empty"} kind="target" loaded={target} onLoad={c=>load('target',c)}/></div>
    {registryError?<div className="error-banner"><AlertCircle size={18}/><span>{registryError}</span><button className="text-button" onClick={()=>setRegistryRefresh(v=>v+1)}>Retry registry</button></div>:<div className="map-registry-status"><span>{registry?<><Check size={14}/> Registry v{registry.metadata.version} · {registry.transformations.filter(t=>t.enabled).length} transformations</>:<>Loading transformation registry…</>}</span><span>Configuration only · No data execution</span></div>}
    <div className="map-grid">
      <MappingFields key={'source-'+(source?configId(source)+':'+source.version:'empty')} kind="source" config={source} selected={sourceSelection} mapped={mappedSource} onSelect={id=>{setChain('');setSourceSelection(old=>old.includes(id)?old.filter(x=>x!==id):[...old,id])}}/>
      <section className="panel map-center">
        <div className="panel-heading"><h2><Workflow size={20}/> Transformation canvas</h2><span className="map-count">{nodes.length} nodes</span></div>
        <div className="map-builder">
          <div className="map-selection"><div><small>Inputs</small><div className="map-chips">{chain?<span className="map-chip">Result #{nodes.findIndex(n=>n.id===chain)+1}<button onClick={()=>setChain('')} aria-label="Clear chain input"><X size={13}/></button></span>:sourceSelection.length?sourceSelection.map(s=><span key={s} className="map-chip" title={sourcePath(s)}>{sourcePath(s)}<button onClick={()=>setSourceSelection(old=>old.filter(x=>x!==s))} aria-label={'Remove '+sourcePath(s)}><X size={12}/></button></span>):<span className="muted">Choose source fields</span>}</div></div><ArrowRight size={15}/><div><small>Destination</small><div className="map-chips">{targetSelection?<span className="map-chip target" title={targetPath(targetSelection)}>{targetPath(targetSelection)}<button onClick={()=>setTargetSelection('')} aria-label="Clear target"><X size={12}/></button></span>:<span className="muted">Optional target</span>}</div></div></div>
          <label className="search-field"><Search size={15}/><input aria-label="Search transformations" placeholder="Search transformations…" value={search} onChange={e=>setSearch(e.target.value)} disabled={!registry}/></label>
          <div className="map-add-controls"><select aria-label="Select transformation" value={selectedOperation?selectedOperation.id+'@'+selectedOperation.version:''} onChange={e=>setOperation(e.target.value)} disabled={!registry}><option value="" disabled>{visible.length?'Select transformation':'No matching transformations'}</option>{registry?.categories.map(c=>{const ts=visible.filter(t=>t.category===c.id);return ts.length?<optgroup key={c.id} label={c.name}>{ts.map(t=><option key={t.id+'@'+t.version} value={t.id+'@'+t.version}>{t.name}</option>)}</optgroup>:null})}</select><button className="button primary compact" disabled={!isReady||!selectedOperation} onClick={()=>selectedOperation&&add(selectedOperation)}><Plus size={15}/> Add</button></div>
          <div className="map-builder-footer"><label><input type="checkbox" checked={contextual} onChange={e=>setContextual(e.target.checked)}/> Contextual functions ({visible.length})</label><button className="text-button" disabled={!isReady||sourceSelection.length!==1||!targetSelection} onClick={()=>direct(sourceSelection[0],targetSelection)}><Link2 size={14}/> Direct connect</button></div>
          {notice&&<div className="map-issues">{notice}</div>}
        </div>
        <div className="map-node-list">
          {!nodes.length?<div className="map-empty"><div className="empty-mark"><ArrowLeftRight size={27}/></div><h3>Start your mapping</h3><p>{isReady?'Select source fields and a target, then add a transformation. Drag a source field onto a target for a direct connection.':'Load both saved configuration versions to begin.'}</p></div>:nodes.map((n,i)=>{
            const t=definition(n),errors=issues(n)
            const labels=Object.values(n.bindings).flat().map(b=>b.kind==='source'?sourcePath(b.ref):b.kind==='node'?'Result #'+(nodes.findIndex(x=>x.id===b.ref)+1):b.kind==='literal'?b.literal||'Literal':'Unbound')
            return <button key={n.id} className={'map-node '+(selected===n.id?'map-node-active':'')} onClick={()=>setSelected(n.id)} aria-pressed={selected===n.id}>
              <div className="map-node-top"><strong>#{i+1} · {t?.name??n.operation}</strong>{errors.length?<span className="map-node-badge warn">{errors.length} to review</span>:<span className="map-node-badge">Configured</span>}</div><div className="map-node-flow"><div className="map-node-inputs">{labels.length?labels.map((v,j)=><span key={j} title={v}>{v}</span>):<span>Generated value</span>}</div><ArrowRight size={16}/><span className="map-node-result" title={labelType(types.get(n.id)??unknownType)}>{labelType(types.get(n.id)??unknownType)}</span><ArrowRight size={16}/><span className="map-node-target" title={n.target?targetPath(n.target):'Intermediate result'}>{n.target?targetPath(n.target):'Result #'+(i+1)}</span></div>
            </button>
          })}
        </div>
        {active&&activeDefinition&&registry&&<NodeInspector key={active.id} node={active} definition={activeDefinition} registry={registry} sourceFields={sourceFields} targetFields={targetFields} previous={nodes.slice(0,nodes.indexOf(active))} types={types} issues={issues(active)} onChange={n=>setNodes(old=>old.map(x=>x.id===n.id?n:x))} onRemove={()=>remove(active.id)} onChain={()=>{setChain(active.id);setSourceSelection([]);setTargetSelection('');setSearch('');setNotice('Choose a transformation that consumes this output, then Add.')}}/>}
        <div className="panel-footer"><span>{mappedTarget.size} target fields assigned</span><span>{problemCount?problemCount+' draft issues':'No basic draft issues'}</span></div>
      </section>
      <MappingFields missing={new Set(coverage.missing)} key={'target-'+(target?configId(target)+':'+target.version:'empty')} kind="target" config={target} selected={targetSelection?[targetSelection]:[]} mapped={mappedTarget} onSelect={id=>setTargetSelection(old=>old===id?'':id)} onDrop={direct}/>
    </div>
    </fieldset>
    {showJson&&<section className="panel map-draft"><div className="panel-heading"><h2><Code size={18}/> MappingConfig request JSON</h2><button className="text-button" onClick={()=>setShowJson(false)}><X size={15}/> Close</button></div><p>Canonical create request. Saving a revision also supplies its base version and change note.</p><pre>{draftPreview}</pre></section>}
    <div className="map-bottom-note"><AlertCircle size={14}/> Nested array elements and schema alternatives require explicit construction or future scoped iteration. Backend validates persistence; compiler and runtime validation are still pending.</div>
  </div>
}


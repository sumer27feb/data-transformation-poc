import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, Database, Target, Search, RefreshCw, Check, Circle } from 'lucide-react'
import { listSourceConfigs, listSourceConfigVersions, getSourceConfig } from '../../services/sourceApi'
import { listTargetConfigs, listTargetConfigVersions, getTargetConfig } from '../../services/targetApi'
import type { ConfigKind, ConfigSummary, SavedConfig } from '../../types/schema'
import { configId } from '../../types/schema'
import { buildTree, flattenTree, typeLabel } from '../../utils/schema'
import type { FieldView } from '../../utils/schema'
import { fieldSelectable } from './registry'

export function ConfigPicker({kind,loaded,onLoad}: {kind:ConfigKind,loaded:SavedConfig|null,onLoad:(config:SavedConfig)=>void}) {
  const [configs,setConfigs]=useState<ConfigSummary[]>([])
  const [versions,setVersions]=useState<ConfigSummary[]>([])
  const [id,setId]=useState(()=>loaded?configId(loaded):'')
  const [version,setVersion]=useState(()=>loaded?String(loaded.version):'')
  const [refresh,setRefresh]=useState(0)
  const [busy,setBusy]=useState(false)
  const [loadingVersions,setLoadingVersions]=useState(false)
  const [error,setError]=useState('')
  const [historyError,setHistoryError]=useState('')
  useEffect(()=>{
    const ctl=new AbortController()
    const list=kind==='source'?listSourceConfigs:listTargetConfigs
    list(ctl.signal).then(data=>{if(!ctl.signal.aborted){setConfigs(data);setError('')}}).catch(e=>{if(!ctl.signal.aborted)setError(String(e.message??e))})
    return ()=>ctl.abort()
  },[kind,refresh])
  useEffect(()=>{
    if(!id)return
    const ctl=new AbortController()
    const list=kind==='source'?listSourceConfigVersions:listTargetConfigVersions
    list(id,ctl.signal).then(data=>{if(!ctl.signal.aborted){setVersions(data.versions);setVersion(String(loaded&&configId(loaded)===id?loaded.version:data.latest_version));setLoadingVersions(false)}}).catch(e=>{if(!ctl.signal.aborted){setHistoryError(String(e.message??e));setLoadingVersions(false)}})
    return ()=>ctl.abort()
  },[kind,id,refresh,loaded])
  const choose=(v:string)=>{setId(v);setVersions([]);setVersion('');setHistoryError('');setLoadingVersions(!!v)}
  async function load(){
    if(!id||!version)return
    setBusy(true);setError('')
    try {const fn=kind==='source'?getSourceConfig:getTargetConfig;onLoad(await fn(id,Number(version)))}
    catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  const Icon=kind==='source'?Database:Target
  return <section className="panel map-picker">
    <div className="map-picker-label"><Icon size={16}/><strong>{kind==='source'?'Source':'Target'} configuration</strong><button className="icon-button" title="Refresh configurations" disabled={busy} onClick={()=>{choose('');setRefresh(v=>v+1)}}><RefreshCw size={15}/></button></div>
    <div className="map-picker-controls">
      <select aria-label={kind+' configuration'} value={id} disabled={busy} onChange={e=>choose(e.target.value)}><option value="">Select configuration…</option>{configs.map(c=><option key={configId(c)} value={configId(c)}>{c.name} · v{c.version}</option>)}</select>
      <select aria-label={kind+' version'} value={version} disabled={busy||loadingVersions||!versions.length} onChange={e=>setVersion(e.target.value)}><option value="">{loadingVersions?'Loading…':'Version'}</option>{versions.map(v=><option key={v.version} value={v.version}>v{v.version}</option>)}</select>
      <button className="button outline compact" onClick={load} disabled={busy||!version}>{busy?'Loading…':'Load'}</button>
    </div>
    {loaded?<div className="map-loaded"><Check size={14}/>{loaded.name} · v{loaded.version}</div>:<div className="map-loaded muted">No configuration loaded</div>}
    {(error||historyError)&&<p role="alert" className="map-error">{error||historyError}</p>}
  </section>
}

export function MappingFields({kind,config,selected,mapped,missing,onSelect,onDrop}: {kind:ConfigKind,config:SavedConfig|null,selected:string[],mapped:Set<string>,missing?:Set<string>,onSelect:(id:string)=>void,onDrop?:(sourceId:string,targetId:string)=>void}) {
  const [search,setSearch]=useState('')
  const root=useMemo(()=>config?buildTree(config.schema):null,[config])
  const all=useMemo(()=>root?flattenTree(root):[],[root])
  const [closed,setClosed]=useState<Set<string>>(new Set())
  const q=search.toLowerCase().trim()
  const matches=new Set(all.filter(f=>!q||f.name.toLowerCase().includes(q)||f.path.toLowerCase().includes(q)||typeLabel(f.schema).toLowerCase().includes(q)).flatMap(f=>[f.id,...f.ancestors]))
  const render=(f:FieldView)=>{
    if(!matches.has(f.id))return null
    const canSelect=fieldSelectable(f)
    const covered=mapped.has(f.id)||(kind==='target'&&f.ancestors.some(a=>mapped.has(a)))
    const needsMapping=missing?.has(f.id)??false
    const isOpen=!!q||!closed.has(f.id)
    return <div key={f.id}>
      <div className={'map-field '+(selected.includes(f.id)?'map-field-selected ':'')+(covered?'map-field-mapped ':'')+(needsMapping?'map-field-required-missing':'')} style={{paddingLeft:Math.min(f.depth*12,48)}} onDragOver={e=>{if(kind==='target'&&canSelect&&onDrop)e.preventDefault()}} onDrop={e=>{if(kind==='target'&&canSelect&&onDrop){e.preventDefault();const id=e.dataTransfer.getData('application/x-schemacanvas-field');if(id)onDrop(id,f.id)}}}>
        {f.children.length>0?<button className="map-tree-toggle" title={isOpen?'Collapse':'Expand'} aria-label={(isOpen?'Collapse ':'Expand ')+f.name} onClick={()=>setClosed(old=>{const n=new Set(old);if(n.has(f.id))n.delete(f.id);else n.add(f.id);return n})}>{isOpen?<ChevronDown size={14}/>:<ChevronRight size={14}/>}</button>:<span className="map-tree-toggle"/>}
        <button className="map-field-button" disabled={!canSelect} aria-pressed={selected.includes(f.id)} onClick={()=>onSelect(f.id)} draggable={kind==='source'&&canSelect} onDragStart={e=>{e.dataTransfer.setData('application/x-schemacanvas-field',f.id);e.dataTransfer.effectAllowed='link'}} title={canSelect?f.path:f.path+' · Requires an explicit array or schema context'}>
          {covered?<Check className="map-check" size={12}/>:<Circle size={9} className="map-port"/>}<span className="map-field-name">{f.name}</span>{kind==='target'&&f.required&&<span className="map-required" title="Required property">*</span>}<span className="type-tag">{typeLabel(f.schema)}</span>
        </button>
      </div>
      {isOpen&&f.children.map(render)}
    </div>
  }
  return <section className="panel map-schema">
    <div className="panel-heading"><h2>{kind==='source'?<Database size={18}/>:<Target size={18}/>} {kind==='source'?'Source fields':'Target fields'}</h2><span className="map-count">{all.filter(fieldSelectable).length}</span></div>
    <div className="map-tree-tools"><label className="search-field"><Search size={14}/><input aria-label={'Search '+kind+' fields'} value={search} onChange={e=>setSearch(e.target.value)} placeholder="Find field…"/></label><div className="map-tree-actions"><button className="text-button" onClick={()=>setClosed(new Set())}>Expand all</button><button className="text-button" onClick={()=>setClosed(new Set(all.filter(f=>f.depth>0&&f.children.length).map(f=>f.id)))}>Collapse all</button></div></div>
    <div className="map-tree-scroll">{root?root.children.filter(f=>matches.has(f.id)).length?root.children.map(render):<p className="empty-small">No matching fields.</p>:<p className="empty-small">Load a saved {kind} configuration above.</p>}</div>
    <div className="panel-footer">{kind==='source'?'Select one or more fields':'* Required · select destination'}<span>{mapped.size} mapped</span></div>
  </section>
}


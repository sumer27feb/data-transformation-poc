import {useEffect,useState} from 'react'
import {Save,FolderOpen,RefreshCw,Plus,CheckCircle2,AlertCircle} from 'lucide-react'
import type {MappingSummary,SavedMappingConfig} from '../../types/mapping'
import {listMappingConfigs,listMappingVersions} from '../../services/mappingApi'

type Props={
  saved:SavedMappingConfig|null; name:string; description:string; changeNote:string
  onName:(s:string)=>void; onDescription:(s:string)=>void; onChangeNote:(s:string)=>void
  busy:boolean; refresh:number; onRefresh:()=>void; onLoad:(id:string,version:number)=>void
  onSave:()=>void; onNew:()=>void; onSaveAsNew:()=>void
  canSave:boolean; blockers:string[]; coverage:{total:number;satisfied:number}; dirty:boolean
}
export default function MappingPersistence(p:Props){
  const [configs,setConfigs]=useState<MappingSummary[]>([])
  const [versions,setVersions]=useState<MappingSummary[]>([])
  const [id,setId]=useState('')
  const [version,setVersion]=useState('')
  const [listError,setListError]=useState('')
  const [historyError,setHistoryError]=useState('')
  const [listBusy,setListBusy]=useState(true)
  const [historyBusy,setHistoryBusy]=useState(false)
  useEffect(()=>{
    const c=new AbortController()
    listMappingConfigs(c.signal).then(v=>{if(!c.signal.aborted){setConfigs(v);setListError('')}}).catch(e=>{if(!c.signal.aborted)setListError(String(e.message??e))}).finally(()=>{if(!c.signal.aborted)setListBusy(false)})
    return ()=>c.abort()
  },[p.refresh])
  useEffect(()=>{
    if(!id)return
    const c=new AbortController()
    listMappingVersions(id,c.signal).then(v=>{if(!c.signal.aborted){setVersions(v.versions);setVersion(String(v.latest_version));setHistoryError('')}}).catch(e=>{if(!c.signal.aborted)setHistoryError(String(e.message??e))}).finally(()=>{if(!c.signal.aborted)setHistoryBusy(false)})
    return ()=>c.abort()
  },[id,p.refresh])
  function choose(v:string){setId(v);setVersion('');setVersions([]);setHistoryError('');setHistoryBusy(!!v)}
  function refresh(){setListBusy(true);choose('');p.onRefresh()}
  return <section className="panel map-persistence">
    <div className="map-persist-top">
      <div><h2><Save size={18}/> Mapping configuration</h2><div className="map-save-state">{p.saved?<><strong>{p.saved.name} · v{p.saved.version}</strong><span>{p.dirty?'Unsaved changes':'Saved in S3'}</span></>:<span>New mapping · not saved</span>}</div></div>
      <div className="map-persist-actions"><button type="button" className="button outline compact" onClick={p.onNew} disabled={p.busy}><Plus size={15}/> New mapping</button><button type="button" className="button primary" onClick={p.onSave} disabled={!p.canSave||p.busy} title={p.blockers.join('\n')}><Save size={16}/>{p.busy?'Working…':p.saved?'Save new version':'Save mapping config'}</button></div>
    </div>
    <div className="map-persist-grid">
      <div className="map-details-form">
        <label className="map-param">Mapping name <input value={p.name} maxLength={100} placeholder="e.g. Patient normalization" onChange={e=>p.onName(e.target.value)} disabled={p.busy}/></label>
        <label className="map-param">Description (optional)<textarea rows={2} maxLength={2000} value={p.description} onChange={e=>p.onDescription(e.target.value)} disabled={p.busy} placeholder="What does this mapping produce?"/></label>
        {p.saved&&<div className="map-revision-controls"><label className="map-param">Version change note (optional)<input maxLength={1000} value={p.changeNote} onChange={e=>p.onChangeNote(e.target.value)} disabled={p.busy} placeholder="What changed?"/></label><button className="text-button" disabled={!p.canSave||p.busy} onClick={p.onSaveAsNew}>Save as new mapping</button></div>}
      </div>
      <div className="map-saved-panel">
        <div className="map-picker-label"><FolderOpen size={16}/><strong>Saved mappings</strong><button className="icon-button" disabled={listBusy||p.busy} title="Refresh saved mappings" onClick={refresh}><RefreshCw size={15}/></button></div>
        <div className="map-picker-controls">
          <select aria-label="Saved mapping" disabled={listBusy||p.busy} value={id} onChange={e=>choose(e.target.value)}><option value="">{listBusy?'Loading mappings…':configs.length?'Choose mapping…':'No saved mappings'}</option>{configs.map(c=><option value={c.mapping_id} key={c.mapping_id}>{c.name} · v{c.version}</option>)}</select>
          <select aria-label="Mapping version" value={version} disabled={historyBusy||p.busy||!versions.length} onChange={e=>setVersion(e.target.value)}><option value="">{historyBusy?'Loading…':'Version'}</option>{versions.map(v=><option key={v.version} value={v.version}>v{v.version}</option>)}</select>
          <button className="button outline compact" disabled={!id||!version||p.busy||historyBusy} onClick={()=>p.onLoad(id,Number(version))}>Load</button>
        </div>
        {id&&version&&<small className="muted">{versions.find(v=>v.version===Number(version))?.change_note||'Load restores exact source and target versions.'}</small>}
        {(listError||historyError)&&<div className="map-error" role="alert">{listError||historyError}</div>}
      </div>
    </div>
    <div className={'map-readiness '+(p.canSave?'ready':'')}>
      <div className="map-readiness-head">{p.canSave?<CheckCircle2 size={17}/>:<AlertCircle size={17}/>}<strong>{p.canSave?'Ready to save':'Complete mapping to save'}</strong><span>{p.coverage.satisfied}/{p.coverage.total} required fields covered</span></div>
      <progress aria-label="Required target coverage" max={Math.max(1,p.coverage.total)} value={p.coverage.total===0?(p.canSave?1:0):p.coverage.satisfied}/>
      {!!p.blockers.length&&<ul>{p.blockers.map((b,i)=><li key={i}>{b}</li>)}</ul>}
    </div>
  </section>
}

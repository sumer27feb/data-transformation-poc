import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, FileJson, FolderOpen, LoaderCircle, Plus, RefreshCw, Search, AlertCircle } from 'lucide-react'
import { listSourceConfigs } from '../../services/sourceApi'
import { configId } from '../../types/schema'
import { listTargetConfigs } from '../../services/targetApi'
import type { ConfigSummary } from '../../types/schema'
import { formatDate } from '../../utils/configSnapshot'

interface Props { kind?: 'source'|'target'; onOpen:(id:string)=>void; onNew:()=>void; busy:boolean; openError:string; openingId:string|null; refreshToken:number }
export default function SavedConfigurations({kind='source',onOpen,onNew,busy,openError,openingId,refreshToken}:Props) {
  const [configs,setConfigs]=useState<ConfigSummary[]>([])
  const [search,setSearch]=useState('')
  const [loading,setLoading]=useState(true)
  const [error,setError]=useState('')
  const [revision,setRevision]=useState(0)
  useEffect(()=>{
    const abort=new AbortController();
    (kind==='target'?listTargetConfigs:listSourceConfigs)(abort.signal).then(data=>{if(!abort.signal.aborted)setConfigs(data)}).catch(e=>{if(!abort.signal.aborted)setError(e instanceof Error?e.message:'Unable to list saved configurations.')}).finally(()=>{if(!abort.signal.aborted)setLoading(false)})
    return ()=>abort.abort()
  },[revision,refreshToken,kind])
  const visible=useMemo(()=>{const q=search.trim().toLowerCase();return configs.filter(c=>`${c.name} ${c.description} ${configId(c)}`.toLowerCase().includes(q))},[configs,search])
  function refresh(){setLoading(true);setError('');setRevision(v=>v+1)}
  return <section className="panel config-library" aria-label="Saved configurations">
    <div className="panel-heading"><h2><FolderOpen size={21}/> Saved configurations</h2><button className="button primary compact" disabled={busy} onClick={onNew}><Plus size={16}/> New configuration</button></div>
    <div className="library-body">
      <div className="library-tools"><label className="search-field library-search"><Search size={17}/><input aria-label="Search saved configurations" placeholder="Search by name, description or ID…" value={search} onChange={e=>setSearch(e.target.value)}/></label><button className="button outline compact" disabled={loading||busy} onClick={refresh}><RefreshCw size={15} className={loading?'spin':''}/> Refresh</button></div>
      {(error||openError)&&<div className="error-banner" role="alert"><AlertCircle size={18}/><span>{openError||error}</span></div>}
      {loading?<div className="library-empty" role="status"><LoaderCircle className="spin" size={25}/><p>Retrieving saved configurations…</p></div>:error?<div className="library-empty"><p>Listing unavailable. Use Refresh to retry.</p></div>:<>
        <p className="library-count">{visible.length} of {configs.length} configurations · Latest revision per configuration</p>
        {!visible.length?<div className="library-empty"><FolderOpen size={35} strokeWidth={1.4}/><h3>{configs.length?'No matching configurations':'No saved configurations yet'}</h3><p>{configs.length?'Try another name or ID.':'Create and save your first configuration from the Schema Editor.'}</p></div>:<div className="library-grid">{visible.map(c=><article className="library-card" key={configId(c)}>
          <div className="library-card-head"><div className="library-icon"><FileJson size={24}/></div><div className="library-card-name"><h3>{c.name}</h3><p>{c.description||'No description added.'}</p></div><span className="version-chip">v{c.version}</span></div>
          <code className="library-id" title={configId(c)}>{configId(c)}</code>
          <div className="library-card-footer"><div><span className="field-label">Updated</span><time dateTime={c.updated_at}>{formatDate(c.updated_at)}</time></div><button className="button outline compact" disabled={busy} onClick={()=>onOpen(configId(c))}>{openingId===configId(c)?<><LoaderCircle size={15} className="spin"/> Opening…</>:<>Open latest <ArrowRight size={15}/></>}</button></div>
        </article>)}</div>}
      </>}
    </div>
  </section>
}

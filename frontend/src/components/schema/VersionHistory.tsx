import { useEffect, useState } from 'react'
import { AlertCircle, ChevronDown, History, LoaderCircle, RefreshCw } from 'lucide-react'
import { listSourceConfigVersions } from '../../services/sourceApi'
import { listTargetConfigVersions } from '../../services/targetApi'
import type { SourceConfigVersionsResponse, TargetConfigVersionsResponse } from '../../types/schema'
import { formatDate } from '../../utils/configSnapshot'

interface Props { kind?: 'source'|'target'; sourceId:string; loadedVersion:number; refreshToken:number; disabled:boolean; onOpen:(version:number,latest:number)=>void; onLatest:(version:number)=>void }
export default function VersionHistory({kind='source',sourceId,loadedVersion,refreshToken,disabled,onOpen,onLatest}:Props) {
  const [expanded,setExpanded]=useState(false)
  const [data,setData]=useState<SourceConfigVersionsResponse|TargetConfigVersionsResponse|null>(null)
  const [resolvedKey,setResolvedKey]=useState('')
  const [error,setError]=useState('')
  const [revision,setRevision]=useState(0)
  const requestKey=`${sourceId}:${refreshToken}:${revision}`
  const loading=expanded&&resolvedKey!==requestKey
  useEffect(()=>{
    if(!expanded)return
    const abort=new AbortController();
    (kind==='target'?listTargetConfigVersions:listSourceConfigVersions)(sourceId,abort.signal).then(value=>{if(!abort.signal.aborted){setData(value);setError('');onLatest(value.latest_version)}}).catch(e=>{if(!abort.signal.aborted)setError(e instanceof Error?e.message:'Unable to retrieve version history.')}).finally(()=>{if(!abort.signal.aborted)setResolvedKey(requestKey)})
    return ()=>abort.abort()
  },[expanded,sourceId,requestKey,onLatest,kind])
  function refresh(){setError('');setRevision(v=>v+1)}
  function toggle(){if(!expanded){setResolvedKey('');setError('');setRevision(v=>v+1)}setExpanded(v=>!v)}
  return <section className="panel version-history">
    <div className="history-heading"><button type="button" className="history-toggle" onClick={toggle} aria-expanded={expanded}><History size={19}/><strong>Version history</strong><span className="muted">{data?`${data.count} revisions`:'Browse revisions'}</span><ChevronDown size={16} className={expanded?'history-chevron expanded':'history-chevron'}/></button>{expanded&&<button className="icon-button" title="Refresh version history" aria-label="Refresh version history" disabled={loading||disabled} onClick={refresh}><RefreshCw size={16}/></button>}</div>
    {expanded&&<div className="history-body">{loading?<p className="history-message" role="status"><LoaderCircle size={16} className="spin"/> Loading revision history…</p>:error?<p className="history-message danger-text" role="alert"><AlertCircle size={16}/>{error}</p>:data?.versions.map(v=><div className="history-row" key={v.version}>
      <span className={`history-number ${v.version===data.latest_version?'history-latest':''}`}>v{v.version}</span><div className="history-info"><strong>{v.change_note||(v.version===1?'Initial configuration':'Revision '+v.version)}</strong><span>{formatDate(v.updated_at)} · {v.name}</span></div><div className="history-action">{v.version===data.latest_version&&<span className="history-latest-label">Latest</span>}{v.version===loadedVersion?<span className="muted">Loaded</span>:<button className="text-button" disabled={disabled} onClick={()=>onOpen(v.version,data.latest_version)}>View version</button>}</div>
    </div>)}</div>}
  </section>
}

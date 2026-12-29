import { useMemo, useRef, useState, type FormEvent } from 'react'
import { AlertTriangle, ArrowRight, Database, FileCode, History, LoaderCircle, Play, RefreshCw, Search, Server } from 'lucide-react'
import { listArtifacts, listArtifactVersions, getArtifact } from '../services/artifactApi'
import { listSources } from '../services/sourceApi'
import { cancelExecution, getExecution, listExecutions, submitExecution, ExecutionApiError } from '../services/executionApi'
import { EXECUTION_STATUSES, isTerminal, canCancel, type ArtifactReference, type ExecutionStatus, type JobExecution } from '../types/execution'
import { useExecutionQuery } from '../hooks/useExecutionQuery'
import ExecutionDetails, { Loading, RunError, StatusBadge } from '../components/execution/ExecutionDetails'
import { count, formatBytes, formatDate, shortId } from '../utils/execution'
import '../styles/run.css'

interface Props {
  active: boolean
  artifact: ArtifactReference | null
  onArtifact: (value: ArtifactReference | null) => void
  onTransform: () => void
}
const newest = (a: JobExecution, b: JobExecution) => {
  if (isTerminal(a.status) !== isTerminal(b.status)) return isTerminal(a.status) ? a : b
  if (Date.parse(a.updated_at) === Date.parse(b.updated_at)) {
    if (a.cancel_requested !== b.cancel_requested) return a.cancel_requested ? a : b
    return EXECUTION_STATUSES.indexOf(b.status) >= EXECUTION_STATUSES.indexOf(a.status) ? b : a
  }
  return Date.parse(b.updated_at) >= Date.parse(a.updated_at) ? b : a
}
export default function Run({active,artifact,onArtifact,onTransform}: Props) {
  const [catalogRefresh,setCatalogRefresh] = useState(0)
  const [historyRefresh,setHistoryRefresh] = useState(0)
  const [inputKey,setInputKey] = useState('')
  const [name,setName] = useState('')
  const [description,setDescription] = useState('')
  const [filter,setFilter] = useState<'ALL'|'ACTIVE'|ExecutionStatus>('ALL')
  const [search,setSearch] = useState('')
  const [selectedId,setSelectedId] = useState('')
  const [submitting,setSubmitting] = useState(false)
  const [submitError,setSubmitError] = useState<unknown>(null)
  const [submitRetryAfter,setSubmitRetryAfter] = useState(0)
  const [submittedId,setSubmittedId] = useState('')
  const [cancellingId,setCancellingId] = useState('')
  const [cancelError,setCancelError] = useState<{id:string;error:unknown}|null>(null)
  const [confirmed,setConfirmed] = useState<Record<string,JobExecution>>({})
  const inspector = useRef<HTMLElement>(null)
  const lock = useRef(false)
  const cancelLock = useRef(false)
  const artifacts = useExecutionQuery('artifacts',active,signal=>listArtifacts(signal),undefined,catalogRefresh)
  const sources = useExecutionQuery('sources',active,signal=>listSources(signal),undefined,catalogRefresh)
  const revisions = useExecutionQuery(artifact?.artifact_id??'',active,signal=>listArtifactVersions(artifact!.artifact_id,signal),undefined,catalogRefresh)
  const exact = useExecutionQuery(artifact?artifact.artifact_id+':'+artifact.version:'',active,signal=>getArtifact(artifact!.artifact_id,artifact!.version,signal),undefined,catalogRefresh)
  const history = useExecutionQuery('history',active,signal=>listExecutions(signal),items=>items?.some(j=>!isTerminal(j.status))?4000:12000,historyRefresh)
  const historyJobs = useMemo(()=>{
    const map = new Map<string,JobExecution>(Object.entries(confirmed))
    for (const j of history.value??[]) map.set(j.execution_id,map.has(j.execution_id)?newest(map.get(j.execution_id)!,j):j)
    return [...map.values()].sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at))
  },[confirmed,history.value])
  const selection = selectedId || historyJobs[0]?.execution_id || ''
  const detail = useExecutionQuery(selection,active,signal=>getExecution(selection,signal),job=>!job || !isTerminal(job.status)?4000:0,historyRefresh)
  const jobs = useMemo(()=> {
    if(!detail.value)return historyJobs
    const map=new Map(historyJobs.map(j=>[j.execution_id,j]))
    const j=detail.value
    map.set(j.execution_id,map.has(j.execution_id)?newest(map.get(j.execution_id)!,j):j)
    return [...map.values()].sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at))
  },[historyJobs,detail.value])
  const selected = jobs.find(j=>j.execution_id===selection)
  const running = jobs.find(j=>!isTerminal(j.status))
  const dataset = sources.value?.find(s=>s.key===inputKey)
  const revision = exact.value
  const catalogAvailable = !!artifacts.value && !!sources.value && !!revisions.value && !!revision &&
    artifacts.error==null && sources.error==null && revisions.error==null && exact.error==null &&
    !artifacts.loading && !sources.loading && !revisions.loading && !exact.loading &&
    artifacts.value.some(a=>a.artifact_id===revision.artifact_id) && revisions.value.some(a=>a.version===revision.version)
  const ready = catalogAvailable && !!dataset && !!name.trim() && !!history.value && history.error==null && (history.fetchedAt??0)>=submitRetryAfter && !running && !submitting && !cancellingId
  const visible = jobs.filter(j=>{
    const statusMatches=filter==='ALL'||(filter==='ACTIVE'?!isTerminal(j.status):j.status===filter)
    return statusMatches && (j.name+' '+j.input.key+' '+j.execution_id+' '+j.artifact.artifact_id).toLowerCase().includes(search.trim().toLowerCase())
  })

  function refreshAll() {setCatalogRefresh(v=>v+1);setHistoryRefresh(v=>v+1)}
  function remember(job:JobExecution) {
    setConfirmed(prev=>({...prev,[job.execution_id]:prev[job.execution_id]?newest(prev[job.execution_id],job):job}))
  }
  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if(!ready || !revision || !dataset || lock.current)return
    lock.current=true;setSubmitting(true);setSubmitError(null);setSubmittedId('')
    try {
      const job=await submitExecution({name:name.trim(),description:description.trim(),artifact:{artifact_id:revision.artifact_id,version:revision.version},input_key:dataset.key})
      remember(job);setSelectedId(job.execution_id);setSubmittedId(job.execution_id);setFilter('ALL');setSearch('')
    } catch(error) {setSubmitError(error);setSubmitRetryAfter(Date.now())}
    finally {setHistoryRefresh(v=>v+1);setSubmitting(false);lock.current=false}
  }
  async function cancel(job:JobExecution) {
    if(!canCancel(job)||cancelLock.current)return
    cancelLock.current=true;setCancellingId(job.execution_id);setCancelError(null)
    try {remember(await cancelExecution(job.execution_id))}
    catch(error){setCancelError({id:job.execution_id,error})}
    finally {setHistoryRefresh(v=>v+1);setCancellingId('');cancelLock.current=false}
  }
  function selectArtifact(id:string) {
    const item=artifacts.value?.find(a=>a.artifact_id===id)
    onArtifact(item?{artifact_id:item.artifact_id,version:item.version}:null)
    setSubmitError(null);setSubmittedId('')
  }
  function choose(id:string, reveal = false) {
    setSelectedId(id);setCancelError(null)
    if (reveal) inspector.current?.scrollIntoView({block:'start', behavior:'auto'})
  }
  const missingRouter = history.error instanceof ExecutionApiError && history.error.status===404

  return <section className="run-page">
    <header className="page-title run-page-heading">
      <div><h1>Run</h1><p>Execute a saved PySpark artifact against a raw NDJSON dataset.</p></div>
      <button className="button outline compact" onClick={refreshAll}><RefreshCw size={16}/> Refresh workspace</button>
    </header>
    <section className="panel run-create">
      <div className="run-panel-heading"><div className="run-heading-icon"><Play size={21}/></div><div><h2>New execution</h2><p>Choose the exact artifact revision and input file.</p></div><div className="run-runtime"><Server size={16}/><span>Docker · local Spark</span></div></div>
      <form onSubmit={submit} className="run-form">
        <div className="run-form-grid">
          <label className="run-field">PySpark artifact<select aria-label="PySpark artifact" value={artifact?.artifact_id??''} disabled={submitting||!artifacts.value?.length} onChange={e=>selectArtifact(e.target.value)}>
            <option value="">{artifacts.loading?'Loading artifacts…':'Select a saved artifact'}</option>
            {artifact && !artifacts.value?.some(a=>a.artifact_id===artifact.artifact_id) && <option value={artifact.artifact_id}>Artifact {shortId(artifact.artifact_id)}</option>}
            {artifacts.value?.map(a=><option key={a.artifact_id} value={a.artifact_id}>{a.name} · {shortId(a.artifact_id)}</option>)}
          </select></label>
          <label className="run-field">Artifact revision<select aria-label="Artifact revision" value={artifact?.version??''} disabled={submitting||!revisions.value?.length} onChange={e=>{if(artifact)onArtifact({...artifact,version:Number(e.target.value)});setSubmittedId('');setSubmitError(null)}}>
            <option value="">{revisions.loading&&artifact?'Loading revisions…':'Select revision'}</option>
            {artifact&&!revisions.value?.some(a=>a.version===artifact.version)&&<option value={artifact.version}>v{artifact.version}</option>}
            {revisions.value?.map((a,i)=><option key={a.version} value={a.version}>v{a.version}{i===0?' (latest)':''}</option>)}
          </select></label>
          <label className="run-field">Raw dataset<select aria-label="Raw dataset" value={inputKey} disabled={submitting||!sources.value?.length} onChange={e=>{setInputKey(e.target.value);setSubmitError(null);setSubmittedId('')}}>
            <option value="">{sources.loading?'Loading datasets…':'Select an NDJSON file'}</option>
            {inputKey&&!dataset&&<option value={inputKey}>{inputKey} (not in current list)</option>}
            {sources.value?.map(s=><option key={s.key} value={s.key}>{s.key} · {formatBytes(s.size_bytes)}</option>)}
          </select></label>
          <label className="run-field">Execution name <span className="run-required">*</span><input required maxLength={200} placeholder="e.g. Patient normalization – test run" value={name} onChange={e=>{setName(e.target.value);setSubmittedId('')}} disabled={submitting}/></label>
          <label className="run-field run-desc-field">Description <span className="run-optional">Optional</span><input maxLength={2000} placeholder="Purpose or notes for this run" value={description} onChange={e=>setDescription(e.target.value)} disabled={submitting}/></label>
        </div>
        {artifacts.value?.length===0 && <div className="run-info"><FileCode size={18}/><span>No saved PySpark artifacts. Generate one before running.</span><button type="button" className="text-button" onClick={onTransform}>Go to Transform <ArrowRight size={15}/></button></div>}
        {sources.value?.length===0 && <div className="run-info"><Database size={18}/> No raw NDJSON files found in S3. Upload a compatible dataset and refresh.</div>}
        {[artifacts.error,sources.error,revisions.error,exact.error].filter(e=>e!=null).map((error,i)=><RunError key={i} error={error} retry={()=>setCatalogRefresh(v=>v+1)}/>)}
        {revision && <div className="run-artifact-context"><FileCode size={20}/><div><strong>{revision.name} · v{revision.version}</strong><span>{revision.node_count} nodes · Spark {revision.spark_version} · {formatBytes(revision.size_bytes)}</span></div><div><span>Source · v{revision.source.version}</span><code title={revision.source.source_id}>{shortId(revision.source.source_id)}</code></div><div><span>Target · v{revision.target.version}</span><code title={revision.target.target_id}>{shortId(revision.target.target_id)}</code></div><div><span>Mapping · v{revision.mapping.version}</span><code title={revision.mapping.mapping_id}>{shortId(revision.mapping.mapping_id)}</code></div></div>}
        <div className="run-form-footer"><div className="run-compat"><AlertTriangle size={17}/><div><strong>Use a dataset matching the artifact's source schema.</strong><p>Start the Spark container manually. A successful job can still reject incompatible records.</p></div></div>
          <button type="submit" className="button primary run-submit" disabled={!ready}>{submitting?<LoaderCircle size={18} className="run-spin"/>:<Play size={18}/>} {submitting?'Submitting…':'Run transformation'}</button>
        </div>
        {running && <div className="run-info" role="status"><StatusBadge status={running.status}/><span>One execution at a time: {running.name}{running.cancel_requested?' · cancellation requested':''}.</span><button type="button" className="text-button" onClick={()=>choose(running.execution_id,true)}>View run <ArrowRight size={15}/></button></div>}
        {history.error!=null && <div className="run-info"><AlertTriangle size={16}/>{missingRouter?'Execution API not found. Ensure the R8 router is registered in the running backend.':'Execution history is unavailable. Refresh it before submitting a run.'}</div>}
        {submitting&&<Loading>Submitting immutable execution metadata to the backend…</Loading>}
        {submitError!=null&&<><RunError error={submitError}/><p className="run-muted">Check refreshed execution history before retrying. The request might already have been accepted.</p></>}
        {submittedId&&<div className="run-success" role="status">Execution submitted · <code>{shortId(submittedId)}</code><button type="button" className="text-button" onClick={()=>choose(submittedId,true)}>View execution <ArrowRight size={15}/></button></div>}
      </form>
    </section>
    <div className="run-workspace">
      <section className="panel run-history">
        <div className="run-panel-heading"><div><h2><History size={18}/> Execution history</h2><p>{history.value?count(jobs.length)+' executions':'Stored executions'}</p></div><button className="icon-button run-refresh" title="Refresh history" aria-label="Refresh history" onClick={()=>setHistoryRefresh(v=>v+1)} disabled={history.loading}><RefreshCw size={17}/></button></div>
        <div className="run-filters"><label className="run-search"><Search size={16}/><input aria-label="Search executions" placeholder="Search runs or file…" value={search} onChange={e=>setSearch(e.target.value)}/></label><select aria-label="Filter execution status" value={filter} onChange={e=>setFilter(e.target.value as typeof filter)}><option value="ALL">All statuses</option><option value="ACTIVE">Active runs</option>{EXECUTION_STATUSES.map(s=><option key={s} value={s}>{s.charAt(0)+s.slice(1).toLowerCase()}</option>)}</select></div>
        {history.loading&&!history.value&&<Loading>Loading executions…</Loading>}
        {history.error!=null&&<RunError error={history.error} retry={()=>setHistoryRefresh(v=>v+1)}/>}
        <div className="run-history-list">{visible.map(job=><button key={job.execution_id} className={'run-history-item'+(selection===job.execution_id?' selected':'')} aria-pressed={selection===job.execution_id} onClick={()=>choose(job.execution_id)}>
          <div><strong>{job.name}</strong><StatusBadge status={job.status}/></div><span className="run-file-name" title={job.input.key}>{job.input.key}</span><div className="run-history-meta"><span>{formatDate(job.created_at)}</span>{job.summary&&<span className="run-history-counts"><b>{count(job.summary.accepted_count)} A</b> · <b>{count(job.summary.rejected_count)} R</b></span>}</div>{job.cancel_requested&&!isTerminal(job.status)&&<small>Cancellation requested</small>}
        </button>)}</div>
        {history.value&&!visible.length&&<div className="run-empty">{jobs.length?'No matching executions.':'No executions yet. Submit a run to get started.'}</div>}
        <div className="run-history-footer">{history.fetchedAt?<span>Refreshed {new Date(history.fetchedAt).toLocaleTimeString()}</span>:<span>History not loaded</span>}{active&&<span>{history.error?'Retrying automatically':'Auto-refresh'}</span>}</div>
      </section>
      <section ref={inspector} className="panel run-inspector" aria-label="Execution details">
        {detail.error!=null&&<div className="run-inline"><RunError error={detail.error} retry={()=>setHistoryRefresh(v=>v+1)}/>{selected&&<p className="run-muted">Showing the last available execution snapshot.</p>}</div>}
        {!selected?(selection&&detail.loading?<div className="run-inline"><Loading>Loading execution…</Loading></div>:<div className="run-inspector-empty"><div className="run-heading-icon"><History size={25}/></div><h2>Inspect an execution</h2><p>Select a run to inspect its lifecycle, exact configuration revisions, output files and logs.</p></div>):
          <ExecutionDetails key={selected.execution_id} job={selected} active={active} refreshing={detail.loading} refresh={()=>setHistoryRefresh(v=>v+1)} requestCancel={()=>void cancel(selected)} cancelling={cancellingId===selected.execution_id} cancelError={cancelError?.id===selected.execution_id?cancelError.error:null}/>}
      </section>
    </div>
  </section>
}

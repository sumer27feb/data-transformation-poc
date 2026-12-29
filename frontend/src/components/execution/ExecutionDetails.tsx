import { useEffect, useState, type ReactNode } from 'react'
import { Activity, AlertCircle, Check, CheckCircle2, Clipboard, Clock, Database, Download, FileText, GitBranch, LoaderCircle, RefreshCw, Server, Square, XCircle } from 'lucide-react'
import { getExecutionLogs, getExecutionResults, ExecutionApiError } from '../../services/executionApi'
import { useExecutionQuery } from '../../hooks/useExecutionQuery'
import { canCancel, isTerminal, type ExecutionOutputFile, type ExecutionStatus, type ExecutionSummary, type JobExecution } from '../../types/execution'

import { count, formatBytes, formatDate } from '../../utils/execution'

const labels: Record<ExecutionStatus,string> = {
  QUEUED:'Queued', PREPARING:'Preparing', RUNNING:'Running', PERSISTING:'Persisting', SUCCEEDED:'Succeeded', FAILED:'Failed', CANCELLED:'Cancelled',
}
export function StatusBadge({status}: {status:ExecutionStatus}) {
  const Icon = status === 'SUCCEEDED' ? CheckCircle2 : status === 'FAILED' || status === 'CANCELLED' ? XCircle : status === 'QUEUED' ? Clock : Activity
  return <span className={'run-status run-status-' + status.toLowerCase()}><Icon size={13}/>{labels[status]}</span>
}
export function RunError({error,retry}: {error:unknown;retry?:()=>void}) {
  return <div className="run-error" role="alert"><AlertCircle size={17}/><div><strong>{error instanceof ExecutionApiError && error.code ? error.code : 'Request failed'}</strong><p>{error instanceof Error ? error.message : 'Unexpected request failure.'}</p></div>{retry && <button className="button outline compact" onClick={retry}>Retry</button>}</div>
}
export function Loading({children}: {children:ReactNode}) {
  return <div className="run-loading" role="status"><LoaderCircle size={17} className="run-spin"/>{children}</div>
}
function CopyButton({value,label='Copy'}: {value:string; label?:string}) {
  const [result,setResult] = useState<'idle'|'copied'|'failed'>('idle')
  async function copy() {
    try {await navigator.clipboard.writeText(value);setResult('copied')}
    catch {setResult('failed')}
  }
  return <button type="button" className="text-button" onClick={copy} title={result==='failed' ? 'Clipboard unavailable; select and copy the text manually.' : label} aria-label={label}>{result==='copied' ? <Check size={14}/> : <Clipboard size={14}/>} {result==='copied' ? 'Copied' : result==='failed' ? 'Copy failed' : label}</button>
}
function DataRows({rows}: {rows:[string,ReactNode][]}) {
  return <dl className="run-data-rows">{rows.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
}
function CodeValue({value}: {value:string|null}) {
  return value ? <code>{value}</code> : <span className="run-muted">Not available</span>
}
function RefValue({label,id,version}: {label:string;id:string;version:number}) {
  return <div className="run-ref"><div><span>{label}</span><strong>v{version}</strong></div><code>{id}</code><CopyButton key={id} value={id} label="Copy ID"/></div>
}
function Duration({job,active}: {job:JobExecution;active:boolean}) {
  const [now,setNow] = useState(Date.now)
  useEffect(()=>{
    if (!active || isTerminal(job.status)) return
    const timer = setInterval(()=>setNow(Date.now()),1000)
    return ()=>clearInterval(timer)
  },[active,job.status])
  if (!job.started_at) return <>Not started</>
  const seconds = Math.max(0,Math.floor(((job.finished_at ? Date.parse(job.finished_at) : Math.max(now,Date.parse(job.updated_at))) - Date.parse(job.started_at))/1000))
  return <>{seconds >= 3600 ? Math.floor(seconds/3600)+'h ' : ''}{Math.floor(seconds%3600/60)}m {seconds%60}s</>
}
function Summary({summary}: {summary:ExecutionSummary}) {
  const accepted = summary.input_count ? summary.accepted_count/summary.input_count*100 : 0
  const pct = (n:number) => summary.input_count ? (n/summary.input_count*100).toLocaleString(undefined,{maximumFractionDigits:1}) + '%' : '—'
  return <div className="run-summary">
    <div className="run-counts">
      <div><span>Input records</span><strong>{count(summary.input_count)}</strong><small>NDJSON lines</small></div>
      <div className="run-accepted"><span><CheckCircle2 size={15}/> Accepted</span><strong>{count(summary.accepted_count)}</strong><small>{pct(summary.accepted_count)} of input</small></div>
      <div className="run-rejected"><span><AlertCircle size={15}/> Rejected</span><strong>{count(summary.rejected_count)}</strong><small>{pct(summary.rejected_count)} of input</small></div>
    </div>
    {summary.input_count > 0 && <div className="run-bar" role="img" aria-label={count(summary.accepted_count)+' accepted and '+count(summary.rejected_count)+' rejected'}><span style={{width:accepted+'%'}}/><span style={{width:100-accepted+'%'}}/></div>}
    {summary.input_count === 0 ? <p className="run-muted">No input records were processed.</p> :
      summary.rejected_count > 0 && <p className="run-record-note">{summary.accepted_count===0 ? 'All records were rejected. The Spark job completed successfully, but no transformed records were accepted. Check source compatibility and rejection diagnostics.' : 'The job completed, with rejected records written separately for inspection.'}</p>}
  </div>
}
const stages = [
  {status:'QUEUED',title:'Queued'}, {status:'PREPARING',title:'Staging'}, {status:'RUNNING',title:'Spark execution'}, {status:'PERSISTING',title:'Persisting'},
] as const
function Timeline({job}: {job:JobExecution}) {
  const index = stages.findIndex(v=>v.status === (job.failure?.stage ?? job.status))
  const unknown = job.status === 'CANCELLED' || (job.status === 'FAILED' && index === -1)
  return <div className="run-timeline" aria-label="Execution lifecycle">
    {stages.map((step,i)=>{
      const done = job.status==='SUCCEEDED' || (!unknown && index>i)
      const current = !unknown && i===index && !isTerminal(job.status)
      const failed = job.status==='FAILED' && index===i
      return <div key={step.status} className={'run-step'+(done?' done':current?' current':failed?' failed':'')}><span>{done?<Check size={14}/>:failed?<XCircle size={16}/>:current?<Activity size={15}/>:i+1}</span><small>{step.title}</small></div>
    })}
    <div className={'run-step'+(job.status==='SUCCEEDED'?' done':job.status==='FAILED' || job.status==='CANCELLED'?' failed':'')}><span>{job.status==='SUCCEEDED'?<Check size={14}/>:isTerminal(job.status)?<XCircle size={16}/>:5}</span><small>{isTerminal(job.status)?labels[job.status]:'Completion'}</small></div>
  </div>
}
function Overview({job,active}: {job:JobExecution;active:boolean}) {
  return <div className="run-detail-body">
    <Timeline job={job}/>
    {job.cancel_requested && !isTerminal(job.status) && <div className="run-info" role="status"><Clock size={17}/> Cancellation requested. Waiting for the backend to confirm termination.</div>}
    {job.failure && <div className="run-error" role="alert"><XCircle size={19}/><div><strong>{job.failure.code} · {labels[job.failure.stage]}</strong><p>{job.failure.message}</p><small>{formatDate(job.failure.occurred_at)}{job.failure.exit_code!==null ? ' · Exit code '+job.failure.exit_code : ''}</small></div></div>}
    {job.summary && <Summary summary={job.summary}/>}
    {!isTerminal(job.status) && <p className="run-muted">Record totals are published after execution and S3 persistence finish.</p>}
    <div className="run-section-heading"><Clock size={16}/><h3>Timing</h3></div>
    <DataRows rows={[
      ['Submitted',formatDate(job.created_at)],['Started',formatDate(job.started_at)],['Finished',formatDate(job.finished_at)],
      ['Execution duration',<Duration job={job} active={active}/>],['Last updated',formatDate(job.updated_at)],
    ]}/>
    <div className="run-section-heading"><Server size={16}/><h3>Runtime</h3></div>
    <DataRows rows={[
      ['Spark',job.runtime.spark_version+' · '+job.runtime.spark_master],
      ['Docker container',job.runtime.container_name],['Image',<CodeValue value={job.runtime.docker_image}/>],
      ['Resources',job.runtime.docker_cpus+' CPUs · '+job.runtime.docker_memory+' container · '+job.runtime.driver_memory+' driver'],
      ['Timeout',job.runtime.timeout_seconds+' seconds'],
    ]}/>
  </div>
}
function Provenance({job}: {job:JobExecution}) {
  return <div className="run-detail-body">
    <div className="run-section-heading"><GitBranch size={17}/><h3>Exact configuration revisions</h3></div>
    <div className="run-ref-grid">
      <RefValue label="PySpark artifact" id={job.artifact.artifact_id} version={job.artifact.version}/>
      <RefValue label="Mapping" id={job.mapping.mapping_id} version={job.mapping.version}/>
      <RefValue label="Source configuration" id={job.source.source_id} version={job.source.version}/>
      <RefValue label="Target configuration" id={job.target.target_id} version={job.target.version}/>
    </div>
    <DataRows rows={ [['Artifact SHA-256',<CodeValue value={job.artifact_checksum}/>],['Container ID',<CodeValue value={job.runtime.container_id}/>]] }/>
    <div className="run-section-heading"><Database size={17}/><h3>Input snapshot</h3></div>
    <DataRows rows={[
      ['Bucket',job.input.bucket],['Object key',<><CodeValue value={job.input.key}/><CopyButton value={job.input.key} label="Copy key"/></>],
      ['Size',formatBytes(job.input.size_bytes)],['Last modified',formatDate(job.input.last_modified)],['ETag',<CodeValue value={job.input.etag}/>],
      ['S3 version ID',<CodeValue value={job.input.version_id}/>],['Input SHA-256',<CodeValue value={job.input.checksum}/>]
    ]}/>
  </div>
}
function OutputFile({title,file}: {title:string;file:ExecutionOutputFile}) {
  return <div className="run-output"><div className="run-output-title"><FileText size={18}/><strong>{title}</strong><span>{formatBytes(file.size_bytes)}</span></div><code>{file.key}</code><div className="run-output-foot"><span>{file.content_type}</span><CopyButton key={file.key} value={file.key} label="Copy S3 key"/></div><details><summary>SHA-256 checksum</summary><code>{file.checksum}</code></details></div>
}
function Outputs({job,active}: {job:JobExecution;active:boolean}) {
  const [refresh,setRefresh] = useState(0)
  const state = useExecutionQuery(job.status==='SUCCEEDED'?job.execution_id:'',active,signal=>getExecutionResults(job.execution_id,signal),undefined,refresh)
  if(job.status!=='SUCCEEDED') return <div className="run-detail-body"><p className="run-muted">{isTerminal(job.status) ? 'No committed outputs for this execution.' : 'Outputs will be available after the execution succeeds.'}</p></div>
  return <div className="run-detail-body">
    {state.loading && <Loading>Fetching committed output metadata…</Loading>}
    {state.error != null && <RunError error={state.error} retry={()=>setRefresh(v=>v+1)}/>}
    {state.value && <><Summary summary={state.value.summary}/><div className="run-section-heading"><Database size={17}/><h3>Persisted S3 files</h3></div><div className="run-output-list">
      <OutputFile title="Accepted records" file={state.value.outputs.accepted}/>
      <OutputFile title="Rejected records" file={state.value.outputs.rejected}/>
      <OutputFile title="Reconciliation summary" file={state.value.outputs.summary}/>
    </div><p className="run-muted">These are object keys in the configured S3 bucket. The current API exposes file metadata, not record downloads.</p></>}
  </div>
}
function Logs({job,active}: {job:JobExecution;active:boolean}) {
  const [refresh,setRefresh] = useState(0)
  const state = useExecutionQuery(isTerminal(job.status)&&job.log_file?job.execution_id:'',active,signal=>getExecutionLogs(job.execution_id,signal),undefined,refresh)
  function download() {
    if(state.value===undefined)return
    const url=URL.createObjectURL(new Blob([state.value],{type:'text/plain;charset=utf-8'}))
    const a=document.createElement('a');a.href=url;a.download='execution_'+job.execution_id+'.log';document.body.appendChild(a);a.click();a.remove()
    setTimeout(()=>URL.revokeObjectURL(url),1500)
  }
  return <div className="run-detail-body">
    {!isTerminal(job.status) ? <p className="run-muted">Live log streaming is not available. The persisted log can be inspected once this execution reaches a terminal state.</p> : !job.log_file ? <p className="run-muted">No log file was persisted for this execution.</p> : <>
      <div className="run-log-toolbar"><span><FileText size={17}/> execution.log · {formatBytes(job.log_file.size_bytes)}</span><div><button className="button outline compact" onClick={()=>setRefresh(v=>v+1)} disabled={state.loading}><RefreshCw size={14}/> Refresh</button><button className="button outline compact" onClick={download} disabled={state.value===undefined}><Download size={14}/> Download log</button></div></div>
      {state.loading && <Loading>Loading execution log…</Loading>}
      {state.error!=null && <RunError error={state.error} retry={()=>setRefresh(v=>v+1)}/>}
      {state.value!==undefined && <pre className="run-log" tabIndex={0} aria-label="Execution log">{state.value || '(Empty log)'}</pre>}
      <OutputFile title="Log object" file={job.log_file}/>
    </>}
  </div>
}
export default function ExecutionDetails({job,active,refreshing,refresh,requestCancel,cancelling,cancelError}: {
  job:JobExecution;active:boolean;refreshing:boolean;refresh:()=>void;requestCancel:()=>void;cancelling:boolean;cancelError:unknown
}) {
  const [tab,setTab]=useState<'overview'|'provenance'|'outputs'|'logs'>('overview')
  const [confirm,setConfirm]=useState(false)
  return <>
    <div className="run-inspector-head">
      <div><div className="run-title-line"><h2>{job.name}</h2><StatusBadge status={job.status}/></div><p className="run-muted">{job.execution_id}</p>{job.description && <p className="run-description">{job.description}</p>}</div>
      <div className="run-head-actions"><button className="icon-button" title="Refresh execution" aria-label="Refresh execution" disabled={refreshing} onClick={refresh}><RefreshCw size={17}/></button>
        {canCancel(job) && <button className="button outline compact run-cancel-button" onClick={()=>setConfirm(true)} disabled={cancelling}><Square size={14}/> Cancel run</button>}
      </div>
    </div>
    {confirm && canCancel(job) && <div className="run-confirm"><strong>Cancel this execution?</strong><p>The backend will attempt to stop this job, not the persistent Spark container.</p><div><button className="button outline compact" onClick={()=>setConfirm(false)}>Keep running</button><button className="button danger compact" disabled={cancelling} onClick={()=>{setConfirm(false);requestCancel()}}>Confirm cancellation</button></div></div>}
    {cancelling && <div className="run-inline"><Loading>Sending cancellation request…</Loading></div>}
    {cancelError!=null && <div className="run-inline"><RunError error={cancelError}/></div>}
    <nav className="run-tabs" aria-label="Execution views">{([
      ['overview','Overview'],['provenance','Provenance'],['outputs','Outputs'],['logs','Logs']
    ] as const).map(([id,label])=><button key={id} aria-pressed={id===tab} className={id===tab?'active':''} onClick={()=>setTab(id)}>{label}</button>)}</nav>
    {tab==='overview'?<Overview job={job} active={active}/>:tab==='provenance'?<Provenance job={job}/>:tab==='outputs'?<Outputs job={job} active={active}/>:<Logs job={job} active={active}/>}
  </>
}

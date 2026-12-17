import { useEffect, useMemo, useRef, useState } from 'react'
import { Layers, FileJson, Minus, Plus, CheckCircle2, Info, LoaderCircle, AlertCircle, RefreshCw, Braces, X, Undo2, Redo2, RotateCcw, Download } from 'lucide-react'
import type { SourceFile, SourceConfigDetails, SavedSourceConfig, SourceConfigCreate } from '../types/schema'
import { inferSourceSchema, listSources, createSourceConfig } from '../services/sourceApi'
import { buildTree, flattenTree, updateField } from '../utils/schema'
import SchemaTree from '../components/schema/SchemaTree'
import FieldInspector from '../components/schema/FieldInspector'
import SchemaEditDialog from '../components/schema/SchemaEditDialog'
import SourceConfigDetailsDialog from '../components/schema/SourceConfigDetailsDialog'
import {useSchemaHistory} from '../hooks/useSchemaHistory'
import type {EditRequest,EditResult} from '../utils/schema'

export default function SourceConfiguration() {
  const [files, setFiles] = useState<SourceFile[]>([])
  const [key, setKey] = useState('')
  const [limit, setLimit] = useState(5)
  const [listing, setListing] = useState(true)
  const [listError, setListError] = useState('')
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const history=useSchemaHistory()
  const {schema,selected,dirty}=history
  const [details,setDetails]=useState<SourceConfigDetails>({name:'',description:''})
  const [detailsOpen,setDetailsOpen]=useState(false)
  const [saveOnApply,setSaveOnApply]=useState(false)
  const [saving,setSaving]=useState(false)
  const [saveError,setSaveError]=useState('')
  const [saved,setSaved]=useState<{config:SavedSourceConfig; snapshot:string}|null>(null)
  const savingRef=useRef(false)
  const saveController=useRef<AbortController|null>(null)
  const locked=busy||saving
  const snapshot=JSON.stringify({name:details.name.trim(),description:details.description.trim(),schema})
  const savedCurrent=saved!==null&&saved.snapshot===snapshot
  const hasUnsavedDraft=saved ? !savedCurrent : dirty||!!(details.name||details.description)
  const hasDetails=!!(details.name || details.description)
  const [editRequest,setEditRequest]=useState<EditRequest|null>(null)
  const [reveal,setReveal]=useState<{id:string;serial:number}|null>(null)
  const [result, setResult] = useState<{key: string; limit: number; serial: number} | null>(null)
  const [raw, setRaw] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const serial = useRef(0)
  useEffect(() => {
    const abort = new AbortController()
    listSources(abort.signal).then(data => { if (!abort.signal.aborted) { setFiles(data); setKey(old => data.some(f => f.key === old) ? old : data[0]?.key ?? '') } }).catch(e => { if (!abort.signal.aborted) setListError(e instanceof Error ? e.message : 'Unable to load datasets.') }).finally(() => { if (!abort.signal.aborted) setListing(false) })
    return () => abort.abort()
  }, [revision])
  useEffect(() => () => {controller.current?.abort();saveController.current?.abort()}, [])
  const root = useMemo(() => schema === null ? null : buildTree(schema), [schema])
  const selectedField = root ? flattenTree(root).find(n => n.id === selected) ?? root : undefined
  const stale = result !== null && (result.key !== key || result.limit !== limit)
  function reload() { setListError(''); setListing(true); setRevision(n => n + 1) }
  async function infer() {
    if (!key || busy || savingRef.current || !Number.isInteger(limit) || limit < 1 || limit > 100) return
    if (hasUnsavedDraft && !window.confirm('Replace the current draft, including its name, description and schema edits, with a newly inferred schema?')) return
    controller.current?.abort()
    const abort = new AbortController(); controller.current = abort
    setBusy(true); setError('')
    try {
      const output = await inferSourceSchema(key, limit, abort.signal)
      if (abort.signal.aborted) return
      history.initialize(output); setReveal(null);setRaw(false)
      setDetails({name:'',description:''});setDetailsOpen(false);setSaved(null);setSaveError('');setSaveOnApply(false)
      setResult({key, limit, serial: ++serial.current})
    } catch (e) { if (!abort.signal.aborted) setError(e instanceof Error ? e.message : 'Schema inference failed.') }
    finally { if (!abort.signal.aborted) setBusy(false) }
  }
  function openDetails(forSave=false) { if(locked||savingRef.current)return; setSaveOnApply(forSave);setDetailsOpen(true) }
  async function persist(metadata:SourceConfigDetails=details) {
    if (busy || savingRef.current || schema===null || typeof schema!=='object' || stale) return
    const name=metadata.name.trim(), description=metadata.description.trim()
    if (!name) {openDetails(true);return}
    if (name.length>100||description.length>2000) {setSaveError('Enter a name of 1–100 characters and a description of at most 2,000 characters.');return}
    const payload:SourceConfigCreate={name,description,schema}
    const sentSnapshot=JSON.stringify(payload)
    if(saved?.snapshot===sentSnapshot)return
    if(saved && !window.confirm('Create a new SourceConfig with a new ID? The previously saved configuration will not be changed.'))return
    if(saveError && !window.confirm('If the previous request reached S3 but its response was lost, retrying may create a duplicate. Create a new configuration now?'))return
    savingRef.current=true
    const abort=new AbortController();saveController.current=abort
    setSaving(true);setSaveError('')
    try {
      const config=await createSourceConfig(payload,abort.signal)
      if(!abort.signal.aborted) setSaved({config,snapshot:sentSnapshot})
    } catch(e) {
      if(!abort.signal.aborted) setSaveError(e instanceof Error ? e.message : 'Unable to confirm the save.')
    } finally {
      savingRef.current=false
      if(!abort.signal.aborted)setSaving(false)
    }
  }
  function applyDetails(metadata:SourceConfigDetails) {setDetails(metadata); if(saveOnApply)void persist(metadata)}
  function commit(edit:EditResult) {
    if(savingRef.current)return
    history.commit(edit)
    setReveal(old=>({id:edit.selected,serial:(old?.serial??0)+1}))
  }
  function exportSchema() {
    if(schema===null)return
    const url=URL.createObjectURL(new Blob([JSON.stringify(schema,null,2)+'\n'],{type:'application/json'}))
    const anchor=document.createElement('a');anchor.href=url;anchor.download='source-schema.json';anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  function revealSelection(id:string) { setReveal(old=>({id,serial:(old?.serial??0)+1})) }
  function undo() { if(history.canUndo){history.undo();revealSelection(history.undoSelection??'#')} }
  function redo() { if(history.canRedo){history.redo();revealSelection(history.redoSelection??'#')} }
  function reset() { if(dirty&&window.confirm('Restore the original inferred schema? You can undo this operation.')) {history.reset();setReveal(old=>({id:'#',serial:(old?.serial??0)+1}))} }
  return <div className="source-page">
    <div className="page-title"><h1>Source Configuration</h1><p>Infer and refine a reusable source data contract.</p></div>
    <section className="panel inference-toolbar" aria-label="Schema inference controls">
      <div className="dataset-control"><label htmlFor="dataset">Dataset</label><div className="dataset-input"><FileJson size={18}/><select id="dataset" value={key} disabled={locked || listing || !files.length} onChange={e => setKey(e.target.value)}>{!files.length && <option value="">{listing ? 'Loading datasets…' : 'No NDJSON datasets found'}</option>}{files.map(f => <option key={f.key} value={f.key}>{f.name}</option>)}</select><button className="icon-button" aria-label="Refresh datasets" title="Refresh datasets" disabled={listing || locked} onClick={reload}><RefreshCw size={16} className={listing ? 'spin' : ''}/></button></div></div>
      <div className="sample-control"><label htmlFor="sample">Sample count <Info size={14} aria-label="First N records, maximum 100"/></label><div className="stepper"><button disabled={locked || limit <= 1} onClick={() => setLimit(n => Math.max(1,n-1))} aria-label="Decrease sample count"><Minus size={16}/></button><input id="sample" type="number" min={1} max={100} value={limit || ''} disabled={locked} onChange={e => {const v=e.target.valueAsNumber;setLimit(Number.isFinite(v) ? v : 0)}} onBlur={() => setLimit(n => Math.min(100,Math.max(1,Math.trunc(n))))}/><button disabled={locked || limit >= 100} onClick={() => setLimit(n => Math.min(100,n+1))} aria-label="Increase sample count"><Plus size={16}/></button></div></div>
      <button className="button primary infer-button" disabled={!key || locked || listing || !Number.isInteger(limit) || limit < 1 || limit > 100} onClick={infer}>{busy ? <LoaderCircle size={21} className="spin"/> : <Layers size={22}/>} {busy ? 'Inferring…' : 'Infer Schema'}</button>
      <div className="toolbar-status" role="status">{busy ? <><LoaderCircle size={18} className="spin"/> Reading source data</> : result ? <><CheckCircle2 size={20}/><span><strong>Schema inferred</strong><small>Requested: {result.limit} records</small></span></> : <span className="muted">Ready to infer</span>}</div>
    </section>
    {(listError || error) && <div className="error-banner" role="alert"><AlertCircle size={19}/><span>{listError || error}</span><button className="icon-button" aria-label="Dismiss error" onClick={() => {setListError('');setError('')}}><X size={17}/></button></div>}
    {schema !== null && root && result ? <>
      <div className={`notice ${stale ? 'notice-stale' : ''}`}><Info size={20}/><span>{stale ? `Showing the previous result for ${result.key}. Infer again to apply the current selection.` : saving ? 'Writing SourceConfig to S3…' : savedCurrent ? 'This configuration has been saved to S3.' : saved ? 'The current draft differs from the saved configuration. Saving creates a new configuration.' : (dirty || hasDetails) ? 'Configuration changes are in memory. Nothing has been confirmed saved.' : 'Inferred schema is currently in memory. Review and edit before saving.'}</span><span className={`status-tag ${savedCurrent&&!stale?'status-saved':''}`}>{saving?'Saving…':savedCurrent?'Saved · v'+saved.config.version:hasUnsavedDraft?'Unsaved changes':'Not persisted'}</span></div>
      <div className="result-toolbar"><span className="muted result-source">{result.key}</span><div className="revision-actions"><button className="text-button" title="Undo last schema change" disabled={locked||!history.canUndo} onClick={undo}><Undo2 size={16}/> Undo</button><button className="text-button" title="Redo schema change" disabled={locked||!history.canRedo} onClick={redo}><Redo2 size={16}/> Redo</button><button className="text-button" disabled={locked||!dirty} onClick={reset}><RotateCcw size={15}/> Reset</button><span className="toolbar-divider"/><button className="text-button" disabled={locked} onClick={exportSchema}><Download size={16}/> Export</button><button className="text-button" onClick={() => setRaw(v => !v)}><Braces size={17}/>{raw ? 'Tree view' : 'View JSON'}</button></div></div>
      <div className="schema-workspace">
        {raw ? <section className="panel json-panel"><div className="panel-heading"><h2><Braces size={21}/> JSON Schema</h2></div><pre>{JSON.stringify(schema,null,2)}</pre></section> : <SchemaTree key={result.serial} root={root} selected={selectedField?.id ?? '#'} onSelect={history.select} onAction={setEditRequest} disabled={locked} reveal={reveal}/>}
        <FieldInspector key={`${result.serial}:${selectedField?.id}`} field={selectedField} details={details} onDetails={()=>openDetails()} onSave={()=>void persist()} saving={saving} saveDisabled={stale||typeof schema!=='object'||savedCurrent} saved={saved?.config??null} savedCurrent={savedCurrent} saveError={saveError} dirty={dirty} onReset={reset} onExport={exportSchema} disabled={locked} onAction={setEditRequest} onEdit={(patch, required) => {if (selectedField && schema!==null && !locked && !savingRef.current) history.commit({schema:updateField(schema,selectedField,patch,required),selected:selectedField.id})}}/>
      </div>
      {detailsOpen&&<SourceConfigDetailsDialog details={details} saveOnApply={saveOnApply} onApply={applyDetails} onClose={()=>setDetailsOpen(false)}/>}
      {editRequest&&<SchemaEditDialog key={`${editRequest.action}:${editRequest.field.id}`} request={editRequest} schema={schema} onClose={()=>setEditRequest(null)} onCommit={commit}/>}
    </> : <section className="panel welcome-state"><div className="empty-mark"><Layers size={34} strokeWidth={1.4}/></div><h2>{busy ? 'Inferring the source schema' : 'Start with a source dataset'}</h2><p>{busy ? 'Retrieving JSON records and discovering their structure.' : 'Choose an NDJSON dataset and infer its structure. Objects, arrays and field constraints will appear here.'}</p></section>}
  </div>
}

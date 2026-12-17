import { useEffect, useMemo, useRef, useState } from 'react'
import { Layers, FileJson, Minus, Plus, CheckCircle2, Info, LoaderCircle, AlertCircle, RefreshCw, Braces, X, Undo2, Redo2, RotateCcw, Download, FolderOpen } from 'lucide-react'
import type { SourceFile, SourceConfigDetails, SavedSourceConfig, SourceConfigCreate } from '../types/schema'
import { inferSourceSchema, listSources, createSourceConfig, createSourceConfigVersion, getSourceConfig, ApiError } from '../services/sourceApi'
import { buildTree, flattenTree, updateField } from '../utils/schema'
import SchemaTree from '../components/schema/SchemaTree'
import FieldInspector from '../components/schema/FieldInspector'
import SchemaEditDialog from '../components/schema/SchemaEditDialog'
import SourceConfigDetailsDialog from '../components/schema/SourceConfigDetailsDialog'
import SavedConfigurations from '../components/schema/SavedConfigurations'
import VersionHistory from '../components/schema/VersionHistory'
import {configSnapshot, savedSnapshot} from '../utils/configSnapshot'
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
  const [tab,setTab]=useState<'editor'|'saved'>('editor')
  const [openingId,setOpeningId]=useState<string|null>(null)
  const [loadError,setLoadError]=useState('')
  const [refreshToken,setRefreshToken]=useState(0)
  const [latestVersion,setLatestVersion]=useState(0)
  const [historical,setHistorical]=useState(false)
  const [changeNote,setChangeNote]=useState('')
  const [conflict,setConflict]=useState(false)
  const operationRef=useRef(false)
  const [saving,setSaving]=useState(false)
  const [saveError,setSaveError]=useState('')
  const [saved,setSaved]=useState<{config:SavedSourceConfig; snapshot:string}|null>(null)
  const savingRef=useRef(false)
  const saveController=useRef<AbortController|null>(null)
  const locked=busy||saving||openingId!==null
  const editLocked=locked||historical
  const snapshot=configSnapshot(details,schema)
  const savedCurrent=saved!==null&&saved.snapshot===snapshot
  const newerAvailable=!!saved&&latestVersion>saved.config.version&&!historical
  const hasUnsavedDraft=saved ? !savedCurrent : schema!==null||!!(details.name||details.description)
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
  const stale = !saved && result !== null && (result.key !== key || result.limit !== limit)
  function reload() { setListError(''); setListing(true); setRevision(n => n + 1) }
  async function infer() {
    if (!key || operationRef.current || savingRef.current || !Number.isInteger(limit) || limit < 1 || limit > 100) return
    if (hasUnsavedDraft && !window.confirm('Replace the current draft, including its name, description and schema edits, with a newly inferred schema?')) return
    controller.current?.abort()
    const abort = new AbortController(); controller.current = abort
    operationRef.current=true;setBusy(true); setError('');setLoadError('')
    try {
      const output = await inferSourceSchema(key, limit, abort.signal)
      if (abort.signal.aborted) return
      history.initialize(output); setReveal(null);setRaw(false)
      setDetails({name:'',description:''});setDetailsOpen(false);setSaved(null);setSaveError('');setSaveOnApply(false);setHistorical(false);setLatestVersion(0);setChangeNote('');setConflict(false)
      setResult({key, limit, serial: ++serial.current})
    } catch (e) { if (!abort.signal.aborted) setError(e instanceof Error ? e.message : 'Schema inference failed.') }
    finally { operationRef.current=false;if (!abort.signal.aborted) setBusy(false) }
  }
  function openDetails(forSave=false) { if(editLocked||savingRef.current)return; setSaveOnApply(forSave);setDetailsOpen(true) }
  function installLoaded(config:SavedSourceConfig, latest=config.version, readOnly=false) {
    history.initialize(config.schema)
    setDetails({name:config.name,description:config.description})
    setSaved({config,snapshot:savedSnapshot(config)})
    setLatestVersion(Math.max(config.version,latest));setHistorical(readOnly)
    setChangeNote('');setConflict(false);setSaveError('');setLoadError('');setError('')
    setReveal(null);setRaw(false);setEditRequest(null);setDetailsOpen(false);setSaveOnApply(false)
    setResult({key:'',limit:0,serial:++serial.current})
    setTab('editor')
  }
  async function load(id:string,version?:number,knownLatest?:number) {
    if(operationRef.current||savingRef.current)return
    if(hasUnsavedDraft&&!window.confirm('Discard the current unsaved draft and load the selected configuration?'))return
    operationRef.current=true;setOpeningId(id);setLoadError('')
    controller.current?.abort();const abort=new AbortController();controller.current=abort
    try {
      const config=await getSourceConfig(id,version,abort.signal)
      if(!abort.signal.aborted)installLoaded(config,knownLatest??config.version,knownLatest!==undefined&&config.version<knownLatest)
    } catch(e) { if(!abort.signal.aborted)setLoadError(e instanceof Error?e.message:'Unable to load configuration.') }
    finally {operationRef.current=false;if(!abort.signal.aborted)setOpeningId(null)}
  }
  function newConfiguration() {
    if(operationRef.current||savingRef.current)return
    if(hasUnsavedDraft&&!window.confirm('Discard the current unsaved draft and start a new configuration?'))return
    history.clear();setSaved(null);setResult(null);setDetails({name:'',description:''});setChangeNote('');setHistorical(false);setLatestVersion(0);setSaveError('');setConflict(false);setLoadError('');setError('');setRaw(false);setReveal(null);setEditRequest(null);setDetailsOpen(false);setSaveOnApply(false);setTab('editor')
  }
  async function persist(metadata:SourceConfigDetails=details,mode:'normal'|'copy'|'restore'='normal') {
    if(operationRef.current||savingRef.current||schema===null||typeof schema!=='object'||stale)return
    if(mode==='normal'&&historical)return
    const name=metadata.name.trim(),description=metadata.description
    if(!name){openDetails(true);return}
    if(name.length>100||description.length>2000||changeNote.length>1000){setSaveError('Check configuration name, description and revision note lengths.');return}
    const payload:SourceConfigCreate={name,description,schema}
    const sentSnapshot=configSnapshot(payload,schema)
    const revisionSave=!!saved&&mode!=='copy'
    if(mode==='normal'&&saved?.snapshot===sentSnapshot)return
    if(mode==='copy'&&!window.confirm('Save this schema as a separate configuration with a new UUID and version 1?'))return
    if(mode==='restore'&&(!saved||!historical||latestVersion<=saved.config.version||!window.confirm(`Restore v${saved.config.version} as a new revision after v${latestVersion}? Existing versions will remain unchanged.`)))return
    if(mode==='normal'&&saved&&latestVersion>saved.config.version){setConflict(true);setSaveError('A newer version is available. Reload the latest configuration or save this draft as a new configuration.');return}
    if(!revisionSave&&saveError&&!window.confirm('If an earlier create request succeeded but its response was lost, retrying may create a duplicate. Continue creating a new configuration?'))return
    savingRef.current=true
    const abort=new AbortController();saveController.current=abort
    setSaving(true);setSaveError('');setConflict(false)
    try {
      const base=mode==='restore'?latestVersion:saved?.config.version
      const config=revisionSave&&saved&&base!==undefined
        ?await createSourceConfigVersion(saved.config.source_id,{...payload,base_version:base,change_note:mode==='restore'?(changeNote.trim()||`Restored v${saved.config.version}`):changeNote.trim()},abort.signal)
        :await createSourceConfig(payload,abort.signal)
      if(!abort.signal.aborted){
        if(mode==='restore')installLoaded(config)
        else {setSaved({config,snapshot:savedSnapshot(config)});setDetails({name:config.name,description:config.description});setHistorical(false);setLatestVersion(config.version);setChangeNote('')}
        setRefreshToken(v=>v+1)
      }
    } catch(e) {
      if(!abort.signal.aborted){setSaveError(e instanceof Error?e.message:'Unable to confirm the save.');if(revisionSave&&e instanceof ApiError&&e.status===409){setConflict(true);setRefreshToken(v=>v+1)}}
    } finally {
      savingRef.current=false
      if(!abort.signal.aborted)setSaving(false)
    }
  }
  function applyDetails(metadata:SourceConfigDetails) {setDetails(metadata); if(saveOnApply)void persist(metadata)}
  function commit(edit:EditResult) {
    if(editLocked||savingRef.current)return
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
  function reset() { if(!editLocked&&dirty&&window.confirm('Restore the schema at the start of this editor session? You can undo this operation.')) {history.reset();setReveal(old=>({id:'#',serial:(old?.serial??0)+1}))} }
  return <div className="source-page">
    <div className="page-title"><h1>Source Configuration</h1><p>Create, manage and evolve reusable source data contracts.</p></div>
    <div className="source-tabs" aria-label="Source configuration views"><button className={tab==='editor'?'active':''} aria-pressed={tab==='editor'} disabled={locked} onClick={()=>setTab('editor')}><Layers size={17}/> Schema Editor{hasUnsavedDraft&&<span className="draft-dot" title="Unsaved draft"/>}</button><button className={tab==='saved'?'active':''} aria-pressed={tab==='saved'} disabled={locked} onClick={()=>{setLoadError('');setTab('saved')}}><FolderOpen size={17}/> Saved Configurations</button></div>
    {tab==='saved'?<SavedConfigurations onOpen={id=>void load(id)} onNew={newConfiguration} busy={locked} openingId={openingId} openError={loadError} refreshToken={refreshToken}/>:<>
    {saved?<section className="panel loaded-config"><div className="loaded-config-title"><FileJson size={24}/><div><span className="field-label">Loaded configuration</span><h2>{saved.config.name}</h2><code>{saved.config.source_id}</code></div></div><div className="loaded-config-actions"><span className="version-chip">v{saved.config.version}</span>{historical&&<span className="muted">Historical snapshot</span>}<button className="button outline compact" disabled={locked} onClick={newConfiguration}><Plus size={16}/> New from dataset</button></div></section>:
    <section className="panel inference-toolbar" aria-label="Schema inference controls">
      <div className="dataset-control"><label htmlFor="dataset">Dataset</label><div className="dataset-input"><FileJson size={18}/><select id="dataset" value={key} disabled={locked || listing || !files.length} onChange={e => setKey(e.target.value)}>{!files.length && <option value="">{listing ? 'Loading datasets…' : 'No NDJSON datasets found'}</option>}{files.map(f => <option key={f.key} value={f.key}>{f.name}</option>)}</select><button className="icon-button" aria-label="Refresh datasets" title="Refresh datasets" disabled={listing || locked} onClick={reload}><RefreshCw size={16} className={listing ? 'spin' : ''}/></button></div></div>
      <div className="sample-control"><label htmlFor="sample">Sample count <Info size={14} aria-label="First N records, maximum 100"/></label><div className="stepper"><button disabled={locked || limit <= 1} onClick={() => setLimit(n => Math.max(1,n-1))} aria-label="Decrease sample count"><Minus size={16}/></button><input id="sample" type="number" min={1} max={100} value={limit || ''} disabled={locked} onChange={e => {const v=e.target.valueAsNumber;setLimit(Number.isFinite(v) ? v : 0)}} onBlur={() => setLimit(n => Math.min(100,Math.max(1,Math.trunc(n))))}/><button disabled={locked || limit >= 100} onClick={() => setLimit(n => Math.min(100,n+1))} aria-label="Increase sample count"><Plus size={16}/></button></div></div>
      <button className="button primary infer-button" disabled={!key || locked || listing || !Number.isInteger(limit) || limit < 1 || limit > 100} onClick={infer}>{busy ? <LoaderCircle size={21} className="spin"/> : <Layers size={22}/>} {busy ? 'Inferring…' : 'Infer Schema'}</button>
      <div className="toolbar-status" role="status">{busy ? <><LoaderCircle size={18} className="spin"/> Reading source data</> : result ? <><CheckCircle2 size={20}/><span><strong>Schema inferred</strong><small>Requested: {result.limit} records</small></span></> : <span className="muted">Ready to infer</span>}</div>
    </section>}
    {(listError&&!saved || error || loadError) && <div className="error-banner" role="alert"><AlertCircle size={19}/><span>{loadError || error || listError}</span><button className="icon-button" aria-label="Dismiss error" onClick={() => {setListError('');setError('');setLoadError('')}}><X size={17}/></button></div>}
    {schema !== null && root && result ? <>
      <div className={`notice ${stale||historical||conflict||newerAvailable?'notice-stale':''}`}><Info size={20}/><span>{stale?`Showing the previous result for ${result.key}. Infer again to apply the current selection.`:saving?'Writing SourceConfig to S3…':historical?`Viewing immutable v${saved?.config.version}. Restore it as a new revision or create an independent copy.`:conflict?'A newer revision or storage conflict was detected. Your draft is retained.':newerAvailable?`A newer revision (v${latestVersion}) is available. Reload it before saving a new version.`:savedCurrent?'This configuration has been saved to S3.':saved?'Unsaved changes. Save new version to keep the same configuration ID.':(dirty||hasDetails)?'Configuration changes are in memory. Nothing has been confirmed saved.':'Inferred schema is currently in memory. Review and edit before saving.'}</span><span className={`status-tag ${savedCurrent&&!historical&&!conflict&&!newerAvailable?'status-saved':''}`}>{saving?'Saving…':historical?'Read-only':conflict?'Conflict':newerAvailable?'Newer revision':savedCurrent?'Saved · v'+saved?.config.version:hasUnsavedDraft?'Unsaved draft':'Not persisted'}</span></div>
      {saved&&<VersionHistory key={saved.config.source_id} sourceId={saved.config.source_id} loadedVersion={saved.config.version} refreshToken={refreshToken} disabled={locked} onOpen={(version,latest)=>void load(saved.config.source_id,version,latest)} onLatest={setLatestVersion}/>}
      <div className="result-toolbar"><span className="muted result-source">{saved?`SourceConfig · v${saved.config.version}`:result.key}</span><div className="revision-actions"><button className="text-button" title="Undo last schema change" disabled={editLocked||!history.canUndo} onClick={undo}><Undo2 size={16}/> Undo</button><button className="text-button" title="Redo schema change" disabled={editLocked||!history.canRedo} onClick={redo}><Redo2 size={16}/> Redo</button><button className="text-button" disabled={editLocked||!dirty} onClick={reset}><RotateCcw size={15}/> Reset</button><span className="toolbar-divider"/><button className="text-button" disabled={locked} onClick={exportSchema}><Download size={16}/> Export</button><button className="text-button" onClick={() => setRaw(v => !v)}><Braces size={17}/>{raw ? 'Tree view' : 'View JSON'}</button></div></div>
      <div className="schema-workspace">
        {raw ? <section className="panel json-panel"><div className="panel-heading"><h2><Braces size={21}/> JSON Schema</h2></div><pre>{JSON.stringify(schema,null,2)}</pre></section> : <SchemaTree key={result.serial} root={root} selected={selectedField?.id ?? '#'} onSelect={history.select} onAction={setEditRequest} disabled={editLocked} reveal={reveal}/>}
        <FieldInspector key={`${result.serial}:${selectedField?.id}`} field={selectedField} details={details} onDetails={()=>openDetails()} onSave={()=>void persist()} onCopy={()=>void persist(details,'copy')} onRestore={()=>void persist(details,'restore')} onReloadLatest={()=>{if(saved)void load(saved.config.source_id)}} saving={saving} saveDisabled={stale||typeof schema!=='object'||savedCurrent||conflict||(!!saved&&latestVersion>saved.config.version)} saved={saved?.config??null} savedCurrent={savedCurrent} saveError={saveError} conflict={conflict} historical={historical} latestVersion={latestVersion} changeNote={changeNote} onChangeNote={setChangeNote} dirty={dirty} onReset={reset} onExport={exportSchema} disabled={editLocked} actionsDisabled={locked} onAction={setEditRequest} onEdit={(patch, required) => {if (selectedField && schema!==null && !editLocked && !savingRef.current) history.commit({schema:updateField(schema,selectedField,patch,required),selected:selectedField.id})}}/>
      </div>
      {detailsOpen&&<SourceConfigDetailsDialog details={details} saveOnApply={saveOnApply} onApply={applyDetails} onClose={()=>setDetailsOpen(false)}/>}
      {editRequest&&!historical&&<SchemaEditDialog key={`${editRequest.action}:${editRequest.field.id}`} request={editRequest} schema={schema} onClose={()=>setEditRequest(null)} onCommit={commit}/>}
    </> : <section className="panel welcome-state"><div className="empty-mark"><Layers size={34} strokeWidth={1.4}/></div><h2>{busy ? 'Inferring the source schema' : 'Start with a source dataset'}</h2><p>{busy ? 'Retrieving JSON records and discovering their structure.' : 'Choose an NDJSON dataset and infer its structure. Objects, arrays and field constraints will appear here.'}</p></section>}
    </>}
  </div>
}

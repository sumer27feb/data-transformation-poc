import { useEffect, useMemo, useRef, useState } from 'react'
import { Layers, FileJson, Plus, Info, LoaderCircle, AlertCircle, RefreshCw, Braces, X, Undo2, Redo2, RotateCcw, Download, FolderOpen } from 'lucide-react'
import type { SchemaObject, TargetTemplate, TargetConfigDetails, SavedTargetConfig, TargetConfigCreate } from '../types/schema'
import { validateTargetSchema, listTargetTemplates, createTargetConfig, createTargetConfigVersion, getTargetConfig } from '../services/targetApi'
import { ApiError } from '../services/sourceApi'
import { buildTree, flattenTree, updateField, replaceConstraints } from '../utils/schema'
import SchemaTree from '../components/schema/SchemaTree'
import FieldInspector from '../components/schema/FieldInspector'
import SchemaEditDialog from '../components/schema/SchemaEditDialog'
import TargetConfigDetailsDialog from '../components/schema/SourceConfigDetailsDialog'
import { constraintKeywords } from '../utils/targetConstraints'
import SavedConfigurations from '../components/schema/SavedConfigurations'
import VersionHistory from '../components/schema/VersionHistory'
import {configSnapshot, savedSnapshot} from '../utils/configSnapshot'
import {useSchemaHistory} from '../hooks/useSchemaHistory'
import type {EditRequest,EditResult} from '../utils/schema'

export default function TargetConfiguration() {
  const [templates, setTemplates] = useState<TargetTemplate[]>([])
  const [templateId, setTemplateId] = useState('')
  const [templateError, setTemplateError] = useState('')
  const [templateLoading, setTemplateLoading] = useState(true)
  const [revision,setRevision] = useState(0)
  const importInput = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const history=useSchemaHistory()
  const {schema,selected,dirty}=history
  const [details,setDetails]=useState<TargetConfigDetails>({name:'',description:''})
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
  const [saved,setSaved]=useState<{config:SavedTargetConfig; snapshot:string}|null>(null)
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
  const [result, setResult] = useState<{label: string; serial: number} | null>(null)
  const [raw, setRaw] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const serial = useRef(0)
  useEffect(() => {
    const abort = new AbortController()
    listTargetTemplates(abort.signal).then(data => {
      if (!abort.signal.aborted) {setTemplates(data);setTemplateId(old=>data.some(t=>t.template_id===old)?old:data[0]?.template_id??'')}
    }).catch(e=>{if(!abort.signal.aborted)setTemplateError(e instanceof Error?e.message:'Unable to load templates.')})
      .finally(()=>{if(!abort.signal.aborted)setTemplateLoading(false)})
    return ()=>abort.abort()
  },[revision])
  useEffect(() => () => {controller.current?.abort();saveController.current?.abort()}, [])
  const root = useMemo(() => schema === null ? null : buildTree(schema), [schema])
  const selectedField = root ? flattenTree(root).find(n => n.id === selected) ?? root : undefined
  function startDraft(output: unknown, label:string, metadata:TargetConfigDetails={name:'',description:''}) {
    if(typeof output!=='object'||output===null||Array.isArray(output))throw new Error('Expected an object JSON Schema.')
    history.initialize(output as SchemaObject);setReveal(null);setRaw(false);setDetails(metadata);setSaved(null)
    setDetailsOpen(false);setSaveError('');setSaveOnApply(false);setHistorical(false);setLatestVersion(0)
    setChangeNote('');setConflict(false);setError('');setLoadError('');setEditRequest(null)
    setResult({label,serial:++serial.current});setTab('editor')
  }
  async function importSchema(file:File) {
    if(operationRef.current||savingRef.current)return
    if(hasUnsavedDraft&&!window.confirm('Discard the unsaved draft and import a new schema?'))return
    operationRef.current=true;setBusy(true);setError('')
    const abort=new AbortController();controller.current=abort
    try{
      if(file.size>2_000_000)throw new Error('Choose a JSON Schema file smaller than 2 MB.')
      const output=await validateTargetSchema(JSON.parse(await file.text()),abort.signal)
      if(!abort.signal.aborted)startDraft(output,file.name)
    }catch(e){if(!abort.signal.aborted)setError(e instanceof Error?e.message:'Schema import failed.')}
    finally{operationRef.current=false;if(!abort.signal.aborted)setBusy(false)}
  }
  function useTemplate(){
    const template=templates.find(t=>t.template_id===templateId)
    if(!template||locked)return
    if(hasUnsavedDraft&&!window.confirm('Discard the unsaved draft and start from this template?'))return
    startDraft(structuredClone(template.schema),template.name,{name:template.name,description:template.description})
  }
  function openDetails(forSave=false) { if(editLocked||savingRef.current)return; setSaveOnApply(forSave);setDetailsOpen(true) }
  function installLoaded(config:SavedTargetConfig, latest=config.version, readOnly=false) {
    history.initialize(config.schema)
    setDetails({name:config.name,description:config.description})
    setSaved({config,snapshot:savedSnapshot(config)})
    setLatestVersion(Math.max(config.version,latest));setHistorical(readOnly)
    setChangeNote('');setConflict(false);setSaveError('');setLoadError('');setError('')
    setReveal(null);setRaw(false);setEditRequest(null);setDetailsOpen(false);setSaveOnApply(false)
    setResult({label:config.name,serial:++serial.current})
    setTab('editor')
  }
  async function load(id:string,version?:number,knownLatest?:number) {
    if(operationRef.current||savingRef.current)return
    if(hasUnsavedDraft&&!window.confirm('Discard the current unsaved draft and load the selected configuration?'))return
    operationRef.current=true;setOpeningId(id);setLoadError('')
    controller.current?.abort();const abort=new AbortController();controller.current=abort
    try {
      const config=await getTargetConfig(id,version,abort.signal)
      if(!abort.signal.aborted)installLoaded(config,knownLatest??config.version,knownLatest!==undefined&&config.version<knownLatest)
    } catch(e) { if(!abort.signal.aborted)setLoadError(e instanceof Error?e.message:'Unable to load configuration.') }
    finally {operationRef.current=false;if(!abort.signal.aborted)setOpeningId(null)}
  }
  function newConfiguration() {
    if(operationRef.current||savingRef.current)return
    if(hasUnsavedDraft&&!window.confirm('Discard the current unsaved draft and start a new configuration?'))return
    startDraft({$schema:'https://json-schema.org/draft/2020-12/schema',type:'object',properties:{}},'Blank target')
  }
  async function persist(metadata:TargetConfigDetails=details,mode:'normal'|'copy'|'restore'='normal') {
    if(operationRef.current||savingRef.current||schema===null||typeof schema!=='object')return
    if(mode==='normal'&&historical)return
    const name=metadata.name.trim(),description=metadata.description
    if(!name){openDetails(true);return}
    if(name.length>100||description.length>2000||changeNote.length>1000){setSaveError('Check configuration name, description and revision note lengths.');return}
    const payload:TargetConfigCreate={name,description,schema}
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
        ?await createTargetConfigVersion(saved.config.target_id,{...payload,base_version:base,change_note:mode==='restore'?(changeNote.trim()||`Restored v${saved.config.version}`):changeNote.trim()},abort.signal)
        :await createTargetConfig(payload,abort.signal)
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
  function applyDetails(metadata:TargetConfigDetails) {setDetails(metadata); if(saveOnApply)void persist(metadata)}
  function commit(edit:EditResult) {
    if(editLocked||savingRef.current)return
    history.commit(edit)
    setReveal(old=>({id:edit.selected,serial:(old?.serial??0)+1}))
  }
  function exportSchema() {
    if(schema===null)return
    const url=URL.createObjectURL(new Blob([JSON.stringify(schema,null,2)+'\n'],{type:'application/json'}))
    const anchor=document.createElement('a');anchor.href=url;anchor.download='target-schema.json';anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  function revealSelection(id:string) { setReveal(old=>({id,serial:(old?.serial??0)+1})) }
  function undo() { if(history.canUndo){history.undo();revealSelection(history.undoSelection??'#')} }
  function redo() { if(history.canRedo){history.redo();revealSelection(history.redoSelection??'#')} }
  function reset() { if(!editLocked&&dirty&&window.confirm('Restore the schema at the start of this editor session? You can undo this operation.')) {history.reset();setReveal(old=>({id:'#',serial:(old?.serial??0)+1}))} }
  return <div className="source-page">
    <div className="page-title"><h1>Target Configuration</h1><p>Define, validate and version reusable output data contracts.</p></div>
    <div className="source-tabs" aria-label="Target configuration views"><button className={tab==='editor'?'active':''} aria-pressed={tab==='editor'} disabled={locked} onClick={()=>setTab('editor')}><Layers size={17}/> Schema Editor{hasUnsavedDraft&&<span className="draft-dot" title="Unsaved draft"/>}</button><button className={tab==='saved'?'active':''} aria-pressed={tab==='saved'} disabled={locked} onClick={()=>{setLoadError('');setTab('saved')}}><FolderOpen size={17}/> Saved Configurations</button></div>
    {tab==='saved'?<SavedConfigurations kind="target" onOpen={id=>void load(id)} onNew={newConfiguration} busy={locked} openingId={openingId} openError={loadError} refreshToken={refreshToken}/>:<>
    {saved&&<section className="panel loaded-config"><div className="loaded-config-title"><FileJson size={24}/><div><span className="field-label">Loaded configuration</span><h2>{saved.config.name}</h2><code>{saved.config.target_id}</code></div></div><span className="version-chip">v{saved.config.version}</span></section>}
    <section className="panel inference-toolbar target-toolbar" aria-label="Target schema controls">
      <button className="button outline compact" disabled={locked} onClick={newConfiguration}><Plus size={16}/> Blank schema</button>
      <button className="button outline compact" disabled={locked} onClick={()=>importInput.current?.click()}><FileJson size={17}/> Import JSON Schema</button>
      <input ref={importInput} type="file" hidden accept=".json,application/json" onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)void importSchema(file)}}/>
      <div className="dataset-control"><label htmlFor="target-template">Template library</label><div className="dataset-input"><select id="target-template" value={templateId} disabled={locked||templateLoading} onChange={e=>setTemplateId(e.target.value)}>{!templates.length&&<option value="">{templateLoading?'Loading templates…':'No templates available'}</option>}{templates.map(t=><option key={t.template_id} value={t.template_id}>{t.name}</option>)}</select><button className="icon-button" disabled={locked||templateLoading} aria-label="Refresh templates" onClick={()=>{setTemplateLoading(true);setTemplateError('');setRevision(v=>v+1)}}><RefreshCw size={16}/></button></div></div>
      <button className="button primary compact" disabled={locked||!templateId} onClick={useTemplate}>Use template</button>
      {busy&&<span className="toolbar-status"><LoaderCircle size={20} className="spin"/> Validating import…</span>}
    </section>
    {(templateError||error||loadError)&&<div className="error-banner" role="alert"><AlertCircle size={19}/><span>{loadError||error||templateError}</span><button className="icon-button" aria-label="Dismiss error" onClick={()=>{setTemplateError('');setError('');setLoadError('')}}><X size={17}/></button></div>}
    {schema !== null && root && result ? <>
      <div className={`notice ${historical||conflict||newerAvailable?'notice-stale':''}`}><Info size={20}/><span>{saving?'Writing TargetConfig to S3…':historical?`Viewing immutable v${saved?.config.version}. Restore it as a new revision or create an independent copy.`:conflict?'A newer revision or storage conflict was detected. Your draft is retained.':newerAvailable?`A newer revision (v${latestVersion}) is available. Reload it before saving a new version.`:savedCurrent?'This configuration has been saved to S3.':saved?'Unsaved changes. Save new version to keep the same configuration ID.':(dirty||hasDetails)?'Configuration changes are in memory. Nothing has been confirmed saved.':'Target schema is currently in memory. Review and edit before saving.'}</span><span className={`status-tag ${savedCurrent&&!historical&&!conflict&&!newerAvailable?'status-saved':''}`}>{saving?'Saving…':historical?'Read-only':conflict?'Conflict':newerAvailable?'Newer revision':savedCurrent?'Saved · v'+saved?.config.version:hasUnsavedDraft?'Unsaved draft':'Not persisted'}</span></div>
      {saved&&<VersionHistory kind="target" key={saved.config.target_id} sourceId={saved.config.target_id} loadedVersion={saved.config.version} refreshToken={refreshToken} disabled={locked} onOpen={(version,latest)=>void load(saved.config.target_id,version,latest)} onLatest={setLatestVersion}/>}
      <div className="result-toolbar"><span className="muted result-source">{saved?`TargetConfig · v${saved.config.version}`:result.label}</span><div className="revision-actions"><button className="text-button" title="Undo last schema change" disabled={editLocked||!history.canUndo} onClick={undo}><Undo2 size={16}/> Undo</button><button className="text-button" title="Redo schema change" disabled={editLocked||!history.canRedo} onClick={redo}><Redo2 size={16}/> Redo</button><button className="text-button" disabled={editLocked||!dirty} onClick={reset}><RotateCcw size={15}/> Reset</button><span className="toolbar-divider"/><button className="text-button" disabled={locked} onClick={exportSchema}><Download size={16}/> Export</button><button className="text-button" onClick={() => setRaw(v => !v)}><Braces size={17}/>{raw ? 'Tree view' : 'View JSON'}</button></div></div>
      <div className="schema-workspace">
        {raw ? <section className="panel json-panel"><div className="panel-heading"><h2><Braces size={21}/> JSON Schema</h2></div><pre>{JSON.stringify(schema,null,2)}</pre></section> : <SchemaTree kind="target" key={result.serial} root={root} selected={selectedField?.id ?? '#'} onSelect={history.select} onAction={setEditRequest} disabled={editLocked} reveal={reveal}/>}
        <FieldInspector kind="target" onConstraints={values=>{if(selectedField&&schema!==null&&!editLocked)history.commit({schema:replaceConstraints(schema,selectedField,constraintKeywords,values),selected:selectedField.id})}} key={`${result.serial}:${selectedField?.id}`} field={selectedField} details={details} onDetails={()=>openDetails()} onSave={()=>void persist()} onCopy={()=>void persist(details,'copy')} onRestore={()=>void persist(details,'restore')} onReloadLatest={()=>{if(saved)void load(saved.config.target_id)}} saving={saving} saveDisabled={typeof schema!=='object'||savedCurrent||conflict||(!!saved&&latestVersion>saved.config.version)} saved={saved?.config??null} savedCurrent={savedCurrent} saveError={saveError} conflict={conflict} historical={historical} latestVersion={latestVersion} changeNote={changeNote} onChangeNote={setChangeNote} dirty={dirty} onReset={reset} onExport={exportSchema} disabled={editLocked} actionsDisabled={locked} onAction={setEditRequest} onEdit={(patch, required) => {if (selectedField && schema!==null && !editLocked && !savingRef.current) history.commit({schema:updateField(schema,selectedField,patch,required),selected:selectedField.id})}}/>
      </div>
      {detailsOpen&&<TargetConfigDetailsDialog kind="target" details={details} saveOnApply={saveOnApply} onApply={applyDetails} onClose={()=>setDetailsOpen(false)}/>}
      {editRequest&&!historical&&<SchemaEditDialog key={`${editRequest.action}:${editRequest.field.id}`} request={editRequest} schema={schema} onClose={()=>setEditRequest(null)} onCommit={commit}/>}
    </> : <section className="panel welcome-state"><div className="empty-mark"><Layers size={34} strokeWidth={1.4}/></div><h2>{busy ? 'Validating target schema' : 'Define your target contract'}</h2><p>{busy ? 'Checking the imported JSON Schema.' : 'Start from a blank object, import a JSON Schema, or pick a template.'}</p></section>}
    </>}
  </div>
}

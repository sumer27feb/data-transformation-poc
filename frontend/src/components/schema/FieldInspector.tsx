import { useState } from 'react'
import { Tag, Copy, Check, Save, Undo2, Plus, Pencil, Trash2, SlidersHorizontal, Download, LoaderCircle, CheckCircle2, AlertCircle, History, RefreshCw } from 'lucide-react'
import type { FieldView, EditRequest } from '../../utils/schema'
import { allowsNull, schemaTypes, typeLabel, isProperty, isObjectContainer, isArrayContainer, canReplaceType } from '../../utils/schema'
import { configId } from '../../types/schema'
import TargetConstraints from './TargetConstraints'
import type { SchemaObject, SourceConfigDetails, SavedConfig } from '../../types/schema'

interface Props {
  kind?: 'source' | 'target'
  onConstraints?: (constraints: Record<string, unknown>) => void;
  details: SourceConfigDetails; onDetails:()=>void; field: FieldView | undefined;
  onEdit: (patch: Partial<SchemaObject>, required?: boolean) => void; dirty: boolean;
  onReset: () => void; onAction:(request:EditRequest)=>void; disabled:boolean;
  actionsDisabled:boolean; onExport:()=>void; onSave:()=>void; onCopy:()=>void;
  onRestore:()=>void; onReloadLatest:()=>void; saving:boolean; saveDisabled:boolean;
  saved:SavedConfig|null; savedCurrent:boolean; saveError:string; historical:boolean;
  latestVersion:number; conflict:boolean; changeNote:string; onChangeNote:(value:string)=>void;
}
export default function FieldInspector({ kind='source', onConstraints, field, details, onDetails, onEdit, dirty, onReset, onAction, disabled, actionsDisabled, onExport, onSave, onCopy, onRestore, onReloadLatest, saving, saveDisabled, saved, savedCurrent, saveError, historical, latestVersion, conflict, changeNote, onChangeNote }: Props) {
  const newerAvailable=!!saved&&latestVersion>saved.version
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState(false)
  const schema = field?.schema
  const object = typeof schema === 'object' ? schema : undefined
  const types = schema === undefined ? [] : schemaTypes(schema)
  const nullable = schema === undefined ? null : allowsNull(schema)
  const simple = !!object && !!types.length && !object.anyOf && !object.oneOf && !object.allOf && !('not' in object) && !('enum' in object) && !('const' in object) && !('$ref' in object)
  const primitives = ['string','integer','number','boolean']
  const nonNull = types.filter(t => t !== 'null')
  const editableType = simple && field?.id !== '#' && nonNull.every(t => primitives.includes(t)) && !object?.properties && object?.items === undefined
  function setTypes(next: string[]) { if (next.length) onEdit({type: next.length === 1 ? next[0] : next}) }
  async function copy() { if (!field) return; try { await navigator.clipboard.writeText(field.path); setCopied(true); setCopyError(false) } catch { setCopyError(true) } }
  return <aside className="inspector-stack">
    <section className="panel inspector"><div className="panel-heading"><h2><Tag size={21}/> Selected field</h2></div>
      {field && schema !== undefined ? <div className="inspector-body">
        <label className="field-label">Field path</label><div className="path-box"><code>{field.path}</code><button className="icon-button" aria-label="Copy field path" onClick={copy}>{copied ? <Check size={17}/> : <Copy size={17}/>}</button></div>{copyError && <small>Clipboard unavailable. Select the path to copy it.</small>}
        <div className="field-meta"><div><span className="field-label">Data type</span><span className="type-tag">{typeLabel(schema)}</span></div><div><span className="field-label">Parent</span><code className="parent-path">{field.parentPath ?? '—'}</code></div></div>
        <div className="inspector-actions">
          {isProperty(field)&&<button disabled={disabled} className="text-button" onClick={()=>onAction({action:'rename',field})}><Pencil size={15}/> Rename</button>}
          {isObjectContainer(field)&&<button disabled={disabled} className="text-button" onClick={()=>onAction({action:'add',field})}><Plus size={15}/> Add child</button>}
          {isArrayContainer(field)&&object?.items===undefined&&<button disabled={disabled} className="text-button" onClick={()=>onAction({action:'defineItems',field})}><Plus size={15}/> Define items</button>}
          {canReplaceType(field)&&<button disabled={disabled} className="text-button" onClick={()=>onAction({action:'replaceType',field})}><SlidersHorizontal size={15}/> Replace type</button>}
          {isProperty(field)&&<button disabled={disabled} className="text-button danger-text" onClick={()=>onAction({action:'remove',field})}><Trash2 size={15}/> Remove</button>}
        </div>
        <div className="edit-section"><h3>Field constraints</h3>
          {editableType && <fieldset className="type-options"><legend>Allowed non-null types</legend>{primitives.map(t => <label key={t}><input type="checkbox" checked={types.includes(t)} disabled={disabled || (types.length === 1 && types.includes(t))} onChange={e => setTypes(e.target.checked ? [...types,t] : types.filter(v => v !== t))}/>{t}</label>)}</fieldset>}
          <label className="constraint"><span>Nullable <small>Explicit null is allowed</small></span>{nullable === null ? <span className="muted">Undetermined</span> : <input type="checkbox" checked={nullable} disabled={disabled || (kind==='target' && field.id==='#') || !simple || (types.length === 1 && nullable)} onChange={e => setTypes(e.target.checked ? [...types,'null'] : types.filter(t => t !== 'null'))}/>}</label>
          <label className="constraint"><span>Required <small>Must be present in its parent object</small></span>{field.required === null ? <span className="muted">N/A</span> : <input type="checkbox" checked={field.required} disabled={disabled} onChange={e => onEdit({}, e.target.checked)}/>}</label>
          {object && <label className="description-label">Description<textarea placeholder="Add an optional business description…" value={object.description ?? ''} disabled={disabled} onChange={e => onEdit({description: e.target.value})} rows={3}/></label>}
        {kind==='target' && object && onConstraints && <TargetConstraints schema={object} disabled={disabled} onApply={onConstraints}/>}
        </div><p className="field-note">Review field constraints before using this schema as a {kind} contract.</p>
      </div> : <div className="empty-small">Select a field to inspect its schema.</div>}
    </section>
    <section className="panel persistence"><div className="panel-heading"><h2><Save size={21}/> Persist configuration</h2></div><div className="inspector-body">
      <div className="config-summary"><span className="field-label">Configuration name</span><strong>{details.name || 'Untitled configuration'}</strong><span className="field-label">Description</span><p>{details.description || 'No description added.'}</p></div>
      {!historical&&<button className="button outline full" disabled={disabled} onClick={onDetails}><Pencil size={17}/> {details.name ? 'Edit configuration details' : 'Name configuration'}</button>}
      <p className="config-persist-note">{saving?'Writing configuration to S3…':historical?'This snapshot is read-only. Restore it as a new revision, or save an independent copy.':conflict||newerAvailable?'A newer version may exist. Reload the latest version before revising, or create a separate configuration.':savedCurrent?'The current configuration is persisted.':saved?'Save a new version under the same UUID. The previous artifact remains unchanged.':'The backend assigns an ID, version and timestamps on save.'}</p>
      {saveError&&<div className="save-error" role="alert"><AlertCircle size={17}/><div><strong>{conflict?'Version conflict':'Save not confirmed'}</strong><p>{saveError}</p><small>{conflict?'The draft is retained. Reload the latest version or save an independent copy.':saved?'Your draft is retained. Check version history if the previous request may have succeeded.':'Your draft is retained. Retrying creation may create a duplicate if the previous write succeeded.'}</small></div></div>}
      {saved&&<div className="saved-config" role="status"><div className="saved-heading"><CheckCircle2 size={18}/><strong>{historical?'Saved snapshot':savedCurrent?'Saved to S3':'Loaded base revision'}</strong><span className="saved-version">v{saved.version}</span></div><dl><dt>Configuration ID</dt><dd><code>{configId(saved)}</code></dd><dt>Created (UTC)</dt><dd><time dateTime={saved.created_at}>{new Date(saved.created_at).toISOString().replace('T',' ').replace('Z',' UTC')}</time></dd><dt>Revision saved (UTC)</dt><dd><time dateTime={saved.updated_at}>{new Date(saved.updated_at).toISOString().replace('T',' ').replace('Z',' UTC')}</time></dd>{saved.parent_version!=null&&<><dt>Parent version</dt><dd>v{saved.parent_version}</dd></>}{saved.change_note&&<><dt>Revision note</dt><dd>{saved.change_note}</dd></>}</dl></div>}
      {saved&&(historical||!savedCurrent)&&<label className="revision-note-label">Revision note <span className="muted">(optional)</span><textarea rows={3} maxLength={1000} value={changeNote} disabled={actionsDisabled} onChange={e=>onChangeNote(e.target.value)} placeholder={historical?`Restored v${saved.version}`:'Describe what changed…'}/><small>{changeNote.length}/1000</small></label>}
      {historical?<button className="button primary full save-config-button" disabled={actionsDisabled||!newerAvailable||conflict} onClick={onRestore}>{saving?<LoaderCircle size={18} className="spin"/>:<History size={18}/>} {saving?'Saving…':'Restore as new version'}</button>:<button className="button primary full save-config-button" disabled={disabled||saveDisabled} onClick={onSave}>{saving?<LoaderCircle size={18} className="spin"/>:savedCurrent?<CheckCircle2 size={18}/>:<Save size={18}/>} {saving?'Saving…':savedCurrent?'Saved':saved?'Save New Version':kind==='target'?'Save TargetConfig':'Save SourceConfig'}</button>}
      {saved&&<div className="secondary-save-actions"><button className="button outline full" disabled={actionsDisabled} onClick={onCopy}><Copy size={16}/> Save as New Configuration</button>{(historical||conflict||newerAvailable)&&<button className="button outline full" disabled={actionsDisabled} onClick={onReloadLatest}><RefreshCw size={16}/> Load Latest Version</button>}</div>}
      <button className="text-button reset-button" disabled={actionsDisabled} onClick={onExport}><Download size={16}/> Export JSON Schema</button>{dirty && !historical&&<button className="text-button reset-button" disabled={disabled} onClick={onReset}><Undo2 size={16}/> Reset to initial schema</button>}
    </div></section>
  </aside>
}

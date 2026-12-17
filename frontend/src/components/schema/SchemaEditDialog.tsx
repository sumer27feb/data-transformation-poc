import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { X, Plus, Pencil, Copy, Trash2, SlidersHorizontal } from 'lucide-react'
import type { EditRequest, EditResult, EditableType } from '../../utils/schema'
import { addProperty, renameProperty, removeProperty, replaceFieldType, defineArrayItems, editableTypes, makeSchema, schemaTypes } from '../../utils/schema'
import type { JSONSchema } from '../../types/schema'

const actions = {
  add:{title:'Add field',verb:'Add field',Icon:Plus}, rename:{title:'Rename field',verb:'Rename',Icon:Pencil},
  duplicate:{title:'Duplicate field',verb:'Duplicate',Icon:Copy}, remove:{title:'Remove field',verb:'Remove field',Icon:Trash2},
  replaceType:{title:'Replace data type',verb:'Replace type',Icon:SlidersHorizontal}, defineItems:{title:'Define array items',verb:'Define items',Icon:Plus},
}
export default function SchemaEditDialog({request, schema, onClose, onCommit}: {request:EditRequest;schema:JSONSchema;onClose:()=>void;onCommit:(edit:EditResult)=>void}) {
  const {action,field}=request
  const dialog=useRef<HTMLDialogElement>(null)
  const [name,setName]=useState(action==='rename'?field.name:action==='duplicate'?`${field.name}_copy`:'')
  const [type,setType]=useState<EditableType>(() => {
    const current=schemaTypes(field.schema).find(t=>t!=='null')
    return action==='replaceType' && editableTypes.includes(current as EditableType) ? current as EditableType : 'string'
  })
  const [itemType,setItemType]=useState<EditableType>('string')
  const [nullable,setNullable]=useState(action==='replaceType' && schemaTypes(field.schema).includes('null'))
  const [required,setRequired]=useState(false)
  const [error,setError]=useState('')
  const [confirmed,setConfirmed]=useState(false)
  useEffect(()=>{const el=dialog.current;if(el && !el.open) el.showModal();return ()=>{if(el?.open)el.close()}},[])
  const {title,verb,Icon}=actions[action]
  const naming=action==='add'||action==='rename'||action==='duplicate'
  const typing=action==='add'||action==='replaceType'||action==='defineItems'
  function submit(e:FormEvent) {
    e.preventDefault();setError('')
    if(action==='replaceType'&&!confirmed)return
    try {
      let edit:EditResult
      const value=makeSchema(type,nullable,itemType)
      if(action==='add')edit=addProperty(schema,field,name,value,required)
      else if(action==='rename'||action==='duplicate')edit=renameProperty(schema,field,name,action==='duplicate')
      else if(action==='remove')edit=removeProperty(schema,field)
      else if(action==='replaceType')edit=replaceFieldType(schema,field,value)
      else edit=defineArrayItems(schema,field,value)
      onCommit(edit);onClose()
    }catch(e){setError(e instanceof Error?e.message:'Unable to edit schema.')}
  }
  return <dialog className="edit-dialog" ref={dialog} onCancel={e=>{e.preventDefault();onClose()}} aria-labelledby="edit-title">
    <form onSubmit={submit}>
      <div className="panel-heading"><h2 id="edit-title"><Icon size={21}/>{title}</h2><button type="button" className="icon-button" onClick={onClose} aria-label="Close dialog"><X size={20}/></button></div>
      <div className="dialog-body">
        <span className="field-label">{action==='add'?'Parent object':'Schema location'}</span><code className="dialog-path">{field.path}</code>
        {naming&&<label className="editor-label">Field name<input value={name} onChange={e=>setName(e.target.value)} required autoFocus placeholder="e.g. referenceId"/></label>}
        {typing&&<><label className="editor-label">{action==='defineItems'?'Item data type':'Data type'}<select value={type} onChange={e=>setType(e.target.value as EditableType)}>{editableTypes.map(t=><option key={t}>{t}</option>)}</select></label>
          {type==='array'&&<label className="editor-label">Array item type<select value={itemType} onChange={e=>setItemType(e.target.value as EditableType)}>{editableTypes.map(t=><option key={t}>{t}</option>)}</select></label>}
          <label className="constraint"><span>Nullable <small>Allow an explicit null value</small></span><input type="checkbox" checked={type==='null'||nullable} disabled={type==='null'} onChange={e=>setNullable(e.target.checked)}/></label>
          {action==='add'&&<label className="constraint"><span>Required <small>Must be present in the parent object</small></span><input type="checkbox" checked={required} onChange={e=>setRequired(e.target.checked)}/></label>}
        </>}
        {action==='remove'&&<p className="dialog-warning">Remove this property, its descendants and its required entry? This edits the schema only. It does not delete data from S3. Undo is available.</p>}
        {action==='replaceType'&&<><p className="dialog-warning">Replacing the type rebuilds this schema node and removes its existing children and validation constraints. Descriptive annotations and the parent's required status are preserved.</p><label className="confirm-line"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> I understand the existing structure will be replaced.</label></>}
        {action==='duplicate'&&<p className="field-note">Copies the complete field schema and its required status into the same object.</p>}
        {error&&<p role="alert" className="dialog-error">{error}</p>}
      </div>
      <div className="dialog-footer"><button type="button" className="button outline" onClick={onClose}>Cancel</button><button className={`button ${action==='remove'?'danger':'primary'}`} disabled={(naming&&!name.trim())||(action==='replaceType'&&!confirmed)} type="submit">{verb}</button></div>
    </form>
  </dialog>
}

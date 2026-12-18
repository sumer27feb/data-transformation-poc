import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Save, X } from 'lucide-react'
import type { SourceConfigDetails } from '../../types/schema'

interface Props {
  kind?: 'source' | 'target'
  details: SourceConfigDetails
  saveOnApply?: boolean
  onApply: (details: SourceConfigDetails) => void
  onClose: () => void
}

export default function SourceConfigDetailsDialog({ kind='source', details, saveOnApply=false, onApply, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [name, setName] = useState(details.name)
  const [description, setDescription] = useState(details.description)
  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    return () => { if (element?.open) element.close() }
  }, [])

  function submit(event: FormEvent) {
    event.preventDefault()
    const trimmedName = name.trim()
    if (!trimmedName || trimmedName.length > 100 || description.trim().length > 2000) return
    onApply({ name: trimmedName, description: description.trim() })
    onClose()
  }

  return <dialog ref={dialog} className="edit-dialog config-details-dialog" aria-labelledby="config-details-title" onCancel={event => { event.preventDefault(); onClose() }}>
    <form onSubmit={submit}>
      <div className="panel-heading"><h2 id="config-details-title"><Save size={21}/> {kind === 'target' ? 'TargetConfig' : 'SourceConfig'} details</h2><button type="button" className="icon-button" onClick={onClose} aria-label="Close dialog"><X size={20}/></button></div>
      <div className="dialog-body">
        <p className="field-note">Give this reusable {kind} data contract a descriptive name.</p>
        <label className="editor-label">Configuration name <span className="required-mark">*</span><input autoFocus required maxLength={100} value={name} onChange={event => setName(event.target.value)} placeholder="e.g. Enterprise Patient Schema" /></label>
        <div className="config-name-hint"><span>Required · 100 characters maximum</span><span>{name.length}/100</span></div>
        <label className="editor-label">Description <span className="muted">(optional)</span><textarea rows={4} maxLength={2000} value={description} onChange={event => setDescription(event.target.value)} placeholder="Describe the purpose of this configuration…" /></label>
        <div className="config-draft-notice"><strong>{saveOnApply?'Save to S3':'Configuration details'}</strong><p>{saveOnApply?'The backend assigns a unique ID and version after saving.':'Apply these details to the draft. Nothing is persisted until you save the configuration or a new version.'}</p></div>
      </div>
      <div className="dialog-footer"><button type="button" className="button outline" onClick={onClose}>Cancel</button><button type="submit" className="button primary" disabled={!name.trim() || description.trim().length>2000}>{saveOnApply?'Save configuration':'Apply details'}</button></div>
    </form>
  </dialog>
}

import { useState } from 'react'
import type { SchemaObject } from '../../types/schema'

import { constraintKeywords } from '../../utils/targetConstraints'

export default function TargetConstraints({schema, disabled, onApply}:{
  schema:SchemaObject; disabled:boolean; onApply:(constraints:Record<string,unknown>)=>void
}) {
  const current=JSON.stringify(Object.fromEntries(constraintKeywords.filter(k=>k in schema).map(k=>[k,schema[k]])),null,2)
  const [draft,setDraft]=useState<string|null>(null)
  const [error,setError]=useState('')
  function apply() {
    try {
      const value:unknown=JSON.parse(draft??current)
      if (!value || typeof value!=='object' || Array.isArray(value)) throw new Error('Enter a JSON object.')
      const entries=Object.entries(value)
      if(entries.some(([key])=>!constraintKeywords.some(k=>k===key))) throw new Error('Only the listed constraint keywords are supported here.')
      onApply(Object.fromEntries(entries))
      setDraft(null);setError('')
    } catch(e) { setError(e instanceof Error?e.message:'Invalid constraints.') }
  }
  return <div className="target-constraints">
    <label className="description-label">Output validation keywords
      <textarea rows={6} spellCheck={false} value={draft??current} disabled={disabled} onChange={e=>{setDraft(e.target.value);setError('')}}/>
    </label>
    <p className="field-note">Use JSON keywords such as minLength, maximum, enum, pattern, minItems, additionalProperties, format or default. Remove a key to remove its constraint. The server checks the schema when saving.</p>
    {error&&<p className="dialog-error" role="alert">{error}</p>}
    <button className="button outline compact" disabled={disabled||draft===null} onClick={apply}>Apply constraints</button>
  </div>
}

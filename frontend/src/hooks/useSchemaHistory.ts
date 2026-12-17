import { useState } from 'react'
import type { JSONSchema } from '../types/schema'
import type { EditResult } from '../utils/schema'
interface History { past: EditResult[]; present: EditResult | null; future: EditResult[]; original: JSONSchema | null }
const empty: History = {past:[],present:null,future:[],original:null}
export function useSchemaHistory() {
  const [history, setHistory] = useState<History>(empty)
  function clear() { setHistory(empty) }
  function initialize(schema: JSONSchema) { setHistory({past:[],present:{schema,selected:'#'},future:[],original:schema}) }
  function select(selected:string) { setHistory(h => h.present ? {...h,present:{...h.present,selected}} : h) }
  function commit(edit:EditResult) {
    setHistory(h => {
      if (!h.present) return h
      if (JSON.stringify(h.present.schema) === JSON.stringify(edit.schema)) return {...h,present:edit}
      return {...h,past:[...h.past,h.present].slice(-100),present:edit,future:[]}
    })
  }
  function undo() { setHistory(h => h.present && h.past.length ? {...h,past:h.past.slice(0,-1),present:h.past[h.past.length-1],future:[h.present,...h.future]} : h) }
  function redo() { setHistory(h => h.present && h.future.length ? {...h,past:[...h.past,h.present],present:h.future[0],future:h.future.slice(1)} : h) }
  function reset() { if(history.original !== null) commit({schema:history.original,selected:'#'}) }
  const dirty = history.present !== null && JSON.stringify(history.present.schema) !== JSON.stringify(history.original)
  return {schema:history.present?.schema ?? null,selected:history.present?.selected ?? '#',dirty,canUndo:history.past.length>0,canRedo:history.future.length>0,undoSelection:history.past[history.past.length-1]?.selected,redoSelection:history.future[0]?.selected,initialize,clear,select,commit,undo,redo,reset}
}

import { useState } from 'react'
import { Box, Brackets, ChevronRight, ChevronsUpDown, ChevronsDownUp, Hash, Layers, Search, ToggleLeft, Type, CircleHelp, Plus, MoreVertical, Pencil, Copy, Trash2, SlidersHorizontal } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { flattenTree, schemaTypes, statistics, typeLabel, isProperty, isObjectContainer, isArrayContainer, canReplaceType } from '../../utils/schema'
import type { FieldView, EditRequest } from '../../utils/schema'

function FieldIcon({ field }: { field: FieldView }) {
  const types = schemaTypes(field.schema)
  const Icon = types.includes('array') ? Brackets : types.includes('object') ? Box : types.includes('boolean') ? ToggleLeft : types.some(t => t === 'integer' || t === 'number') ? Hash : types.includes('string') ? Type : CircleHelp
  return <Icon size={16} strokeWidth={1.7} className="field-icon"/>
}
interface Props { kind?: 'source'|'target'; root: FieldView; selected: string; onSelect: (id: string) => void; onAction:(request:EditRequest)=>void; disabled:boolean; reveal:{id:string;serial:number}|null }
export default function SchemaTree({ kind = 'source', root, selected, onSelect, onAction, disabled, reveal }: Props) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set([root.id]))
  const [search, setSearch] = useState('')
  const [menu,setMenu] = useState<string|null>(null)
  const [seenReveal,setSeenReveal] = useState<number|null>(null)
  const reduced = useReducedMotion()
  const all = flattenTree(root)
  const query = search.trim().toLowerCase()
  const matches = new Set(all.filter(n => !query || n.name.toLowerCase().includes(query) || n.path.toLowerCase().includes(query) || typeLabel(n.schema).toLowerCase().includes(query)).flatMap(n => [n.id, ...n.ancestors]))
  const counts = statistics(root)
  // Reveal new or renamed fields after edits without preventing ordinary collapse.
  if (reveal && reveal.serial !== seenReveal) {
    setSeenReveal(reveal.serial)
    const target=all.find(n=>n.id===reveal.id)
    if(target) setExpanded(prev=>new Set([...prev,...target.ancestors,target.id]))
    setSearch('')
    setMenu(null)
  }
  const chosen=all.find(n=>n.id===selected)??root
  const addParent=isObjectContainer(chosen)?chosen:chosen.children.find(n=>n.name==='[item]'&&isObjectContainer(n))??all.find(n=>n.id===chosen.ancestors[chosen.ancestors.length-1]&&isObjectContainer(n))??root
  function action(request:EditRequest) { setMenu(null);onAction(request) }
  function toggle(id: string) { setExpanded(prev => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next }) }
  function renderNode(node: FieldView) {
    if (!matches.has(node.id)) return null
    const isBranch = node.children.length > 0
    const isOpen = !!query || expanded.has(node.id)
    const types = schemaTypes(node.schema)
    return <div key={node.id} className="tree-node">
      <div className={`tree-row ${selected === node.id ? 'selected' : ''}`} style={{paddingLeft: `${8 + node.depth * 19}px`}}>
        {isBranch ? <button className={`tree-toggle ${isOpen ? 'expanded' : ''}`} aria-label={`${isOpen ? 'Collapse' : 'Expand'} ${node.name}`} aria-expanded={isOpen} onClick={() => toggle(node.id)} disabled={!!query}><ChevronRight size={15}/></button> : <span className="tree-toggle spacer"/>}
        <button className="field-select" onClick={() => {onSelect(node.id);setMenu(null)}} aria-pressed={selected === node.id} title={node.path}><FieldIcon field={node}/><span className="field-name">{node.name}</span><span className={`type-tag ${types.includes('object') ? 'object' : types.includes('array') ? 'array' : ''}`}>{typeLabel(node.schema)}</span></button>
        {(isProperty(node)||isObjectContainer(node)||canReplaceType(node)||(isArrayContainer(node)&&typeof node.schema!=='boolean'&&node.schema.items===undefined)) && <button className="tree-menu-trigger icon-button" title={`Actions for ${node.name}`} aria-label={`Actions for ${node.name}`} aria-expanded={menu===node.id} disabled={disabled} onClick={()=>{onSelect(node.id);setMenu(old=>old===node.id?null:node.id)}}><MoreVertical size={15}/></button>}
      </div>
      {menu===node.id&&!disabled&&<div className="node-actions" style={{marginLeft:Math.min(node.depth*19,90)}}>
        {isObjectContainer(node)&&<button className="text-button" onClick={()=>action({action:'add',field:node})}><Plus size={15}/> Add child</button>}
        {isArrayContainer(node)&&typeof node.schema!=='boolean'&&node.schema.items===undefined&&<button className="text-button" onClick={()=>action({action:'defineItems',field:node})}><Plus size={15}/> Define items</button>}
        {isProperty(node)&&<><button className="text-button" onClick={()=>action({action:'rename',field:node})}><Pencil size={15}/> Rename</button><button className="text-button" onClick={()=>action({action:'duplicate',field:node})}><Copy size={15}/> Duplicate</button></>}
        {canReplaceType(node)&&<button className="text-button" onClick={()=>action({action:'replaceType',field:node})}><SlidersHorizontal size={15}/> Replace type</button>}
        {isProperty(node)&&<button className="text-button danger-text" onClick={()=>action({action:'remove',field:node})}><Trash2 size={15}/> Remove</button>}
      </div>}
      <AnimatePresence initial={false}>
        {isBranch && isOpen && <motion.div key="children" initial={{height: 0, opacity: 0}} animate={{height: 'auto', opacity: 1}} exit={{height: 0, opacity: 0}} transition={{duration: reduced ? 0 : .15}} style={{overflow: 'hidden'}}>{node.children.map(renderNode)}</motion.div>}
      </AnimatePresence>
    </div>
  }
  return <section className="panel schema-panel">
    <div className="panel-heading"><h2><Layers size={21}/> {kind === 'target' ? 'Target' : 'Source'} Schema</h2><div className="tree-actions"><button onClick={() => setExpanded(new Set(all.filter(n => n.children.length).map(n => n.id)))} className="text-button" disabled={!!query}><ChevronsUpDown size={16}/> Expand all</button><button onClick={() => setExpanded(new Set([root.id]))} className="text-button" disabled={!!query}><ChevronsDownUp size={16}/> Collapse all</button></div></div>
    <div className="schema-tools"><div className="edit-toolbar"><button className="button outline compact" disabled={disabled||!isObjectContainer(addParent)} onClick={()=>action({action:'add',field:addParent})}><Plus size={16}/> Add field</button><span className="edit-target" title={addParent.path}>Parent: <code>{addParent.path}</code></span></div><label className="search-field"><Search size={18}/><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search fields or paths…" aria-label="Search schema fields"/></label>
      <div className="stats">{([{label:'Top-level fields',value:counts.fields,Icon:Layers},{label:'Arrays',value:counts.arrays,Icon:Brackets},{label:'Objects',value:counts.objects,Icon:Box},{label:'Primitive fields',value:counts.primitives,Icon:Type}]).map(({label,value,Icon}) => <div className="stat" key={label}><Icon size={17}/><span>{label}</span><strong>{value}</strong></div>)}</div>
    </div>
    <div className="tree-header"><span>Field</span><span>Data type</span></div>
    <div className="tree-scroll">{matches.size ? renderNode(root) : <div className="empty-small">No fields match “{search}”.</div>}</div>
    <div className="panel-footer">JSON Schema · Draft 2020-12 <span>{all.length - 1} schema nodes (excluding root)</span></div>
  </section>
}

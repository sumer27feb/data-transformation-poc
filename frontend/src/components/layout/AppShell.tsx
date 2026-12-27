import type { ReactNode } from 'react'
import { Layers, FileCode, Database, Target, Workflow, Play, ListChecks, ChartNoAxesColumn, Settings, Menu, X, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { useState } from 'react'

export type WorkspacePage = 'source' | 'target' | 'mapping' | 'transform' | 'run'

const entries = [
  { label: 'Source Configuration', Icon: Database, page: 'source' as const },
  { label: 'Target Configuration', Icon: Target, page: 'target' as const },
  { label: 'Mapping Studio', Icon: Workflow, page: 'mapping' as const },
  { label: 'Transform', Icon: FileCode, page: 'transform' as const },
  { label: 'Run', Icon: Play, page: 'run' as const },
  { label: 'Jobs', Icon: ListChecks },
  { label: 'Monitoring', Icon: ChartNoAxesColumn },
  { label: 'Settings', Icon: Settings },
]
export default function AppShell({ children, page, onNavigate }: { children: ReactNode; page:WorkspacePage; onNavigate:(page:WorkspacePage)=>void }) {
  const [open, setOpen] = useState(false)
  const [focused,setFocused]=useState(false)
  return <div className={`app-shell ${focused ? 'focus-mode' : ''}`}>
    <aside className={`sidebar ${open ? 'sidebar-open' : ''}`}>
      <div className="brand"><Layers size={28} strokeWidth={1.8}/><span>SchemaCanvas</span><button className="mobile-close icon-button" onClick={() => setOpen(false)} aria-label="Close navigation"><X size={18}/></button></div>
      <nav aria-label="Main navigation">
        {entries.map(({label,Icon,page:destination})=>destination ? <button className={`nav-item ${page===destination?'active':''}`} key={label} aria-current={page===destination?'page':undefined} onClick={()=>{onNavigate(destination);setOpen(false)}}><Icon size={20}/><span>{label}</span></button> : <button className="nav-item" key={label} disabled title="Planned workspace"><Icon size={20}/><span>{label}</span></button>)}
      </nav>
      <div className="sidebar-footer"><span className="footer-dot"/> <span>Workspace · POC</span></div>
    </aside>
    {open && <button className="mobile-scrim" onClick={() => setOpen(false)} aria-label="Close navigation"/>}
    <div className="main-area">
      <header className="topbar"><button className="mobile-menu icon-button" aria-label="Open navigation" onClick={() => setOpen(true)}><Menu size={22}/></button><div className="breadcrumb">Workspace <span>/</span> <strong>{entries.find(entry => entry.page === page)?.label}</strong></div><button className="focus-control" aria-pressed={focused} onClick={()=>{setFocused(v=>!v);setOpen(false)}} title={focused?'Restore navigation sidebar':'Hide navigation to give the editor more room'}>{focused?<PanelLeftOpen size={17}/>:<PanelLeftClose size={17}/>}<span>{focused?'Exit focus':'Focus mode'}</span></button></header>
      <main className="workspace">{children}</main>
    </div>
  </div>
}

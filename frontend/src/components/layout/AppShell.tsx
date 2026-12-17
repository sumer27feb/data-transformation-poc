import type { ReactNode } from 'react'
import { Layers, Home, Database, Target, Workflow, Play, ListChecks, ChartNoAxesColumn, Settings, Menu, X, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { useState } from 'react'

const entries = [
  { label: 'Home', Icon: Home },
  { label: 'Source Configuration', Icon: Database, active: true },
  { label: 'Target Configuration', Icon: Target },
  { label: 'Mapping', Icon: Workflow },
  { label: 'Transform & Run', Icon: Play },
  { label: 'Jobs', Icon: ListChecks },
  { label: 'Monitoring', Icon: ChartNoAxesColumn },
  { label: 'Settings', Icon: Settings },
]
export default function AppShell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const [focused,setFocused]=useState(false)
  return <div className={`app-shell ${focused ? 'focus-mode' : ''}`}>
    <aside className={`sidebar ${open ? 'sidebar-open' : ''}`}>
      <div className="brand"><Layers size={28} strokeWidth={1.8}/><span>SchemaCanvas</span><button className="mobile-close icon-button" onClick={() => setOpen(false)} aria-label="Close navigation"><X size={18}/></button></div>
      <nav aria-label="Main navigation">
        {entries.map(({label, Icon, active}) => active ? <button className="nav-item active" key={label} aria-current="page" onClick={() => setOpen(false)}><Icon size={20}/><span>{label}</span></button> : <button className="nav-item" key={label} disabled title="Planned workspace"><Icon size={20}/><span>{label}</span></button>)}
      </nav>
      <div className="sidebar-footer"><span className="footer-dot"/> <span>Workspace · POC</span></div>
    </aside>
    {open && <button className="mobile-scrim" onClick={() => setOpen(false)} aria-label="Close navigation"/>}
    <div className="main-area">
      <header className="topbar"><button className="mobile-menu icon-button" aria-label="Open navigation" onClick={() => setOpen(true)}><Menu size={22}/></button><div className="breadcrumb">Workspace <span>/</span> <strong>Source Configuration</strong></div><button className="focus-control" aria-pressed={focused} onClick={()=>{setFocused(v=>!v);setOpen(false)}} title={focused?'Restore navigation sidebar':'Hide navigation to give the editor more room'}>{focused?<PanelLeftOpen size={17}/>:<PanelLeftClose size={17}/>}<span>{focused?'Exit focus':'Focus mode'}</span></button></header>
      <main className="workspace">{children}</main>
    </div>
  </div>
}

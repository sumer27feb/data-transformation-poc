import { useState } from 'react'
import AppShell from './components/layout/AppShell'
import SourceConfiguration from './pages/SourceConfiguration'
import TargetConfiguration from './pages/TargetConfiguration'

export default function App() {
  const [page,setPage]=useState<'source'|'target'>('source')
  const [targetVisited,setTargetVisited]=useState(false)
  return <AppShell page={page} onNavigate={next=>{setPage(next);if(next==='target')setTargetVisited(true)}}>
    <div hidden={page!=='source'}><SourceConfiguration/></div>
    {targetVisited&&<div hidden={page!=='target'}><TargetConfiguration/></div>}
  </AppShell>
}

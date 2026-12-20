import { useState } from 'react'
import AppShell from './components/layout/AppShell'
import SourceConfiguration from './pages/SourceConfiguration'
import MappingStudio from './pages/MappingStudio'
import TargetConfiguration from './pages/TargetConfiguration'

export default function App() {
  const [page,setPage]=useState<'source'|'target'|'mapping'>('source')
  const [targetVisited,setTargetVisited]=useState(false)
  const [mappingVisited,setMappingVisited]=useState(false)
  return <AppShell page={page} onNavigate={next=>{setPage(next);if(next==='target')setTargetVisited(true);if(next==='mapping')setMappingVisited(true)}}>
    <div hidden={page!=='source'}><SourceConfiguration/></div>
    {targetVisited&&<div hidden={page!=='target'}><TargetConfiguration/></div>}
    {mappingVisited&&<div hidden={page!=='mapping'}><MappingStudio/></div>}
  </AppShell>
}

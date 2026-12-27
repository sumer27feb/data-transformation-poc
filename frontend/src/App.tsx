import { useState } from 'react'
import AppShell, { type WorkspacePage } from './components/layout/AppShell'
import SourceConfiguration from './pages/SourceConfiguration'
import MappingStudio from './pages/MappingStudio'
import TargetConfiguration from './pages/TargetConfiguration'
import Transform from './pages/Transform'
import Run from './pages/Run'

export default function App() {
  const [page, setPage] = useState<WorkspacePage>('source')
  const [visited, setVisited] = useState<WorkspacePage[]>(['source'])
  function navigate(next: WorkspacePage) {
    setPage(next)
    setVisited(previous => previous.includes(next) ? previous : [...previous, next])
  }
  return <AppShell page={page} onNavigate={navigate}>
    <div hidden={page !== 'source'}><SourceConfiguration/></div>
    {visited.includes('target') && <div hidden={page !== 'target'}><TargetConfiguration/></div>}
    {visited.includes('mapping') && <div hidden={page !== 'mapping'}><MappingStudio/></div>}
    {visited.includes('transform') && <div hidden={page !== 'transform'}><Transform active={page === 'transform'}/></div>}
    {visited.includes('run') && <div hidden={page !== 'run'}><Run onTransform={() => navigate('transform')}/></div>}
  </AppShell>
}

import { lazy, Suspense, useEffect, useState } from 'react'
import AppShell, { type WorkspacePage } from './components/layout/AppShell'
import SourceConfiguration from './pages/SourceConfiguration'
import MappingStudio from './pages/MappingStudio'
import TargetConfiguration from './pages/TargetConfiguration'
import type { ArtifactReference } from './types/execution'

// Load compiler and execution workspaces on first visit. Existing drafts remain mounted.
const Transform = lazy(() => import('./pages/Transform'))
const Run = lazy(() => import('./pages/Run'))
const Monitoring = lazy(() => import('./pages/Monitoring'))

export default function App() {
  const [page, setPage] = useState<WorkspacePage>('source')
  const [runArtifact, setRunArtifact] = useState<ArtifactReference | null>(null)
  const [visited, setVisited] = useState<WorkspacePage[]>(['source'])
  useEffect(() => {
    const labels: Record<WorkspacePage, string> = {source:'Source Configuration',target:'Target Configuration',mapping:'Mapping Studio',transform:'Transform',run:'Run',monitoring:'Monitoring'}
    document.title = 'SchemaCanvas — ' + labels[page]
  }, [page])
  function navigate(next: WorkspacePage) {
    setPage(next)
    window.scrollTo(0, 0)
    setVisited(previous => previous.includes(next) ? previous : [...previous, next])
  }
  return <AppShell page={page} onNavigate={navigate}>
    <div hidden={page !== 'source'}><SourceConfiguration/></div>
    {visited.includes('target') && <div hidden={page !== 'target'}><TargetConfiguration/></div>}
    {visited.includes('mapping') && <div hidden={page !== 'mapping'}><MappingStudio/></div>}
    {visited.includes('transform') && <div hidden={page !== 'transform'}><Suspense fallback={<p role="status">Loading Transform…</p>}><Transform active={page === 'transform'} onRun={artifact => {setRunArtifact(artifact);navigate('run')}}/></Suspense></div>}
    {visited.includes('run') && <div hidden={page !== 'run'}><Suspense fallback={<p role="status">Loading Run…</p>}><Run active={page === 'run'} artifact={runArtifact} onArtifact={setRunArtifact} onTransform={() => navigate('transform')}/></Suspense></div>}
    {page === 'monitoring' && <Suspense fallback={<p role="status">Loading Monitoring…</p>}><Monitoring/></Suspense>}
  </AppShell>
}


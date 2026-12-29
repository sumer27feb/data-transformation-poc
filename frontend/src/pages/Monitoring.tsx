import { useState } from 'react'
import { Activity, History, RefreshCw, ExternalLink, Info } from 'lucide-react'
import '../styles/monitoring.css'

const views = {
  live: {
    label: 'Live Spark UI',
    path: '/spark-live/',
    direct: 'http://127.0.0.1:4040/',
    hint: 'Available while a Spark application is running. Start an execution from Run, then refresh this view.',
    Icon: Activity,
  },
  history: {
    label: 'Spark History Server',
    path: '/spark-archive/',
    direct: 'http://127.0.0.1:18080/',
    hint: 'Inspect completed applications when Spark event logging and the History Server are enabled.',
    Icon: History,
  },
} as const

type View = keyof typeof views

export default function Monitoring() {
  const [view, setView] = useState<View>('history')
  const [revision, setRevision] = useState(0)
  const selected = views[view]

  return <section className="spark-monitor">
    <header className="page-title spark-monitor-title">
      <div><h1>Monitoring</h1><p>Inspect Spark jobs, stages, SQL plans and executors using Spark's native interface.</p></div>
    </header>
    <section className="panel spark-monitor-panel">
      <div className="spark-monitor-toolbar">
        <nav className="spark-monitor-tabs" aria-label="Spark monitoring views">
          {(Object.keys(views) as View[]).map(key => {
            const { label, Icon } = views[key]
            return <button key={key} type="button" aria-pressed={view === key} className={view === key ? 'active' : ''} onClick={() => setView(key)}>
              <Icon size={17}/>{label}
            </button>
          })}
        </nav>
        <div className="spark-monitor-actions">
          <button type="button" className="button outline compact" onClick={() => setRevision(n => n + 1)}><RefreshCw size={15}/> Refresh</button>
          <a className="button outline compact" href={selected.direct} target="_blank" rel="noopener noreferrer"><ExternalLink size={15}/> Open native UI</a>
        </div>
      </div>
      <div className="spark-monitor-hint">
        <Info size={16}/>
        <div><p>{selected.hint}</p><p>If the embedded page cannot load or navigate, use <strong>Open native UI</strong>. The Spark ports must be published on this machine.</p></div>
      </div>
      <iframe key={view + ':' + revision} className="spark-monitor-frame" src={selected.path} title={selected.label} referrerPolicy="same-origin"/>
    </section>
  </section>
}

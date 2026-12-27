import { ArrowLeft, Play } from 'lucide-react'
import '../styles/transform.css'

export default function Run({ onTransform }: { onTransform: () => void }) {
  return <section className="transform-page">
    <header className="page-title"><h1>Run</h1><p>Execute a persisted transformation artifact.</p></header>
    <div className="panel tr-run-placeholder">
      <div className="tr-empty-icon"><Play size={26}/></div>
      <h2>Execution integration pending</h2>
      <p>PySpark artifacts can already be generated, previewed and downloaded. A Spark execution provider has not been connected to this workspace yet.</p>
      <button className="button outline" onClick={onTransform}><ArrowLeft size={16}/> Back to Transform</button>
    </div>
  </section>
}

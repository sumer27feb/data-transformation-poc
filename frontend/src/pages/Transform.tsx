import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { AlertCircle, ArrowRight, CheckCircle2, Clipboard, Code2, Database, Download, FileCode, GitBranch, History, LoaderCircle, RefreshCw, Play, Search, ShieldCheck, Workflow } from 'lucide-react'
import { listMappingConfigs, listMappingVersions } from '../services/mappingApi'
import { downloadArtifact, generateArtifact, getArtifact, getArtifactCode, listArtifacts, listArtifactVersions, TransformationApiError } from '../services/artifactApi'
import type { ArtifactReference } from '../types/execution'
import type { TransformationArtifact } from '../types/artifact'
import type { MappingSummary } from '../types/mapping'
import '../styles/transform.css'

type Remote<T> = { key: string; value?: T; error?: unknown; loading: boolean }

/** Keyed reads never display a prior selection while a new request is pending. */
function useRemote<T>(key: string, load: (signal: AbortSignal) => Promise<T>, active = true): Remote<T> {
  const [state, setState] = useState<Remote<T>>({ key: '', loading: false })
  const loadRef = useRef(load)
  useEffect(() => { loadRef.current = load }, [load])
  useEffect(() => {
    if (!key || !active) return
    const controller = new AbortController()
    // Mark same-key refreshes pending as well, after the effect has been scheduled.
    Promise.resolve().then(() => {
      if (controller.signal.aborted) return undefined
      setState({ key, loading: true })
      return loadRef.current(controller.signal)
    }).then(value => {
      if (!controller.signal.aborted && value !== undefined) setState({ key, value, loading: false })
    }).catch(error => {
      if (!controller.signal.aborted) setState({ key, error, loading: false })
    })
    return () => controller.abort()
  }, [key, active])
  return state.key === key && key ? state : { key, loading: Boolean(key) }
}

const message = (error: unknown) => error instanceof Error ? error.message : 'Unexpected request failure.'
const date = (value: string) => new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const size = (n: number) => n < 1024 ? n + ' B' : (n / 1024).toFixed(1) + ' KB'
const short = (id: string) => id.slice(0, 8)

function Failure({ error, retry }: { error: unknown; retry?: () => void }) {
  return <div className="tr-error" role="alert">
    <AlertCircle size={18}/><div><strong>{error instanceof TransformationApiError && error.details.code ? error.details.code : 'Request failed'}</strong>
      <p>{message(error)}</p>
      {error instanceof TransformationApiError && Object.entries(error.details).filter(([k]) => k !== 'code').map(([k, v]) => <div className="tr-error-detail" key={k}>{k.replaceAll('_', ' ')}: <code>{v}</code></div>)}
    </div>{retry && <button className="button outline tr-small" onClick={retry}>Retry</button>}
  </div>
}

function Pending({ children }: { children: ReactNode }) {
  return <div className="tr-pending" role="status"><LoaderCircle className="tr-spin" size={18}/>{children}</div>
}

function Reference({ label, id, version }: { label: string; id: string; version: number }) {
  return <div className="tr-ref"><div><span>{label}</span><b>v{version}</b></div><code title={id}>{id}</code></div>
}

function Metadata({ item }: { item: TransformationArtifact }) {
  const stats = [
    ['Transformation nodes', item.node_count], ['Projected fields', item.target_field_count],
    ['Validation checks', item.validation_check_count], ['Native obligations', item.native_obligation_count],
  ] as const
  return <div className="tr-meta">
    <div className="tr-stats">{stats.map(([label, value]) => <div className="tr-stat" key={label}><strong>{value.toLocaleString()}</strong><span>{label}</span></div>)}</div>
    <section><h3><GitBranch size={16}/> Configuration provenance</h3>
      <div className="tr-ref-grid">
        <Reference label="Source" id={item.source.source_id} version={item.source.version}/>
        <Reference label="Target" id={item.target.target_id} version={item.target.version}/>
        <Reference label="Mapping" id={item.mapping.mapping_id} version={item.mapping.version}/>
      </div>
    </section>
    <section><h3><ShieldCheck size={16}/> Artifact metadata</h3>
      <dl className="tr-dl">
        <dt>Artifact ID</dt><dd><code>{item.artifact_id}</code></dd>
        <dt>Revision lineage</dt><dd>{item.parent_version === null ? 'Initial revision' : 'Parent v' + item.parent_version} → v{item.version}</dd>
        <dt>Created</dt><dd>{date(item.created_at)}</dd>
        <dt>Compiler</dt><dd>{item.compiler_version}</dd>
        <dt>Spark baseline</dt><dd>{item.spark_version}</dd>
        <dt>Data type registry</dt><dd>{item.data_type_registry_version}</dd>
        <dt>Transformation registry</dt><dd>{item.transformation_registry_version}</dd>
        <dt>File size</dt><dd>{item.size_bytes.toLocaleString()} bytes</dd>
        <dt>Lines</dt><dd>{item.line_count.toLocaleString()}</dd>
        <dt>SHA-256</dt><dd><code>{item.checksum}</code></dd>
      </dl>
    </section>
    <section><h3>Spark settings</h3>{Object.keys(item.spark_settings).length ?
      <dl className="tr-dl">{Object.entries(item.spark_settings).sort(([a], [b]) => a.localeCompare(b)).map(([key, value]) => <div className="tr-dl-pair" key={key}><dt><code>{key}</code></dt><dd><code>{value}</code></dd></div>)}</dl>
      : <p className="tr-muted">No additional Spark settings required.</p>}</section>
  </div>
}

// Lightweight lexical highlighting: escaped React text, never injected HTML.
function PythonCode({ code }: { code: string }) {
  const lines = useMemo(() => {
    // Entire file tokenization preserves triple-quoted strings across lines.
    const re = /("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|#[^\r\n]*|\b(?:from|import|def|class|return|if|elif|else|for|while|in|not|and|or|is|try|except|finally|raise|with|as|pass|continue|break|yield|lambda|async|await|True|False|None|assert|del|global|nonlocal)\b|\b\d+(?:\.\d+)?\b)/g
    const rows: { text: string; type: string }[][] = [[]]
    const append = (text: string, type: string) => {
      text.split('\n').forEach((part, i) => {
        if (i) rows.push([])
        if (part) rows[rows.length - 1].push({ text: part, type })
      })
    }
    let previous = 0
    for (const match of code.matchAll(re)) {
      const index = match.index!
      append(code.slice(previous, index), '')
      const token = match[0]
      append(token, token.startsWith('#') ? 'comment' : token.startsWith('"') || token.startsWith("'") ? 'string' : /^\d/.test(token) ? 'number' : 'keyword')
      previous = index + token.length
    }
    append(code.slice(previous), '')
    if (rows.length > 1 && !rows[rows.length - 1].length && code.endsWith('\n')) rows.pop()
    return rows
  }, [code])
  return <div className="tr-code-scroll" tabIndex={0} aria-label="Read-only Python source"><pre className="tr-code">{lines.map((tokens, i) =>
    <div className="tr-code-line" key={i}><span className="tr-line-number" aria-hidden="true">{i + 1}</span><span>{tokens.map((token, j) => <span key={j} className={token.type ? 'tr-syntax-' + token.type : undefined}>{token.text}</span>)}</span></div>)}</pre></div>
}

interface Selection { id: string; version: number }

export default function Transform({ active, onRun }: { active: boolean; onRun: (artifact: ArtifactReference) => void }) {
  const [mapId, setMapId] = useState('')
  const [mapVersion, setMapVersion] = useState<number | null>(null)
  const [mapRefresh, setMapRefresh] = useState(0)
  const [artifactRefresh, setArtifactRefresh] = useState(0)
  const [selection, setSelection] = useState<Selection | null>(null)
  const [search, setSearch] = useState('')
  const [tab, setTab] = useState<'overview' | 'code'>('overview')
  const [generating, setGenerating] = useState(false)
  const [generationError, setGenerationError] = useState<unknown>(null)
  const [result, setResult] = useState<{ item: TransformationArtifact; created: boolean } | null>(null)
  const [actionError, setActionError] = useState<unknown>(null)
  const [downloading, setDownloading] = useState(false)
  const [copied, setCopied] = useState(false)
  const [codeRefresh, setCodeRefresh] = useState(0)
  const lock = useRef(false)
  const maps = useRemote('maps:' + mapRefresh, signal => listMappingConfigs(signal), active)
  const histories = useRemote(mapId ? 'mapping:' + mapId + ':' + mapRefresh : '', signal => listMappingVersions(mapId, signal), active)
  const mapping: MappingSummary | undefined = maps.value?.some(m => m.mapping_id === mapId) ? histories.value?.versions.find(v => v.version === (mapVersion ?? histories.value?.latest_version)) : undefined
  const artifacts = useRemote('artifacts:' + artifactRefresh, signal => listArtifacts(signal), active)
  const versions = useRemote(selection ? 'history:' + selection.id + ':' + artifactRefresh : '', signal => listArtifactVersions(selection!.id, signal), active)
  const exact = useRemote(selection ? 'artifact:' + selection.id + ':' + selection.version + ':' + artifactRefresh : '', signal => getArtifact(selection!.id, selection!.version, signal), active)
  const codeState = useRemote(selection && tab === 'code' ? 'code:' + selection.id + ':' + selection.version + ':' + codeRefresh : '', signal => getArtifactCode(selection!.id, selection!.version, signal), active)
  const filtered = useMemo(() => (artifacts.value ?? []).filter(a => (a.name + ' ' + a.artifact_id + ' ' + a.mapping.mapping_id).toLowerCase().includes(search.trim().toLowerCase())), [artifacts.value, search])

  function choose(id: string, version: number) {
    setSelection({ id, version })
    setActionError(null)
    setCopied(false)
    setTab('overview')
  }

  async function generate() {
    if (!mapping || lock.current) return
    lock.current = true
    setGenerating(true)
    setGenerationError(null)
    setResult(null)
    try {
      const response = await generateArtifact({ mapping_id: mapping.mapping_id, version: mapping.version })
      setResult({ item: response.artifact, created: response.created })
      setSearch('')
      choose(response.artifact.artifact_id, response.artifact.version)
      setArtifactRefresh(v => v + 1)
    } catch (error) {
      setGenerationError(error)
      // A write can have completed before a response fails. Never auto-retry POST.
      setArtifactRefresh(v => v + 1)
    } finally {
      lock.current = false
      setGenerating(false)
    }
  }

  async function download() {
    if (!exact.value || downloading) return
    const { artifact_id, version } = exact.value
    setDownloading(true)
    setActionError(null)
    try {
      const blob = await downloadArtifact(artifact_id, version)
      const href = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = href
      a.download = 'transformation_' + artifact_id + '_v' + version + '.py'
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(href), 1500)
    } catch (error) { setActionError(error) }
    finally { setDownloading(false) }
  }

  async function copy() {
    if (codeState.value === undefined) return
    setActionError(null)
    try {
      await navigator.clipboard.writeText(codeState.value)
      setCopied(true)
    } catch (error) { setActionError(error) }
  }

  return <section className="transform-page">
    <header className="page-title tr-title"><div><h1>Transform</h1><p>Compile a saved mapping into a versioned PySpark artifact.</p></div><div className="tr-storage-label"><Database size={15}/> S3 artifact storage</div></header>

    <section className="panel tr-generator">
      <div className="tr-panel-heading"><div className="tr-heading-icon"><Workflow size={20}/></div><div><h2>Generate PySpark</h2><p>Use an exact mapping revision. No Spark compute is started.</p></div>
        <button className="icon-button tr-refresh" title="Refresh saved mappings" aria-label="Refresh saved mappings" disabled={generating || maps.loading} onClick={() => setMapRefresh(n => n + 1)}><RefreshCw size={17}/></button>
      </div>
      <div className="tr-generate-controls">
        <label className="tr-field">Saved mapping<select value={mapId} disabled={generating || maps.loading || !maps.value?.length} onChange={e => {setMapId(e.target.value); setMapVersion(null); setGenerationError(null); setResult(null)}}>
          <option value="">{maps.loading ? 'Loading mappings…' : 'Select a saved mapping'}</option>
          {(maps.value ?? []).map(m => <option key={m.mapping_id} value={m.mapping_id}>{m.name} · {short(m.mapping_id)}</option>)}
        </select></label>
        <label className="tr-field">Mapping version<select value={mapping?.version ?? ''} disabled={!histories.value || generating} onChange={e => {setMapVersion(Number(e.target.value)); setGenerationError(null); setResult(null)}}>
          <option value="">{histories.loading ? 'Loading…' : 'Select version'}</option>
          {histories.value?.versions.map(m => <option key={m.version} value={m.version}>v{m.version}{m.version === histories.value?.latest_version ? ' (latest)' : ''}</option>)}
        </select></label>
        <button className="button primary tr-generate" disabled={!mapping || generating || maps.loading || Boolean(maps.error)} onClick={generate}>
          {generating ? <LoaderCircle className="tr-spin" size={18}/> : <FileCode size={18}/>}
          {generating ? 'Generating…' : 'Generate & save'}{!generating && <ArrowRight size={16}/>}
        </button>
      </div>
      {maps.error != null && <Failure error={maps.error} retry={() => setMapRefresh(n => n + 1)}/>}
      {histories.error != null && <Failure error={histories.error} retry={() => setMapRefresh(n => n + 1)}/>}
      {maps.value?.length === 0 && <p className="tr-muted">No saved mappings yet. Save a complete mapping in Mapping Studio first.</p>}
      {mapping && <div className="tr-map-info">
        <div><strong>{mapping.name}</strong>{mapping.description && <p>{mapping.description}</p>}<span className="tr-muted">{mapping.node_count} transformation nodes</span></div>
        <Reference label="Source" id={mapping.source.source_id} version={mapping.source.version}/>
        <Reference label="Target" id={mapping.target.target_id} version={mapping.target.version}/>
      </div>}
      {generating && <Pending>Compiling the mapping and persisting the artifact to S3. This may take a moment.</Pending>}
      {generationError != null && <><Failure error={generationError}/><p className="tr-muted">The artifact list has been refreshed. Inspect it before retrying generation.</p></>}
      {result && <div className="tr-success" role="status"><CheckCircle2 size={20}/><div><strong>{result.created ? 'New artifact saved' : 'Existing artifact reused'}</strong><p>{result.item.name} · artifact v{result.item.version}{result.created ? ' · saved to S3' : ' · no duplicate revision created'}</p></div><button className="button outline tr-small" onClick={() => choose(result.item.artifact_id, result.item.version)}>Inspect</button></div>}
    </section>

    <div className="tr-workspace">
      <section className="panel tr-library">
        <div className="tr-panel-heading"><div><h2>Saved artifacts</h2><p>{artifacts.value ? artifacts.value.length + ' artifact' + (artifacts.value.length === 1 ? '' : 's') : 'Versioned PySpark files'}</p></div><button className="icon-button tr-refresh" title="Refresh artifacts" aria-label="Refresh artifacts" disabled={artifacts.loading} onClick={() => setArtifactRefresh(n => n + 1)}><RefreshCw size={17}/></button></div>
        <div className="tr-search"><Search size={17}/><input aria-label="Search saved artifacts" placeholder="Search name or ID…" value={search} onChange={e => setSearch(e.target.value)}/></div>
        {artifacts.loading && <Pending>Loading artifacts…</Pending>}
        {artifacts.error != null && <Failure error={artifacts.error} retry={() => setArtifactRefresh(n => n + 1)}/>}
        {!artifacts.loading && artifacts.value && !filtered.length && <div className="tr-list-empty">{artifacts.value.length ? 'No matching artifacts.' : 'Generate a mapping to create your first artifact.'}</div>}
        <div className="tr-artifact-list">{filtered.map(a => <button className={'tr-artifact-item' + (selection?.id === a.artifact_id ? ' selected' : '')} key={a.artifact_id} onClick={() => choose(a.artifact_id, a.version)} aria-pressed={selection?.id === a.artifact_id}>
          <FileCode size={19}/><span className="tr-artifact-name"><strong>{a.name}</strong><small>{short(a.artifact_id)} · {date(a.created_at)}</small></span><span className="tr-version-tag">v{a.version}</span>
        </button>)}</div>
      </section>

      <section className="panel tr-inspector">
        {!selection ? <div className="tr-inspector-empty"><div className="tr-empty-icon"><Code2 size={28}/></div><h2>Inspect an artifact</h2><p>Generate a PySpark file or select a saved artifact to see its provenance, revisions and source code.</p></div> :
          <>
            <div className="tr-inspector-header">
              <div className="tr-artifact-title"><FileCode size={23}/><div><h2>{exact.value?.name ?? 'Artifact ' + short(selection.id)}</h2><p>Revision v{selection.version}{exact.value ? ' · ' + size(exact.value.size_bytes) + ' · ' + exact.value.line_count + ' lines' : ''}</p></div></div>
              <div className="tr-actions">
                <label className="tr-version-select"><History size={16}/><select aria-label="Artifact version" value={selection.version} disabled={!versions.value || downloading} onChange={e => choose(selection.id, Number(e.target.value))}>
                  {!versions.value?.some(v => v.version === selection.version) && <option value={selection.version}>v{selection.version}</option>}
                  {versions.value?.map(v => <option key={v.version} value={v.version}>v{v.version}{v.version === versions.value?.[0]?.version ? ' (latest)' : ''}</option>)}
                </select></label>
                <button className="button primary tr-small" disabled={!exact.value} onClick={() => exact.value && onRun({artifact_id:exact.value.artifact_id, version:exact.value.version})}><Play size={15}/> Run artifact</button>
                <button className="button outline tr-small" disabled={!exact.value || downloading} onClick={download}>{downloading ? <LoaderCircle size={16} className="tr-spin"/> : <Download size={16}/>} Download .py</button>
              </div>
            </div>
            {versions.error != null && <Failure error={versions.error} retry={() => setArtifactRefresh(n => n + 1)}/>}
            {actionError != null && <Failure error={actionError}/>}
            {exact.loading && <Pending>Loading artifact metadata…</Pending>}
            {exact.error != null && <Failure error={exact.error} retry={() => setArtifactRefresh(n => n + 1)}/>}
            {exact.value && <>
              {exact.value.description && <p className="tr-artifact-description">{exact.value.description}</p>}
              <div className="tr-tabs" role="group" aria-label="Artifact view">
                <button className={tab === 'overview' ? 'active' : ''} aria-pressed={tab === 'overview'} onClick={() => setTab('overview')}>Overview</button>
                <button className={tab === 'code' ? 'active' : ''} aria-pressed={tab === 'code'} onClick={() => {setTab('code');setCopied(false)}}><Code2 size={16}/> PySpark code</button>
              </div>
              {tab === 'overview' ? <Metadata item={exact.value}/> :
                <div className="tr-code-panel">
                  <div className="tr-code-toolbar"><span><FileCode size={16}/> transformation.py</span><button className="button outline tr-small" disabled={codeState.value === undefined} onClick={copy}>{copied ? <CheckCircle2 size={15}/> : <Clipboard size={15}/>} {copied ? 'Copied' : 'Copy code'}</button></div>
                  {codeState.loading && <Pending>Fetching saved PySpark code…</Pending>}
                  {codeState.error != null && <Failure error={codeState.error} retry={() => setCodeRefresh(n => n + 1)}/>}
                  {codeState.value !== undefined && <PythonCode code={codeState.value}/>}
                </div>}
            </>}
          </>}
      </section>
    </div>
  </section>
}


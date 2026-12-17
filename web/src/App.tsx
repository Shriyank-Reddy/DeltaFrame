import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  ComparisonError,
  MAX_FILE_BYTES,
  buildGraph,
  findingIndex,
  formatMs,
  parseComparison,
  type Comparison,
  type Finding,
  type FunctionRow,
  type View,
} from './comparison'

const DEMOS = [
  { id: 'orders', label: 'Orders: SQLite N+1 queries' },
  { id: 'pricing', label: 'Pricing: dropped cache, repeated parsing' },
  { id: 'inventory', label: 'Inventory: newly introduced exception' },
]

type Tab = 'overview' | 'graph' | 'findings'

async function fetchDemo(id: string): Promise<Comparison> {
  const res = await fetch(`${import.meta.env.BASE_URL}demo/${id}/comparison.json`)
  if (!res.ok) throw new ComparisonError(`Demo file not found (HTTP ${res.status}). Run npm run sync-demo.`)
  return parseComparison(await res.text())
}

const demoSource = (id: string) => `demo: examples/${id} (recorded by running both versions)`

export default function App() {
  const [cmp, setCmp] = useState<Comparison | null>(null)
  const [source, setSource] = useState<string>('')
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('overview')
  // Only the most recent load may update state, so a slow earlier request can't
  // overwrite a newer demo or an imported file.
  const latestLoad = useRef(0)

  const show = useCallback((load: number, data: Comparison, label: string) => {
    if (load !== latestLoad.current) return
    setCmp(data)
    setSource(label)
  }, [])

  const fail = useCallback((load: number, e: unknown) => {
    if (load !== latestLoad.current) return
    setError((e as Error).message)
  }, [])

  // Initial demo. State is only set when the fetch settles. The cleanup discards the
  // result if the effect is torn down first (StrictMode runs effects twice in development).
  useEffect(() => {
    let active = true
    const load = ++latestLoad.current
    fetchDemo('orders').then(
      (data) => active && show(load, data, demoSource('orders')),
      (e) => active && fail(load, e),
    )
    return () => {
      active = false
    }
  }, [show, fail])

  const onDemo = (id: string) => {
    const load = ++latestLoad.current
    setError(null)
    fetchDemo(id).then(
      (data) => show(load, data, demoSource(id)),
      (e) => fail(load, e),
    )
  }

  const onFile = async (file: File | undefined) => {
    if (!file) return
    const load = ++latestLoad.current
    setError(null)
    if (file.size > MAX_FILE_BYTES) {
      setError(`File is ${(file.size / 1e6).toFixed(1)} MB; the viewer accepts up to ${MAX_FILE_BYTES / 1e6} MB.`)
      return
    }
    try {
      // The file is read locally; it is never uploaded anywhere.
      show(load, parseComparison(await file.text()), `local file: ${file.name} (stays in your browser)`)
    } catch (e) {
      fail(load, e)
    }
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">Δ</span> DeltaFrame
          <span className="tagline">runtime behavior diff</span>
        </div>
        <div className="loaders">
          <select aria-label="Demo comparison" onChange={(e) => onDemo(e.target.value)} defaultValue="orders">
            {DEMOS.map((d) => (
              <option key={d.id} value={d.id}>{d.label}</option>
            ))}
          </select>
          <label className="button">
            Import comparison.json
            <input type="file" accept=".json,application/json" hidden onChange={(e) => void onFile(e.target.files?.[0])} />
          </label>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {cmp && (
        <>
          <nav className="tabs">
            {(['overview', 'graph', 'findings'] as Tab[]).map((t) => (
              <button key={t} className={t === tab ? 'active' : ''} onClick={() => setTab(t)}>
                {t === 'graph' ? 'Graph explorer' : t[0].toUpperCase() + t.slice(1)}
              </button>
            ))}
            <span className="source">{source}</span>
          </nav>
          <main>
            {tab === 'overview' && <Overview cmp={cmp} onShowFindings={() => setTab('findings')} />}
            {tab === 'graph' && <GraphExplorer cmp={cmp} />}
            {tab === 'findings' && <FindingsList findings={cmp.findings} />}
          </main>
        </>
      )}
      <footer>
        Values come from recorded executions. Timings are single instrumented runs, not benchmarks.
      </footer>
    </div>
  )
}

function Delta({ a, b, unit = '' }: { a: number; b: number; unit?: string }) {
  const d = b - a
  const cls = d > 0 ? 'worse' : d < 0 ? 'better' : 'same'
  return (
    <span className={`delta ${cls}`}>
      {d > 0 ? '+' : ''}
      {d}
      {unit}
    </span>
  )
}

function Overview({ cmp, onShowFindings }: { cmp: Comparison; onShowFindings: () => void }) {
  const s = cmp.summary
  const top = cmp.findings.filter((f) => f.severity !== 'info').slice(0, 4)
  return (
    <div className="overview">
      <section className={`verdict sev-${s.worst_regression_severity ?? 'none'}`}>
        <div className="verdict-label">Worst regression</div>
        <div className="verdict-value">{s.worst_regression_severity ?? 'none detected'}</div>
        <div className="verdict-sub">
          {s.regressions} regression finding(s), {s.improvements} improvement(s)
        </div>
      </section>
      <section className="cards">
        <div className="card">
          <div className="k">Function calls</div>
          <div className="v">
            {s.total_calls.baseline} → {s.total_calls.modified}{' '}
            <Delta a={s.total_calls.baseline} b={s.total_calls.modified} />
          </div>
        </div>
        <div className="card">
          <div className="k">Max call depth</div>
          <div className="v">
            {s.max_depth.baseline} → {s.max_depth.modified} <Delta a={s.max_depth.baseline} b={s.max_depth.modified} />
          </div>
        </div>
        <div className="card">
          <div className="k">Functions</div>
          <div className="v">
            +{s.functions_added} / −{s.functions_removed}, {s.functions_with_changed_calls} changed
          </div>
        </div>
        <div className="card">
          <div className="k">Call edges</div>
          <div className="v">+{s.edges_added} / −{s.edges_removed}</div>
        </div>
      </section>
      <section className="runs">
        {(['baseline', 'modified'] as const).map((side) => {
          const r = cmp[side]
          return (
            <div className="run" key={side}>
              <h3>{side}</h3>
              <dl>
                <dt>script</dt><dd>{r.script}</dd>
                <dt>outcome</dt><dd>{r.outcome}{r.exception_type ? ` (${r.exception_type})` : ''}</dd>
                <dt>python</dt><dd>{r.python}</dd>
                <dt>wall time</dt><dd>{formatMs(r.wall_duration_ns)} <em>instrumented</em></dd>
                <dt>trace</dt><dd>{r.complete ? 'complete' : 'incomplete'}{r.truncated ? ', truncated' : ''}</dd>
              </dl>
            </div>
          )
        })}
      </section>
      {cmp.caveats.length > 0 && (
        <section className="caveats">
          {cmp.caveats.map((c) => <div key={c}>caveat: {c}</div>)}
        </section>
      )}
      <section>
        <h3>Top findings</h3>
        {top.length ? <FindingsList findings={top} /> : <p className="muted">No regressions or warnings.</p>}
        <button className="link" onClick={onShowFindings}>All {cmp.findings.length} findings →</button>
      </section>
    </div>
  )
}

const TONE_COLORS: Record<string, string> = {
  regression: '#f05252',
  improvement: '#31c48d',
  added: '#76a9fa',
  removed: '#6b7280',
  unchanged: '#4b5563',
}

function GraphExplorer({ cmp }: { cmp: Comparison }) {
  const [view, setView] = useState<View>('comparison')
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const findings = useMemo(() => findingIndex(cmp), [cmp])
  const graph = useMemo(() => buildGraph(cmp, view), [cmp, view])

  const q = query.trim().toLowerCase()
  const nodes: Node[] = graph.nodes.map((n) => {
    const r = n.row_data
    const calls =
      view === 'comparison'
        ? `${r.baseline?.calls ?? 0} → ${r.modified?.calls ?? 0} calls`
        : `${(view === 'baseline' ? r.baseline : r.modified)?.calls ?? 0} calls`
    const dim = q !== '' && !n.id.toLowerCase().includes(q)
    return {
      id: n.id,
      position: { x: n.depth * 300, y: n.row * 90 },
      data: {
        label: (
          <div className="node-label">
            <div className="node-name">{n.id}</div>
            <div className="node-meta">
              {calls}
              {n.worst ? ` · ${n.worst}` : ''}
            </div>
          </div>
        ),
      },
      style: {
        background: '#111827',
        color: '#e5e7eb',
        border: `2px ${n.tone === 'removed' ? 'dashed' : 'solid'} ${TONE_COLORS[n.tone]}`,
        borderRadius: 8,
        width: 250,
        opacity: dim ? 0.25 : 1,
        boxShadow: n.id === selected ? '0 0 0 3px #fbbf24' : undefined,
      },
    }
  })
  const edges: Edge[] = graph.edges.map((e) => {
    const color =
      e.status === 'added' ? TONE_COLORS.added
      : e.status === 'removed' ? TONE_COLORS.removed
      : e.status === 'changed' ? (e.modified > e.baseline ? TONE_COLORS.regression : TONE_COLORS.improvement)
      : '#6b7280'
    const label =
      view === 'comparison' ? (e.baseline === e.modified ? `${e.modified}×` : `${e.baseline}× → ${e.modified}×`)
      : `${view === 'baseline' ? e.baseline : e.modified}×`
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      label,
      animated: view === 'comparison' && e.status === 'changed',
      style: { stroke: color, strokeWidth: 2, strokeDasharray: e.status === 'removed' ? '6 4' : undefined },
      labelStyle: { fill: '#e5e7eb', fontSize: 11 },
      labelBgStyle: { fill: '#1f2937' },
    }
  })
  const row = selected ? cmp.functions.find((f) => f.function === selected) : undefined

  return (
    <div className="graph-layout">
      <div className="graph-toolbar">
        <div className="segmented" role="group" aria-label="Graph view">
          {(['baseline', 'modified', 'comparison'] as View[]).map((v) => (
            <button key={v} className={v === view ? 'active' : ''} onClick={() => setView(v)}>{v}</button>
          ))}
        </div>
        <input
          className="search"
          placeholder="Search functions…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search functions"
        />
        <div className="legend">
          {view === 'comparison' &&
            Object.entries(TONE_COLORS).map(([k, c]) => (
              <span key={k}><i style={{ background: c }} />{k}</span>
            ))}
        </div>
      </div>
      <div className="graph-body">
        <div className="graph-canvas">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            fitView
            nodesConnectable={false}
            onNodeClick={(_, n) => setSelected(n.id)}
            onPaneClick={() => setSelected(null)}
          >
            <Background />
            <MiniMap pannable zoomable />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <aside className="inspector">
          {row ? <FunctionDetails row={row} findings={findings.get(row.function) ?? []} /> : (
            <p className="muted">Click a function to inspect its recorded call counts, timings and findings.</p>
          )}
        </aside>
      </div>
    </div>
  )
}

function FunctionDetails({ row, findings }: { row: FunctionRow; findings: Finding[] }) {
  const metrics: [string, (a: NonNullable<FunctionRow['baseline']>) => string][] = [
    ['calls', (a) => String(a.calls)],
    ['generator resumes', (a) => String(a.resumes)],
    ['inclusive time', (a) => formatMs(a.inclusive_ns)],
    ['self time', (a) => formatMs(a.self_ns)],
    ['max depth', (a) => String(a.max_depth)],
    ['escaping exceptions', (a) => Object.entries(a.exceptions).map(([k, v]) => `${k}×${v}`).join(', ') || '—'],
  ]
  return (
    <div>
      <h3 className="fn-title">{row.function}</h3>
      {row.location && <div className="muted">{row.location.path}:{row.location.line} · {row.status}</div>}
      <table className="metrics">
        <thead><tr><th /><th>baseline</th><th>modified</th></tr></thead>
        <tbody>
          {metrics.map(([label, f]) => (
            <tr key={label}>
              <td>{label}</td>
              <td>{row.baseline ? f(row.baseline) : '—'}</td>
              <td>{row.modified ? f(row.modified) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">Timings are from one instrumented run per side.</p>
      {findings.length > 0 && <FindingsList findings={findings} />}
    </div>
  )
}

function FindingsList({ findings }: { findings: Finding[] }) {
  if (!findings.length) return <p className="muted">No findings.</p>
  return (
    <ul className="findings">
      {findings.map((f) => (
        <li key={f.id} className={`finding sev-${f.severity}`}>
          <div className="finding-head">
            <span className={`badge sev-${f.severity}`}>{f.severity}</span>
            <span className="finding-title">{f.title}</span>
            {f.confidence !== 'deterministic' && <span className="badge conf">{f.confidence}</span>}
          </div>
          {f.location && <div className="muted small">{f.location.path}:{f.location.line}</div>}
          <table className="evidence">
            <tbody>
              {Object.entries(f.evidence)
                .filter(([k]) => k !== 'relative_change')
                .map(([k, v]) => (
                  <tr key={k}>
                    <td>{k.replaceAll('_', ' ')}</td>
                    <td>{typeof v === 'number' && k.endsWith('_ns') ? formatMs(v) : String(v)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
          <div className="rule">why: {f.rule}</div>
        </li>
      ))}
    </ul>
  )
}

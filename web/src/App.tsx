import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { firstOccurrenceFrom } from './model/timeline'
import { Menu, Notice, SideTag, SeverityBadge } from './components/common'
import { EMPTY_SELECTION, type Selection, type Side } from './components/selection'
import { ErrorBoundary } from './components/ErrorBoundary'
import { Findings } from './components/Findings'
import { History, type HistoryItem } from './components/History'
import { Inspector } from './components/Inspector'
import { Overview } from './components/Overview'
import { Quickstart } from './components/Quickstart'
import { Welcome } from './components/Welcome'
import { Timeline, type Lane } from './components/Timeline'
import {
  DEMO_IDS,
  TABS,
  loadDemo,
  loadManifest,
  readHash,
  writeHash,
  type DemoId,
  type DemoManifest,
  type Tab,
} from './demo'
import { leadFinding } from './model/comparison'
import { formatCount, revisionText } from './model/format'
import { callersOf } from './model/graph'
import { buildSession, checkSelection, LinkError, type LoadedFile, type Session } from './model/link'
import { comparisonMarkdown } from './model/markdown'
import { MAX_SESSION_BYTES } from './model/validate'

interface Entry {
  key: string
  title: string
  kind: 'demo' | 'import'
  demo: DemoId | null
  session: Session
  files: LoadedFile[]
  bytes: number
}

interface UiError {
  message: string
  recovery?: string
}

/** Read files the user chose. Nothing is read unless the whole selection is within the limits. */
async function readFiles(files: File[], kept?: { size: number }): Promise<LoadedFile[]> {
  checkSelection(files, kept)
  return Promise.all(files.map(async (f) => ({ name: f.name, text: await f.text() })))
}

/** The function of the most important finding, selected when a dataset opens. */
function leadFn(s: Session): string | null {
  return s.comparison ? (leadFinding(s.comparison)?.function ?? null) : null
}

// React Flow is only needed for the call graph tab.
const Account = lazy(() => import('./components/Account'))
const GraphView = lazy(() => import('./components/GraphView').then((m) => ({ default: m.GraphView })))

const TAB_MARK: Record<Tab, string> = { overview: '▦', timeline: '≋', graph: '◇', findings: '≡' }
const TAB_LABEL: Record<Tab, string> = { overview: 'Overview', timeline: 'Timeline', graph: 'Call graph', findings: 'Findings' }
let importCounter = 0

export default function App() {
  const [manifest, setManifest] = useState<DemoManifest | null>(null)
  const [entries, setEntries] = useState<Entry[]>([])
  const [activeKey, setActiveKey] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('overview')
  const [selection, setSelection] = useState<Selection>(EMPTY_SELECTION)
  const [initialLink] = useState(() => readHash(window.location.hash))
  const [loading, setLoading] = useState<string | null>(() => initialLink.demo ? 'Loading the example…' : null)
  const [error, setError] = useState<UiError | null>(null)
  const [quickstart, setQuickstart] = useState(false)
  // The inspector is extra detail: closed until asked for.
  const [inspectorOpen, setInspectorOpen] = useState(false)
  // Only the most recent load may change what is shown.
  const latest = useRef(0)
  const entriesRef = useRef<Entry[]>([])
  const accountDialog = useRef<HTMLDialogElement>(null)
  const [accountOpened, setAccountOpened] = useState(false)
  const importInput = useRef<HTMLInputElement>(null)
  const attachInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    entriesRef.current = entries
  }, [entries])

  const active = entries.find((e) => e.key === activeKey) ?? null
  const session = active?.session ?? null
  const cmp = session?.comparison ?? null
  const demoInfo = active?.demo ? (manifest?.scenarios.find((s) => s.id === active.demo) ?? null) : null

  const addEntry = useCallback((entry: Entry) => {
    setEntries((prev) => {
      const next = [...prev.filter((e) => e.key !== entry.key), entry]
      // Respect the memory budget by forgetting the oldest imported files first.
      let total = next.reduce((n, e) => n + e.bytes, 0)
      while (total > MAX_SESSION_BYTES) {
        const victim = next.findIndex((e) => e.kind === 'import' && e.key !== entry.key)
        if (victim < 0) break
        total -= next[victim].bytes
        next.splice(victim, 1)
      }
      return next
    })
    setActiveKey(entry.key)
  }, [])

  /** Fetches a demo; changes state only when the fetch settles (safe to call from an effect). */
  const fetchDemo = useCallback(
    (id: DemoId, load: number, initial?: { tab?: Tab | null; fn?: string | null }) => {
      const apply = (s: Session) => {
        setTab(initial?.tab ?? 'overview')
        const fn = initial?.fn && s.comparison?.functions.some((r) => r.function === initial.fn) ? initial.fn : leadFn(s)
        setSelection({ ...EMPTY_SELECTION, fn })
      }
      loadDemo(id).then(
        ({ session: s, files }) => {
          if (load !== latest.current) return
          setLoading(null)
          addEntry({
            key: `demo:${id}`,
            title: `Demo: ${id}`,
            kind: 'demo',
            demo: id,
            session: s,
            files,
            bytes: files.reduce((n, f) => n + f.text.length, 0),
          })
          apply(s)
        },
        (e: unknown) => {
          if (load !== latest.current) return
          setLoading(null)
          setError({
            message: (e as Error).message,
            recovery: 'Reload the page. If you built the site yourself, run the web build again.',
          })
        },
      )
    },
    [addEntry],
  )

  const openDemo = useCallback(
    (id: DemoId, initial?: { tab?: Tab | null; fn?: string | null }) => {
      const load = ++latest.current
      setError(null)
      const existing = entriesRef.current.find((e) => e.key === `demo:${id}`)
      if (existing) {
        const s = existing.session
        setLoading(null)
        setActiveKey(existing.key)
        setTab(initial?.tab ?? 'overview')
        const fn = initial?.fn && s.comparison?.functions.some((r) => r.function === initial.fn) ? initial.fn : leadFn(s)
        setSelection({ ...EMPTY_SELECTION, fn })
        return
      }
      setLoading(`Loading the ${id} demo…`)
      fetchDemo(id, load, initial)
    },
    [fetchDemo],
  )

  // Shared demo links open their recording directly. The bare URL opens the welcome screen.
  useEffect(() => {
    const ctrl = new AbortController()
    loadManifest(ctrl.signal).then(setManifest, () => {})
    if (initialLink.demo) fetchDemo(initialLink.demo, ++latest.current, { tab: initialLink.tab, fn: initialLink.fn })
    return () => ctrl.abort()
  }, [fetchDemo, initialLink])

  // A pasted demo link, or back/forward, opens that demo state.
  useEffect(() => {
    const onHash = () => {
      const link = readHash(window.location.hash)
      if (link.demo) openDemo(link.demo, { tab: link.tab, fn: link.fn })
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [openDemo])

  // Shareable links carry demo state only. Imported data never reaches the URL.
  useEffect(() => {
    if (!active) return
    const url = new URL(window.location.href)
    const fnOk = active.demo && selection.fn && cmp?.functions.some((r) => r.function === selection.fn)
    url.hash = active.demo ? writeHash({ demo: active.demo, tab, fn: fnOk ? selection.fn : null }) : ''
    if (url.href !== window.location.href) window.history.replaceState(null, '', url.href)
  }, [active, tab, selection.fn, cmp])

  const onImport = async (list: FileList | null) => {
    if (!list || list.length === 0) return
    const files = [...list]
    const load = ++latest.current
    setError(null)
    setLoading(`Reading ${files.length} file${files.length === 1 ? '' : 's'} locally…`)
    try {
      const loaded = await readFiles(files)
      if (load !== latest.current) return
      const s = buildSession(loaded)
      importCounter += 1
      addEntry({
        key: `import:${importCounter}`,
        title: s.files.comparison ?? s.files.modified ?? s.files.baseline ?? 'Imported files',
        kind: 'import',
        demo: null,
        session: s,
        files: loaded,
        bytes: s.bytes,
      })
      setTab('overview')
      setSelection({ ...EMPTY_SELECTION, fn: leadFn(s) })
    } catch (e) {
      if (load !== latest.current) return
      setError({
        message: (e as Error).message,
        recovery: e instanceof LinkError ? e.recovery : 'Check that the files were written by DeltaFrame.',
      })
    } finally {
      if (load === latest.current) setLoading(null)
    }
  }

  const onAttach = async (list: FileList | null) => {
    if (!active || !list || list.length === 0) return
    const files = [...list]
    const cmpFile = active.files.find((f) => f.name === active.session.files.comparison) ?? active.files[0]
    const load = ++latest.current
    try {
      const extra = await readFiles(files, { size: cmpFile.text.length })
      if (load !== latest.current) return
      const s = buildSession([cmpFile, ...extra])
      addEntry({ ...active, session: s, files: [cmpFile, ...extra], bytes: s.bytes })
      setError(null)
    } catch (e) {
      if (load !== latest.current) return
      setError({ message: (e as Error).message, recovery: e instanceof LinkError ? e.recovery : undefined })
    }
  }

  const removeEntry = (key: string) => {
    setEntries((prev) => prev.filter((e) => e.key !== key))
    if (key === activeKey) openDemo('orders')
  }
  const clearImports = () => {
    setEntries((prev) => prev.filter((e) => e.kind === 'demo'))
    if (active?.kind === 'import') openDemo('orders')
  }

  const download = (name: string, text: string, type: string) => {
    const url = URL.createObjectURL(new Blob([text], { type }))
    const a = document.createElement('a')
    a.href = url
    a.download = name
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const select = useCallback((next: Partial<Selection>) => setSelection((s) => ({ ...s, ...next })), [])
  const selectFn = useCallback((fn: string | null) => setSelection({ ...EMPTY_SELECTION, fn }), [])

  // The selected function's main caller (most calls in the modified run) is highlighted too.
  const callerFn = useMemo(() => {
    if (!selection.fn) return null
    if (cmp) {
      const c = callersOf(cmp, selection.fn)
        .filter((x) => x.caller !== null)
        .sort((a, b) => b.modified - a.modified || b.baseline - a.baseline)[0]
      return c?.caller ?? null
    }
    const t = session?.modified ?? session?.baseline
    const edge = t?.edges
      .filter((e) => e.callee === selection.fn && e.caller !== null)
      .sort((a, b) => b.calls - a.calls)[0]
    return edge?.caller ?? null
  }, [selection.fn, cmp, session])

  // Open the timeline at the first modified-run call of `fn` made by `caller` (the caller
  // edge the Overview names), so the replay starts where the regression is.
  const replay = (fn: string, caller: string | null = null) => {
    setTab('timeline')
    const t = session?.modified
    const first = t ? firstOccurrenceFrom(t, fn, caller) : undefined
    setSelection({ fn, inv: first !== undefined ? { side: 'modified', index: first } : null, group: null })
  }

  const lanes: Lane[] = useMemo(() => {
    if (!session) return []
    const out: Lane[] = []
    if (session.baseline)
      out.push({
        side: 'baseline',
        trace: session.baseline,
        label: session.baseline.meta.label ?? (session.kind === 'single' ? 'Recording' : 'Baseline'),
      })
    if (session.modified)
      out.push({ side: 'modified', trace: session.modified, label: session.modified.meta.label ?? 'Modified' })
    return out
  }, [session])

  const availableTabs = TABS.filter((t) => (t === 'graph' || t === 'findings' ? cmp !== null : true))
  const currentTab = availableTabs.includes(tab) ? tab : 'overview'
  const onTabKey = (e: React.KeyboardEvent) => {
    const i = availableTabs.indexOf(currentTab)
    const keys: Record<string, number> = {
      ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1,
      Home: 0, End: availableTabs.length - 1,
    }
    if (!(e.key in keys)) return
    e.preventDefault()
    const t = availableTabs[(keys[e.key] + availableTabs.length) % availableTabs.length]
    setTab(t)
    document.getElementById(`tab-${t}`)?.focus()
  }

  // Opening a comparison removes the welcome screen and the button that had focus, so move focus to the result.
  // A shared demo link starts at the top of the page as usual.
  const hadSession = useRef(initialLink.demo !== null)
  useEffect(() => {
    if (!session) {
      if (!loading) hadSession.current = false
      return
    }
    if (!hadSession.current) document.getElementById('main')?.focus({ preventScroll: true })
    hadSession.current = true
  }, [session, loading])

  const goHome = () => {
    latest.current++
    setActiveKey(null)
    setError(null)
    setLoading(null)
    setInspectorOpen(false)
    const url = new URL(window.location.href)
    url.hash = ''
    window.history.replaceState(null, '', url.href)
  }

  const historyItems: HistoryItem[] = entries.map((e) => ({ key: e.key, title: e.title, kind: e.kind, bytes: e.bytes }))
  const cmpText = active?.files.find((f) => f.name === active.session.files.comparison)?.text

  return (
    <div className="app">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <h1 className="brand">
          <button type="button" className="brand-home" onClick={goHome} aria-label="DeltaFrame home">
            <span className="brand-mark" aria-hidden="true">Δ</span>
            DeltaFrame
          </button>
        </h1>
        {session && <label className="demo-pick">
          <span className="sr-only">Demo</span>
          <select
            value={active?.demo ?? ''}
            onChange={(e) => {
              if ((DEMO_IDS as readonly string[]).includes(e.target.value)) openDemo(e.target.value as DemoId)
            }}
          >
            {!active?.demo && <option value="">Imported files</option>}
            {DEMO_IDS.map((id) => (
              <option key={id} value={id}>
                Demo: {manifest?.scenarios.find((s) => s.id === id)?.title ?? id}
              </option>
            ))}
          </select>
        </label>}
        <div className="topbar-actions">
          <button type="button" className="account-trigger" onClick={() => {
            setAccountOpened(true)
            accountDialog.current?.showModal()
          }}>Saved history</button>
          {session && <button type="button" onClick={() => importInput.current?.click()}>
            Import…
          </button>}
          <input
            ref={importInput}
            type="file"
            accept=".json,application/json"
            multiple
            hidden
            aria-label="Import DeltaFrame files"
            data-testid="import-input"
            onChange={(e) => {
              void onImport(e.target.files)
              e.target.value = ''
            }}
          />
          {session && <button type="button" onClick={() => setQuickstart(true)}>
            How to record
          </button>}
          {entries.length > 0 && <Menu label="More">
            <History
              items={historyItems}
              activeKey={activeKey}
              budget={MAX_SESSION_BYTES}
              onOpen={(key) => {
                latest.current++
                setLoading(null)
                setActiveKey(key)
                setSelection(EMPTY_SELECTION)
                setError(null)
              }}
              onRemove={removeEntry}
              onClear={clearImports}
            />
            {cmp && (
              <div className="more-group" role="group" aria-label="Download">
                <button
                  type="button"
                  onClick={() =>
                    download('deltaframe-comparison.json', cmpText ?? JSON.stringify(cmp, null, 1), 'application/json')
                  }
                >
                  ⤓ Download JSON
                </button>
                <button
                  type="button"
                  title="Function and file names from the recorded code may be sensitive"
                  onClick={() => download('deltaframe-report.md', comparisonMarkdown(cmp), 'text/markdown')}
                >
                  ⤓ Download Markdown
                </button>
              </div>
            )}
          </Menu>}
        </div>
      </header>

      {loading && (
        <div className="loading" role="status">
          {loading}{' '}
          <button
            type="button"
            onClick={() => {
              latest.current++
              setLoading(null)
            }}
          >
            Cancel
          </button>
        </div>
      )}
      {error && (
        <div className="error-bar" role="alert">
          <div>
            <strong>Could not open that.</strong> {error.message}
            {error.recovery && <div className="muted">{error.recovery}</div>}
            {active && <div className="muted">Still showing: {active.title}.</div>}
          </div>
          <button type="button" onClick={() => setError(null)}>
            Dismiss
          </button>
        </div>
      )}

      <div className={session ? 'workspace' : 'workspace workspace-empty'}>
        {session && (
          <nav className="tabs" aria-label="Views">
            <div role="tablist" aria-label="Views" onKeyDown={onTabKey} className="tablist">
              {availableTabs.map((t) => (
                <button
                  key={t}
                  id={`tab-${t}`}
                  type="button"
                  role="tab"
                  aria-selected={currentTab === t}
                  aria-controls="main"
                  tabIndex={currentTab === t ? 0 : -1}
                  onClick={() => setTab(t)}
                >
                  <span className="tab-mark" aria-hidden="true">{TAB_MARK[t]}</span>
                  {TAB_LABEL[t]}
                  {t === 'findings' && cmp && (
                    <span className="count">{cmp.findings.filter((f) => f.severity !== 'info').length}</span>
                  )}
                </button>
              ))}
            </div>
          </nav>
        )}
        <div className="workspace-content">
          {session && (
            <div className="workspace-toolbar">
              <RunStrip session={session} />
              <div className="workspace-actions">
                <button
                  type="button"
                  className="inspector-toggle"
                  aria-expanded={inspectorOpen}
                  aria-controls="inspector"
                  onClick={() => setInspectorOpen((o) => !o)}
                >
                  {inspectorOpen ? 'Hide inspector' : 'Show inspector'}
                </button>
                {active?.kind === 'import' && session.kind === 'comparison' && (
                  <>
                    <button type="button" className="attach" onClick={() => attachInput.current?.click()}>
                      Attach the two recordings…
                    </button>
                    <input
                      ref={attachInput}
                      type="file"
                      accept=".json"
                      multiple
                      hidden
                      aria-label="Attach trace files"
                      onChange={(e) => {
                        void onAttach(e.target.files)
                        e.target.value = ''
                      }}
                    />
                  </>
                )}
              </div>
            </div>
          )}

          <main
            id="main"
            tabIndex={-1}
            className={`layout${session && inspectorOpen ? '' : ' layout-solo'}`}
            role={session ? 'tabpanel' : undefined} aria-labelledby={session ? `tab-${currentTab}` : undefined}>
            <section className="main-panel">
              <ErrorBoundary resetKey={`${activeKey}:${currentTab}`} onReset={() => openDemo('orders')}>
                {!session && (
                  <Welcome
                    onExample={openDemo}
                    onImport={(files) => void onImport(files)}
                    onBrowse={() => importInput.current?.click()}
                    onQuickstart={() => setQuickstart(true)}
                  />
                )}
                {session && currentTab === 'overview' && (
                  <Overview
                    session={session}
                    demo={demoInfo}
                    onReplay={replay}
                    onGraph={(fn) => {
                      setTab('graph')
                      selectFn(fn)
                    }}
                    onFindings={() => setTab('findings')}
                    onSelectFn={selectFn}
                    onQuickstart={() => setQuickstart(true)}
                  />
                )}
                {session &&
                  currentTab === 'timeline' &&
                  (lanes.length ? (
                    <Timeline key={activeKey} lanes={lanes} selection={selection} callerFn={callerFn} onSelect={select} />
                  ) : (
                    <Notice>
                      The timeline needs the recordings. Import this comparison together with its two trace files, or use
                      “Attach the two recordings”.
                    </Notice>
                  ))}
                {cmp && currentTab === 'graph' && (
                  <Suspense fallback={<p className="muted">Loading the call graph…</p>}>
                    <GraphView cmp={cmp} selectedFn={selection.fn} onSelectFn={selectFn} />
                  </Suspense>
                )}
                {cmp && currentTab === 'findings' && (
                  <Findings cmp={cmp} selectedFn={selection.fn} onSelectFn={selectFn} />
                )}
              </ErrorBoundary>
            </section>
            {session && inspectorOpen && (
              <aside id="inspector" className="side-panel" aria-label="Inspector">
                <ErrorBoundary
                  resetKey={`${activeKey}:${selection.fn}:${selection.inv?.index}`}
                  onReset={() => setSelection(EMPTY_SELECTION)}
                >
                  <Inspector session={session} selection={selection} onSelect={select} />
                </ErrorBoundary>
              </aside>
            )}
          </main>
        </div>
      </div>

      <footer className="footer muted small">
        {active?.kind === 'demo' && manifest
          ? `Demo recordings generated ${manifest.generatedAt.slice(0, 10)} (UTC) on ${manifest.environment.system ?? 'an unknown OS'} with Python ${manifest.environment.python ?? '?'}; timings are from that machine.`
          : 'Imported code and recordings stay in this tab and nothing is uploaded.'}
        <a href={import.meta.env.BASE_URL + 'privacy.html'}>Privacy</a>
        <a href={import.meta.env.BASE_URL + 'terms.html'}>Terms of Use</a>
      </footer>
      <dialog ref={accountDialog} className="account-dialog" aria-label="Saved history">
        <form method="dialog"><button type="submit" aria-label="Close saved history">Close</button></form>
        {accountOpened && <ErrorBoundary resetKey={String(accountOpened)} onReset={() => {
          setAccountOpened(false)
          accountDialog.current?.close()
        }}>
          <Suspense fallback={<p role="status">Opening saved history…</p>}>
            <Account
              summary={cmp ? { example: active?.demo ?? null, beforeCalls: cmp.baseline.totals.calls, afterCalls: cmp.modified.totals.calls } : null}
              onOpenExample={(id) => { accountDialog.current?.close(); openDemo(id) }}
            />
          </Suspense>
        </ErrorBoundary>}
      </dialog>
      <Quickstart open={quickstart} onClose={() => setQuickstart(false)} />
    </div>
  )
}

function RunStrip({ session }: { session: Session }) {
  const cmp = session.comparison
  const sides = (['baseline', 'modified'] as const).flatMap((side) => {
    const s = cmp?.[side]
    const t = side === 'baseline' ? session.baseline : session.modified
    if (!s && !t) return []
    const issues = s?.reliability?.issues.map((i) => i.code) ?? t?.meta.issues ?? []
    const truncated = s?.truncated ?? t?.meta.truncated ?? false
    return [
      {
        side: side as Side,
        label: s?.label ?? t?.meta.label ?? side,
        script: s?.script ?? t!.meta.script,
        revision: s?.git ?? t?.meta.git ?? null,
        outcome: s?.outcome ?? t!.meta.outcome,
        calls: s?.totals.calls ?? t!.meta.totals.calls,
        status: issues.length
          ? `unreliable: ${issues.join(', ')}`
          : truncated
            ? 'complete counts, timeline capped'
            : 'complete',
        tone: issues.length ? 'warn' : truncated ? 'info' : 'ok',
      },
    ]
  })
  const verdict = cmp?.summary.verdict
  return (
    <div className="runstrip">
      {sides.map((s) => (
        <div key={s.side} className={`run run-${s.side}`}>
          <SideTag side={s.side}>{s.label}</SideTag>
          <span className="run-meta">
            <code>{s.script}</code>{s.revision && <> · {revisionText(s.revision)}</>}
            {s.outcome !== 'completed' && <> · {s.outcome}</>} · <span className="num">{formatCount(s.calls)}</span> calls
          </span>
          <span className={`tag tag-${s.tone}`}>{s.status}</span>
        </div>
      ))}
      {cmp && (
        <div className={`verdict verdict-${verdict}`}>
          {verdict === 'regression' && cmp.summary.worst_regression_severity && (
            <>
              <SeverityBadge severity={cmp.summary.worst_regression_severity} /> regression
            </>
          )}
          {verdict === 'inconclusive' && <>⚠ inconclusive</>}
          {verdict === 'no_regression' && cmp.summary.advisory_findings === 0 && <>✓ no structural regressions</>}
          {verdict === 'no_regression' && cmp.summary.advisory_findings > 0 && (
            <span title="Advisory findings are call-volume heuristics: shown, never used for the verdict or --fail-on.">
              ✓ no gating regressions · {cmp.summary.advisory_findings} advisory
            </span>
          )}
        </div>
      )}
    </div>
  )
}

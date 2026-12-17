import { useMemo, useState } from 'react'
import { SEVERITIES, type Comparison, type Finding, type Severity } from '../model/comparison'
import { kindLabel } from '../model/format'
import { FnName, SeverityBadge } from './common'

interface Props {
  cmp: Comparison
  selectedFn: string | null
  onSelectFn: (fn: string | null) => void
}

export function Findings({ cmp, selectedFn, onSelectFn }: Props) {
  const [query, setQuery] = useState('')
  const [showInfo, setShowInfo] = useState(false)
  const [severities, setSeverities] = useState<Set<Severity>>(new Set(SEVERITIES))
  const [open, setOpen] = useState<string | null>(null)

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return cmp.findings.filter(
      (f) =>
        severities.has(f.severity) &&
        (showInfo || f.severity !== 'info') &&
        (!q || f.title.toLowerCase().includes(q) || (f.function ?? '').toLowerCase().includes(q) || f.kind.includes(q)),
    )
  }, [cmp, query, showInfo, severities])

  const toggle = (s: Severity) => {
    const next = new Set(severities)
    if (next.has(s)) next.delete(s)
    else next.add(s)
    setSeverities(next)
  }

  return (
    <div className="findings">
      <div className="filters" role="search">
        <label className="search">
          <span className="sr-only">Search findings</span>
          <input type="search" placeholder="Search findings, functions…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <fieldset className="sev-filter">
          <legend className="sr-only">Severities</legend>
          {SEVERITIES.filter((s) => s !== 'info').map((s) => (
            <label key={s}>
              <input type="checkbox" checked={severities.has(s)} onChange={() => toggle(s)} />{' '}
              <SeverityBadge severity={s} /> <span className="num">{cmp.summary.findings_by_severity[s] ?? 0}</span>
            </label>
          ))}
          <label>
            <input type="checkbox" checked={showInfo} onChange={(e) => setShowInfo(e.target.checked)} /> include{' '}
            {cmp.summary.findings_by_severity.info ?? 0} informational
          </label>
        </fieldset>
      </div>
      <p className="muted small" aria-live="polite">
        {rows.length} of {cmp.findings.length} findings shown. Severities and rules come from the comparison file.
      </p>
      <ol className="finding-list">
        {rows.slice(0, 500).map((f) => (
          <FindingRow
            key={f.id}
            f={f}
            selected={f.function !== null && f.function === selectedFn}
            open={open === f.id}
            onToggle={() => setOpen(open === f.id ? null : f.id)}
            onSelect={() => onSelectFn(f.function)}
          />
        ))}
      </ol>
      {rows.length > 500 && <p className="muted">Showing the first 500; refine the search to see others.</p>}
    </div>
  )
}

function FindingRow({
  f,
  selected,
  open,
  onToggle,
  onSelect,
}: {
  f: Finding
  selected: boolean
  open: boolean
  onToggle: () => void
  onSelect: () => void
}) {
  return (
    <li className={`finding${selected ? ' finding-selected' : ''}${f.inconclusive ? ' finding-inconclusive' : ''}`}>
      <div className="finding-head">
        <SeverityBadge severity={f.severity} muted={f.inconclusive} />
        <span className="kind">{kindLabel(f.kind)}</span>
        {f.confidence !== 'deterministic' && <span className="tag">{f.confidence}</span>}
        {f.inconclusive && <span className="tag tag-warn">inconclusive: {f.inconclusive_reasons.join(', ')}</span>}
        <span className={`dir dir-${f.direction}`}>{f.direction}</span>
      </div>
      <button type="button" className="finding-title link" onClick={onSelect} aria-pressed={selected}>
        {f.function ? <FnName id={f.function} /> : 'Whole program'}
      </button>
      <p className="finding-text">{f.title}</p>
      <button type="button" className="disclose" aria-expanded={open} onClick={onToggle}>
        {open ? 'Hide evidence' : 'Evidence and rule'}
      </button>
      {open && (
        <div className="finding-body">
          <table className="mini">
            <tbody>
              {Object.entries(f.evidence)
                .filter(([k]) => k !== 'relative_change')
                .map(([k, v]) => (
                  <tr key={k}>
                    <th scope="row">{k.replace(/_/g, ' ')}</th>
                    <td className="num">{v !== null && typeof v === 'object' ? JSON.stringify(v) : String(v)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
          <p>
            <span className="label">Rule</span> {f.rule}
          </p>
          {f.location && (
            <p className="muted">
              <code>
                {f.location.path}:{f.location.line}
              </code>
            </p>
          )}
          <details>
            <summary>Raw finding</summary>
            <pre>{JSON.stringify(f, null, 1)}</pre>
          </details>
        </div>
      )}
    </li>
  )
}

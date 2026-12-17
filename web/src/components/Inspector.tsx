import { findingIndex, type Aggregate } from '../model/comparison'
import { formatCount, formatNs, kindLabel } from '../model/format'
import { callersOf } from '../model/graph'
import type { Session } from '../model/link'
import { ENTRIES, STATUSES, callerChain, type TraceIndex } from '../model/trace'
import { occurrenceNumber } from '../model/timeline'
import { FnName, SeverityBadge, SideTag } from './common'
import type { Selection, Side } from './selection'

const STATUS_TEXT: Record<string, string> = {
  return: 'returned normally',
  exception: 'an exception escaped this segment',
  yield: 'suspended (yield or await); continues later as a new segment',
  closed: 'generator closed (GeneratorExit): normal control flow',
  unclosed: 'still open when recording stopped, or its exit was not paired',
}
const ENTRY_TEXT: Record<string, string> = {
  call: 'a new call',
  resume: 'a resumed generator or coroutine',
  throw: 'resumed with an exception thrown in',
}

interface Props {
  session: Session
  selection: Selection
  onSelect: (next: Partial<Selection>) => void
}

export function Inspector({ session, selection, onSelect }: Props) {
  const traceOf = (side: Side): TraceIndex | null => (side === 'baseline' ? session.baseline : session.modified)
  const inv = selection.inv
  const invTrace = inv ? traceOf(inv.side) : null
  return (
    <div className="inspector">
      {!selection.fn && !inv && (
        <p className="muted hint">
          Select a finding, a node in the call graph or a segment in the timeline to see its evidence here.
        </p>
      )}
      {inv && invTrace && inv.index < invTrace.n && (
        <InvocationPanel side={inv.side} trace={invTrace} index={inv.index} onSelect={onSelect} />
      )}
      {selection.group && selection.group.indices.length > 1 && (
        <GroupPanel
          side={selection.group.side}
          trace={traceOf(selection.group.side)}
          indices={selection.group.indices}
          onPick={(i) => onSelect({ inv: { side: selection.group!.side, index: i } })}
        />
      )}
      {selection.fn && <FunctionPanel session={session} fn={selection.fn} onSelect={onSelect} />}
    </div>
  )
}

function InvocationPanel({
  side,
  trace,
  index,
  onSelect,
}: {
  side: Side
  trace: TraceIndex
  index: number
  onSelect: Props['onSelect']
}) {
  const f = trace.functions[trace.fn[index]]
  const chain = callerChain(trace, index)
  const status = STATUSES[trace.status[index]]
  const entry = ENTRIES[trace.entry[index]]
  const agg = trace.aggregates[trace.fn[index]]
  const excTypes = Object.entries(agg.exceptions)
  return (
    <section className="panel" aria-labelledby="inv-title">
      <h3 id="inv-title">
        <SideTag side={side} /> segment
      </h3>
      <p className="fn-big">
        <FnName id={f.id} strong />
      </p>
      <p className="muted">
        defined in <code>{f.path}</code>
        {f.first_line > 0 ? ` at line ${f.first_line}` : ''} · occurrence {occurrenceNumber(trace, index)} of{' '}
        {formatCount(trace.byFn[trace.fn[index]].length)} recorded
      </p>
      <h4>This segment</h4>
      <dl className="kv">
        <dt>Start</dt>
        <dd className="num">{formatNs(trace.start[index])} after the run started</dd>
        <dt>Duration</dt>
        <dd className="num">{formatNs(trace.dur[index])} (instrumented)</dd>
        <dt>Depth</dt>
        <dd className="num">{trace.depth[index]}</dd>
        <dt>Entry</dt>
        <dd>
          <code>{entry}</code>: {ENTRY_TEXT[entry]}
        </dd>
        <dt>Exit</dt>
        <dd>
          <code>{status}</code>: {STATUS_TEXT[status]}
        </dd>
      </dl>
      {status === 'exception' && excTypes.length > 0 && (
        <p className="note">
          Exception types for this function over the whole run:{' '}
          {excTypes.map(([t, n]) => `${t} ×${n}`).join(', ')}. Trace format v1 does not record which segment raised
          which type.
        </p>
      )}
      <h4>Caller chain</h4>
      {chain.length === 0 ? (
        <p className="muted">Called from the program entry.</p>
      ) : (
        <ol className="chain">
          {chain.map((i) => (
            <li key={i}>
              <button type="button" className="link" onClick={() => onSelect({ inv: { side, index: i }, group: null, fn: trace.functions[trace.fn[i]].id })}>
                <FnName id={trace.functions[trace.fn[i]].id} />
              </button>
            </li>
          ))}
          <li aria-current="true">
            <FnName id={f.id} strong />
          </li>
        </ol>
      )}
    </section>
  )
}

function GroupPanel({
  side,
  trace,
  indices,
  onPick,
}: {
  side: Side
  trace: TraceIndex | null
  indices: number[]
  onPick: (i: number) => void
}) {
  if (!trace) return null
  const counts = new Map<number, number>()
  for (const i of indices) counts.set(trace.fn[i], (counts.get(trace.fn[i]) ?? 0) + 1)
  return (
    <section className="panel">
      <h3>
        <SideTag side={side} /> {formatCount(indices.length)} segments under the cursor
      </h3>
      <p className="muted">They are narrower than a pixel at this zoom. Zoom in to separate them.</p>
      <ul className="plain">
        {[...counts.entries()].map(([fn, n]) => (
          <li key={fn}>
            <FnName id={trace.functions[fn].id} /> <span className="num">×{n}</span>
          </li>
        ))}
      </ul>
      <div className="pager">
        {indices.slice(0, 8).map((i, k) => (
          <button key={i} type="button" onClick={() => onPick(i)}>
            #{k + 1}
          </button>
        ))}
      </div>
    </section>
  )
}

function FunctionPanel({ session, fn, onSelect }: { session: Session; fn: string; onSelect: Props['onSelect'] }) {
  const cmp = session.comparison
  const row = cmp?.functions.find((r) => r.function === fn) ?? null
  const fromTrace = (t: TraceIndex | null): Aggregate | null => {
    const i = t?.fnById.get(fn)
    return t && i !== undefined ? t.aggregates[i] : null
  }
  const b = row ? row.baseline : fromTrace(session.baseline)
  const m = row ? row.modified : fromTrace(session.modified)
  const findings = cmp ? (findingIndex(cmp).get(fn) ?? []) : []
  const callers = cmp ? callersOf(cmp, fn) : []
  const callees = cmp ? cmp.edges.filter((e) => e.caller === fn) : []
  const timing = cmp?.repeat?.timing.find((r) => r.function === fn) ?? null
  const presence = b && m ? null : b ? 'Only in the baseline run (removed or not reached)' : m ? 'Only in the modified run (new or newly reached)' : 'Not present in the loaded recordings'
  return (
    <section className="panel" aria-labelledby="fn-title">
      <h3 id="fn-title">Function, whole run</h3>
      <p className="fn-big">
        <FnName id={fn} strong />
      </p>
      {row?.location && (
        <p className="muted">
          <code>{row.location.path}</code> line {row.location.line}
        </p>
      )}
      {presence && <p className="note">{presence}</p>}
      <table className="mini totals">
        <thead>
          <tr>
            <th scope="col">whole-run totals</th>
            <th scope="col" className="num">
              <SideTag side="baseline">base</SideTag>
            </th>
            <th scope="col" className="num">
              <SideTag side="modified">mod</SideTag>
            </th>
          </tr>
        </thead>
        <tbody>
          {(
            [
              ['calls', (a: Aggregate) => formatCount(a.calls)],
              ['resumes', (a: Aggregate) => formatCount(a.resumes)],
              ['inclusive time', (a: Aggregate) => formatNs(a.inclusive_ns)],
              ['self time', (a: Aggregate) => formatNs(a.self_ns)],
              ['max depth', (a: Aggregate) => String(a.max_depth)],
              [
                'escaping exceptions',
                (a: Aggregate) =>
                  Object.entries(a.exceptions)
                    .map(([t, n]) => `${t} ×${n}`)
                    .join(', ') || '0',
              ],
            ] as [string, (a: Aggregate) => string][]
          ).map(([label, fmt]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td className="num">{b ? fmt(b) : '—'}</td>
              <td className="num">{m ? fmt(m) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {timing ? (
        <>
          <h4>Timing over {timing.runs} paired runs</h4>
          <table className="mini">
            <tbody>
              <tr>
                <th scope="row">median (IQR)</th>
                <td className="num">
                  {formatNs(timing.baseline_median_ns)}
                  <div className="muted small">
                    {formatNs(timing.baseline_iqr_ns[0])}–{formatNs(timing.baseline_iqr_ns[1])}
                  </div>
                </td>
                <td className="num">
                  {formatNs(timing.modified_median_ns)}
                  <div className="muted small">
                    {formatNs(timing.modified_iqr_ns[0])}–{formatNs(timing.modified_iqr_ns[1])}
                  </div>
                </td>
              </tr>
              <tr>
                <th scope="row">paired delta</th>
                <td className="num" colSpan={2}>
                  {timing.paired_delta_median_ns >= 0 ? '+' : '−'}
                  {formatNs(Math.abs(timing.paired_delta_median_ns))} median; slower in {timing.pairs_slower} of{' '}
                  {timing.runs} pairs
                </td>
              </tr>
            </tbody>
          </table>
          <p className="muted small">Instrumented timings: advisory, never above low severity.</p>
        </>
      ) : (
        <p className="muted small">
          {cmp?.repeat ? 'No repeated timing statistics for this function.' : 'Times are from one instrumented run per side.'}
        </p>
      )}
      {findings.length > 0 && (
        <>
          <h4>Findings</h4>
          <ul className="plain findings-mini">
            {findings.map((f) => (
              <li key={f.id}>
                <SeverityBadge severity={f.severity} muted={f.inconclusive} /> <strong>{kindLabel(f.kind)}</strong>
                {f.inconclusive && <span className="tag tag-warn">inconclusive</span>}
                <div className="muted small">rule: {f.rule}</div>
              </li>
            ))}
          </ul>
        </>
      )}
      {callers.length > 0 && (
        <>
          <h4>Callers</h4>
          <EdgeTable rows={callers.map((c) => ({ id: c.caller, b: c.baseline, m: c.modified }))} onSelect={onSelect} />
        </>
      )}
      {callees.length > 0 && (
        <>
          <h4>Calls into</h4>
          <EdgeTable rows={callees.map((e) => ({ id: e.callee, b: e.baseline_calls, m: e.modified_calls }))} onSelect={onSelect} />
        </>
      )}
    </section>
  )
}

function EdgeTable({ rows, onSelect }: { rows: { id: string | null; b: number; m: number }[]; onSelect: Props['onSelect'] }) {
  return (
    <table className="mini">
      <tbody>
        {rows.slice(0, 12).map((r) => (
          <tr key={String(r.id)} className={r.b !== r.m ? 'row-changed' : ''}>
            <td>
              {r.id ? (
                <button type="button" className="link" onClick={() => onSelect({ fn: r.id, inv: null, group: null })}>
                  <FnName id={r.id} />
                </button>
              ) : (
                'program entry'
              )}
            </td>
            <td className="num">{r.b}</td>
            <td className="num">{r.m}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

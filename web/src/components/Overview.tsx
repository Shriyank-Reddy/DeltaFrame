import { useMemo } from 'react'
import type { Finding } from '../model/comparison'
import { leadFinding } from '../model/comparison'
import { evidenceValue, formatCount, formatNs, formatRatio, kindLabel, plural } from '../model/format'
import { callersOf, causeOf, type Cause } from '../model/graph'
import { compareCommand, type Session } from '../model/link'
import { segmentsStartedBy } from '../model/timeline'
import { ENTRIES, type TraceIndex } from '../model/trace'
import type { DemoInfo } from '../demo'
import { FindingTags, FnName, Notice, SeverityBadge, SideTag } from './common'

interface Props {
  session: Session
  demo: DemoInfo | null
  onReplay: (fn: string, caller: string | null) => void
  onGraph: (fn: string) => void
  onFindings: () => void
  onSelectFn: (fn: string) => void
  onQuickstart: () => void
}

export function Overview({ session, demo, onReplay, onGraph, onFindings, onSelectFn, onQuickstart }: Props) {
  const cmp = session.comparison
  if (!cmp) return <NoComparison session={session} onQuickstart={onQuickstart} />
  const lead = leadFinding(cmp, demo?.focalFunction)
  const callers = lead?.function ? callersOf(cmp, lead.function) : []
  const cause = lead?.function && lead.kind === 'call_count_increased' ? causeOf(cmp, lead.function) : null
  // Replay starts at the caller edge that grew, else at the busiest caller.
  const topCaller =
    cause?.caller ?? callers.find((c) => c.caller !== null && c.modified > 0)?.caller ?? callers[0]?.caller ?? null
  const hasTraces = session.baseline !== null && session.modified !== null
  const showActivity = hasTraces && (session.baseline!.n > 0 || session.modified!.n > 0)
  // Beginner headline ("Same report. 2 → 81 database queries"): curated words for a
  // verified demo, counts from the finding's own evidence.
  const ev = lead?.evidence ?? {}
  const plain =
    demo?.callsNoun && lead?.kind === 'call_count_increased' && typeof ev.baseline_calls === 'number' && typeof ev.modified_calls === 'number'
      ? { noun: demo.callsNoun, baseline: ev.baseline_calls, modified: ev.modified_calls }
      : null
  const nonInfo = cmp.findings.filter((f) => f.severity !== 'info').length

  const sm = cmp.summary
  const issueCodes = [
    ...new Set([cmp.baseline, cmp.modified].flatMap((r) => r.reliability?.issues.map((i) => i.code) ?? [])),
  ]
  return (
    <div className="overview">
      {sm.verdict === 'inconclusive' && (
        <div className="verdict-note">
          <Notice tone="warn">
            <strong>Inconclusive.</strong>{' '}
            {sm.inconclusive_findings > 0
              ? `${plural(sm.inconclusive_findings, 'finding')} ${sm.inconclusive_findings === 1 ? 'rests' : 'rest'} on facts the recordings cannot support`
              : 'No differences were found, but the recordings cannot support a clean result'}
            {issueCodes.length > 0 && ` (${issueCodes.join(', ')})`}. Inconclusive findings are shown for
            review and never trip <code>--fail-on</code>; <code>--fail-on-inconclusive</code> fails on them.
          </Notice>
        </div>
      )}
      <section className={showActivity ? 'hero hero-with-comparison' : 'hero'} aria-labelledby="lead-title">
        {lead ? (
          <>
            <div className="hero-copy">
              <div className="hero-head">
                <SeverityBadge severity={lead.severity} muted={lead.inconclusive} />
                <span className="kind">{kindLabel(lead.kind)}</span>
                <FindingTags f={lead} />
              </div>
              <h2 id="lead-title" className="hero-title">
                {plain ? (
                  <span className="plain-headline">
                    {demo?.sameExampleOutput && (
                      <span className="headline-context">Same {demo.outputNoun ?? 'output'}. </span>
                    )}
                    <span className="num baseline-value">{formatCount(plain.baseline)}</span> <span aria-hidden="true">→</span>
                    <span className="sr-only">to</span> <span className="num modified-value">{formatCount(plain.modified)}</span>{' '}
                    <span className="headline-unit">{plain.noun}</span>
                  </span>
                ) : lead.function ? (
                  <FnName id={lead.function} strong />
                ) : (
                  'Whole program'
                )}
              </h2>
              {!plain && <LeadEvidence finding={lead} />}
              {demo?.callerUnit === 'order' && cause ? (
                <p className="cause-line">The updated code looks up customers one order at a time, so the database does more work to produce the same report.</p>
              ) : (
                <CauseLine cause={cause} unit={demo?.callerUnit ?? null} />
              )}
              {demo && !plain && <OutputCheck demo={demo} />}
              <div className="hero-actions">
                {lead.function && hasTraces ? (
                  <button type="button" className="primary" onClick={() => onReplay(lead.function!, topCaller)}>
                    Replay finding
                  </button>
                ) : (
                  lead.function && (
                    <button type="button" className="primary" onClick={() => onGraph(lead.function!)}>
                      View call graph
                    </button>
                  )
                )}
              </div>
            </div>
          </>
        ) : (
          <div className="hero-copy">
            <h2 id="lead-title" className="hero-title">
              {sm.verdict === 'inconclusive' ? 'No differences found (inconclusive)' : 'No behavioral differences'}
            </h2>
            <p>
              The two recordings have the same functions, call counts, call paths and escaping exceptions
              {sm.verdict === 'inconclusive' ? ', as far as their unreliable parts allow.' : '.'}
            </p>
          </div>
        )}
        {showActivity && <RunActivity baseline={session.baseline!} modified={session.modified!} />}
      </section>

      <dl className="metrics" aria-label="Comparison metrics">
        {[
          { label: 'Total function calls', ...sm.total_calls },
          { label: 'Maximum call depth', ...sm.max_depth },
          { label: 'Escaping exceptions', baseline: cmp.baseline.totals.exceptions, modified: cmp.modified.totals.exceptions },
        ].map(({ label, baseline, modified }) => (
          <div className="metric" key={label}>
            <dt>{label}</dt>
            <dd>
              <span className="metric-baseline num"><span className="sr-only">Baseline </span>{formatCount(baseline)}</span>
              <span aria-hidden="true" className="metric-arrow">→</span>
              <span className="metric-modified num"><span className="sr-only">Modified </span>{formatCount(modified)}</span>
            </dd>
          </div>
        ))}
      </dl>

      {lead?.function && typeof ev.baseline_calls === 'number' && typeof ev.modified_calls === 'number' && (
        <section className="evidence-summary" aria-labelledby="evidence-title">
          <h3 id="evidence-title">Evidence</h3>
          <dl>
            {[
              { side: 'baseline' as const, label: 'Baseline', count: ev.baseline_calls },
              { side: 'modified' as const, label: 'Modified', count: ev.modified_calls },
            ].map(({ side, label, count }) => (
              <div className={`evidence-run evidence-${side}`} key={side}>
                <dt><SideTag side={side}>{label}</SideTag></dt>
                <dd>
                  <code>{shortName(lead.function!)}</code>
                  <strong className="num">{formatCount(count)} {count === 1 ? 'call' : 'calls'}</strong>
                </dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      <details className="overview-details">
        <summary>View evidence and comparison details</summary>
        <div className="details-body">
          {lead && (
            <div className="details-lead">
              {plain && lead.function && (
                <p className="details-fn">
                  Function <FnName id={lead.function} strong />
                </p>
              )}
              {plain && <LeadEvidence finding={lead} />}
              {demo?.callerUnit === 'order' && <CauseLine cause={cause} unit={demo.callerUnit} />}
              <CauseRest cause={cause} />
              {demo && plain && <OutputCheck demo={demo} />}
              <p className="rule">
                <span className="label">Rule</span> {lead.rule}{' '}
                <span className="nowrap">
                  <span aria-hidden="true">→</span> {lead.severity}
                </span>
              </p>
              <div className="hero-actions">
                {lead.function && hasTraces && (
                  <button type="button" onClick={() => onGraph(lead.function!)}>
                    Show callers in the call graph
                  </button>
                )}
                <button type="button" onClick={onFindings}>
                  All findings ({nonInfo} + {cmp.findings.length - nonInfo} info)
                </button>
              </div>
              <details className="source">
                <summary>Source of these numbers</summary>
                <p>
                  Finding <code>{lead.id}</code> in the comparison file, produced by <code>deltaframe compare</code>{' '}
                  from the two recordings. The viewer displays it; it does not compute severities.
                </p>
                {demo && (
                  <p>
                    Output check, by the demo generator:{' '}
                    {demo.outputCheck.split('`').map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}:{' '}
                    {demo.sameExampleOutput ? 'identical' : 'different'}.
                  </p>
                )}
                <pre>{JSON.stringify(lead, null, 1)}</pre>
              </details>
            </div>
          )}
      <aside className="facts" aria-label="Context">
        <div className="fact">
          <h3>Whole program</h3>
          <dl className="kv">
            <dt>Total calls</dt>
            <dd className="num">
              {formatCount(cmp.summary.total_calls.baseline)} → {formatCount(cmp.summary.total_calls.modified)}
            </dd>
            <dt>Outcome</dt>
            <dd>
              {cmp.baseline.outcome} → {cmp.modified.outcome}
            </dd>
            <dt>Max depth</dt>
            <dd className="num">
              {cmp.summary.max_depth.baseline} → {cmp.summary.max_depth.modified}
            </dd>
          </dl>
        </div>
        <div className="fact">
          <h3>Timing</h3>
          <p>
            {cmp.repeat
              ? `Instrumented medians over ${cmp.repeat.runs} paired runs per side. A timing finding needs every pair to move the same way, and stays at most low severity.`
              : 'One instrumented run per side. Timings include recorder overhead and machine noise: timing findings are unconfirmed and at most low severity. Use --repeat for paired runs.'}
          </p>
        </div>
        {cmp.repeat && (
          <div className={`fact ${cmp.repeat.variability.baseline.stable && cmp.repeat.variability.modified.stable ? '' : 'fact-warn'}`}>
            <h3>Repeated runs</h3>
            <p>
              {cmp.repeat.runs} paired runs per side, alternating order ({cmp.repeat.orders.join(' ')}),{' '}
              {cmp.repeat.warmups} warm-up pair{cmp.repeat.warmups === 1 ? '' : 's'} discarded.
            </p>
            <p>
              {cmp.repeat.variability.baseline.stable && cmp.repeat.variability.modified.stable
                ? 'Call counts, call paths and exceptions were identical in every run of each revision.'
                : `Structure varied between runs of the same revision (${cmp.repeat.variability.baseline.varying_functions} baseline, ${cmp.repeat.variability.modified.varying_functions} modified functions); findings on them are inconclusive.`}
            </p>
          </div>
        )}
        {lead?.function && callers.length > 0 && (
          <div className="fact">
            <h3>Called from</h3>
            <table className="mini">
              <thead>
                <tr>
                  <th scope="col">caller</th>
                  <th scope="col" className="num">
                    <SideTag side="baseline">base</SideTag>
                  </th>
                  <th scope="col" className="num">
                    <SideTag side="modified">mod</SideTag>
                  </th>
                </tr>
              </thead>
              <tbody>
                {callers.slice(0, 5).map((c) => (
                  <tr key={String(c.caller)} className={c.caller === topCaller ? 'row-hl' : ''}>
                    <td>
                      {c.caller ? (
                        <button type="button" className="link" onClick={() => onSelectFn(c.caller!)}>
                          <FnName id={c.caller} />
                        </button>
                      ) : (
                        'program entry'
                      )}
                    </td>
                    <td className="num">{c.baseline}</td>
                    <td className="num">{c.modified}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {demo?.context && (
          <div className="fact fact-curated">
            <h3>Example context</h3>
            <p className="curated-label">Curated explanation of the planted change, not detected by DeltaFrame</p>
            <p>{demo.context}</p>
          </div>
        )}
      </aside>
        </div>
      </details>

      {(cmp.caveats.length > 0 || session.notices.length > 0) && (
        <section className="caveats" aria-label="Caveats">
          {session.notices.map((n) => (
            <Notice key={n}>{n}</Notice>
          ))}
          {cmp.caveats.map((c) => (
            <Notice key={c} tone="warn">
              {c}
            </Notice>
          ))}
        </section>
      )}
      {!hasTraces && (
        <Notice>
          Only the comparison is loaded, so the timeline is unavailable. Use <strong>Import</strong> and select this
          comparison together with its two trace files to replay them.
        </Notice>
      )}
    </div>
  )
}

const shortName = (id: string) => id.split(':').pop() ?? id

const ACTIVITY_STEPS = 80
const CALL_ENTRY = ENTRIES.indexOf('call')

function sampledCalls(trace: TraceIndex, endNs: number) {
  let index = 0
  let count = 0
  return Array.from({ length: ACTIVITY_STEPS + 1 }, (_, step) => {
    const end = segmentsStartedBy(trace, step * endNs / ACTIVITY_STEPS)
    while (index < end) {
      if (trace.entry[index] === CALL_ENTRY) count++
      index++
    }
    return count
  })
}

function RunActivity({ baseline, modified }: { baseline: TraceIndex; modified: TraceIndex }) {
  const endNs = Math.max(baseline.endNs, modified.endNs, 1)
  const baselineCalls = useMemo(() => sampledCalls(baseline, endNs), [baseline, endNs])
  const modifiedCalls = useMemo(() => sampledCalls(modified, endNs), [modified, endNs])
  const ceiling = Math.max(2, Math.ceil(Math.max(baselineCalls[ACTIVITY_STEPS], modifiedCalls[ACTIVITY_STEPS]) / 2) * 2)
  const runs = [
    { label: 'Baseline', side: 'baseline', calls: baselineCalls },
    { label: 'Modified', side: 'modified', calls: modifiedCalls },
  ]
  return (
    <figure className="run-activity" aria-labelledby="activity-caption">
      <figcaption id="activity-caption">
        <h3>Activity <span>Calls over time</span></h3>
      </figcaption>
      <dl className="activity-legend" aria-label="Recorded calls by run">
        {runs.map(({ label, side, calls }) => (
          <div key={side} className={`activity-${side}`}>
            <dt>{label}</dt>
            <dd className="num">{formatCount(calls[ACTIVITY_STEPS])}</dd>
          </div>
        ))}
      </dl>
      <div className="activity-chart" aria-hidden="true">
        <div className="activity-values num">
          <span>{formatCount(ceiling)}</span><span>{formatCount(ceiling / 2)}</span><span>0</span>
        </div>
        <div className="activity-plot">
          {runs.map(({ side, calls }) => {
            const heights = calls.map((count) => 100 * (1 - count / ceiling))
            const points = heights.flatMap((y, i) => {
              const x = i * 100 / ACTIVITY_STEPS
              return i === 0 ? [[0, y]] : [[x, heights[i - 1]], [x, y]]
            })
            const edge = points.map(([x, y]) => `${x}% ${y}%`).join(', ')
            const stroke = [...points].reverse().map(([x, y]) => `${x}% ${Math.min(100, y + 1.1)}%`).join(', ')
            return (
              <div className={`activity-series activity-${side}`} key={side}>
                <div className="activity-fill" style={{ clipPath: `polygon(${edge}, 100% 100%, 0 100%)` }} />
                <div className="activity-line" style={{ clipPath: `polygon(${edge}, ${stroke})` }} />
              </div>
            )
          })}
        </div>
        <div className="activity-time num"><span>0</span><span>{formatNs(endNs / 2)}</span><span>{formatNs(endNs)}</span></div>
      </div>
    </figure>
  )
}

/** "In the modified run, load_customer called run_query 80 times, once per order." */
function CauseLine({ cause, unit }: { cause: Cause | null; unit: string | null }) {
  if (!cause) return null
  const rate =
    cause.perCallerCall === 1
      ? unit
        ? `, once per ${unit}`
        : `, once per call of ${shortName(cause.caller)}`
      : cause.perCallerCall !== null && Number.isInteger(cause.perCallerCall)
        ? `, ${cause.perCallerCall} times per call of ${shortName(cause.caller)}`
        : ''
  const rateHelp =
    cause.callerCalls !== null
      ? `${cause.caller} ran ${formatCount(cause.callerCalls)} times and called ${cause.callee} ${formatCount(cause.edgeCalls)} times (caller-edge counts from the comparison).` +
        (unit && cause.perCallerCall === 1 ? ` One ${shortName(cause.caller)} call per ${unit} is how the example is built.` : '')
      : undefined
  return (
    <div className="cause">
      <p className="cause-line" title={rateHelp}>
        In the modified run, <code title={cause.caller}>{shortName(cause.caller)}</code> called{' '}
        <code title={cause.callee}>{shortName(cause.callee)}</code>{' '}
        <span className="num">{formatCount(cause.edgeCalls)}</span> times{rate}.
      </p>
    </div>
  )
}

function OutputCheck({ demo }: { demo: DemoInfo }) {
  return (
    <p className={`output-check ${demo.sameExampleOutput ? 'output-same' : 'output-differs'}`}>
      <span aria-hidden="true">{demo.sameExampleOutput ? '✓' : '✗'}</span>{' '}
      {demo.sameExampleOutput ? 'Both versions printed identical output' : 'The two versions printed different output'}
    </p>
  )
}

/** The calls of the function that the cause's caller edge does not account for. */
function CauseRest({ cause }: { cause: Cause | null }) {
  if (!cause) return null
  const rest = cause.totalCalls - cause.edgeCalls
  if (rest <= 0 || cause.others.length === 0) return null
  return (
    <p className="cause-rest">
          The {formatCount(cause.totalCalls)} total also counts{' '}
          {cause.others.map((o, i) => (
            <span key={o.caller ?? 'root'}>
              {i > 0 && (i === cause.others.length - 1 ? ' and ' : ', ')}
              {plural(o.calls, 'call')} from{' '}
              {o.caller ? <code title={o.caller}>{shortName(o.caller)}</code> : 'the program entry'}
            </span>
          ))}
      .
    </p>
  )
}

function LeadEvidence({ finding }: { finding: Finding }) {
  const ev = finding.evidence
  const num = (k: string) => (typeof ev[k] === 'number' ? (ev[k] as number) : null)
  const b = num('baseline_calls')
  const m = num('modified_calls')
  if (finding.kind.startsWith('call_count') && b !== null && m !== null) {
    const ratio = num('ratio')
    return (
      <p className="big-evidence">
        <span className="num big">{formatCount(b)}</span> <span className="arrow" aria-hidden="true">→</span>
        <span className="sr-only">to</span> <span className="num big">{formatCount(m)}</span> calls
        <span className="evidence-sub">
          {m - b >= 0 ? '+' : ''}
          {formatCount(m - b)}
          {ratio !== null && ` · ${formatRatio(ratio)}`} · calls of this function only
        </span>
      </p>
    )
  }
  if (finding.kind.startsWith('exception') && typeof ev.exception_type === 'string') {
    return (
      <p className="big-evidence">
        <code className="big">{ev.exception_type}</code> escaped{' '}
        <span className="num big">{String(ev.baseline_count)}</span> <span className="arrow" aria-hidden="true">→</span>
        <span className="sr-only">to</span> <span className="num big">{String(ev.modified_count)}</span> times
        <span className="evidence-sub">An exception leaving this function; not necessarily an uncaught failure.</span>
      </p>
    )
  }
  if (finding.kind === 'outcome_changed') {
    const bo = ev.baseline as Record<string, unknown> | undefined
    const mo = ev.modified as Record<string, unknown> | undefined
    return (
      <p className="big-evidence">
        {String(bo?.outcome)} <span className="arrow">→</span> {String(mo?.outcome)}
        <span className="evidence-sub">
          exit code {String(bo?.exit_code)} → {String(mo?.exit_code)}
          {mo?.exception_type ? ` (${String(mo.exception_type)})` : ''}
        </span>
      </p>
    )
  }
  if (finding.kind.startsWith('inclusive_time')) {
    const runs = num('runs')
    return (
      <p className="big-evidence">
        {formatNs(num('baseline_inclusive_ns') ?? 0)} <span className="arrow">→</span>{' '}
        {formatNs(num('modified_inclusive_ns') ?? 0)}
        <span className="evidence-sub">
          {finding.confidence === 'repeated' && runs
            ? `Median of ${runs} paired runs per side, same direction in every pair. Instrumented, so at most low severity.`
            : 'Single instrumented run per side: unconfirmed, at most low severity.'}
        </span>
      </p>
    )
  }
  if (finding.kind === 'excessive_new_function_calls' && m !== null) {
    return (
      <p className="big-evidence">
        <span className="num big">0</span> <span className="arrow" aria-hidden="true">→</span>
        <span className="sr-only">to</span> <span className="num big">{formatCount(m)}</span> calls
        <span className="evidence-sub">
          New function · {evidenceValue('share_of_modified_calls', ev.share_of_modified_calls)} of all calls ·
          called from {evidenceValue('callers', ev.callers)}. An extracted helper looks the same: advisory, never gates.
        </span>
      </p>
    )
  }
  if (finding.kind === 'total_calls_increased' && b !== null && m !== null) {
    return (
      <p className="big-evidence">
        <span className="num big">{formatCount(b)}</span> <span className="arrow" aria-hidden="true">→</span>
        <span className="sr-only">to</span> <span className="num big">{formatCount(m)}</span> calls in total
        <span className="evidence-sub">
          {evidenceValue('relative_change_text', ev.relative_change_text)} · top contributors:{' '}
          {evidenceValue('top_contributors', ev.top_contributors)}. Advisory, never gates.
        </span>
      </p>
    )
  }
  return (
    <dl className="kv">
      {Object.entries(ev)
        .filter(([k]) => k !== 'relative_change')
        .map(([k, v]) => (
          <div key={k} className="kv-row">
            <dt>{k.replace(/_/g, ' ')}</dt>
            <dd>{evidenceValue(k, v)}</dd>
          </div>
        ))}
    </dl>
  )
}

function NoComparison({ session, onQuickstart }: { session: Session; onQuickstart: () => void }) {
  const traces = [session.baseline, session.modified].filter(Boolean)
  return (
    <div className="overview overview-plain">
      <section className="hero">
        <h2 className="hero-title">
          {session.kind === 'single' ? 'One recording' : 'Two recordings side by side'}
        </h2>
        <p>
          {session.kind === 'single'
            ? 'This trace can be replayed and inspected on its own. Load a second recording, or a comparison, to see differences.'
            : 'No comparison file is loaded, so there are no findings. Severities and findings come only from the DeltaFrame CLI, which uses one set of rules.'}
        </p>
        {session.kind === 'pair' && (
          <>
            <p>Run this where the files are, then import the comparison together with both traces:</p>
            <pre className="command">{compareCommand(session.files)}</pre>
          </>
        )}
        <button type="button" onClick={onQuickstart}>
          How to record your own code
        </button>
      </section>
      <aside className="facts">
        {traces.map((t, i) => (
          <div className="fact" key={i}>
            <h3>
              <SideTag side={i === 0 ? 'baseline' : 'modified'}>{t!.meta.label ?? (i === 0 ? 'First' : 'Second')}</SideTag>
            </h3>
            <dl className="kv">
              <dt>Script</dt>
              <dd>{t!.meta.script}</dd>
              <dt>Outcome</dt>
              <dd>{t!.meta.outcome}</dd>
              <dt>Calls</dt>
              <dd className="num">{formatCount(t!.meta.totals.calls)}</dd>
              <dt>Segments</dt>
              <dd className="num">{plural(t!.n, 'recorded segment')}</dd>
            </dl>
          </div>
        ))}
      </aside>
      {session.notices.map((n) => (
        <Notice key={n}>{n}</Notice>
      ))}
    </div>
  )
}

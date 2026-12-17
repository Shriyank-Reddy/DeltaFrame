import type { ReactNode } from 'react'
import type { Finding, Severity } from '../model/comparison'
import { ADVISORY_HELP, confidenceHelp, splitId } from '../model/format'
import { SIDE_GLYPH, type Side } from './selection'

const SEV_SHAPE: Record<Severity, string> = { critical: '◆', high: '▲', medium: '■', low: '●', info: '○' }

export function SeverityBadge({ severity, muted }: { severity: Severity; muted?: boolean }) {
  return (
    <span className={`sev sev-${severity}${muted ? ' sev-muted' : ''}`}>
      <span aria-hidden="true">{SEV_SHAPE[severity]}</span> {severity}
    </span>
  )
}

/** Advisory, confidence and inconclusive qualifiers of a finding, each with an explanation. */
export function FindingTags({ f, short }: { f: Finding; short?: boolean }) {
  return (
    <>
      {f.advisory && (
        <span className="tag tag-advisory" title={ADVISORY_HELP}>
          advisory{short ? '' : ' · never gates'}
        </span>
      )}
      {f.confidence !== 'deterministic' && (
        <span className="tag" title={confidenceHelp(f.confidence)}>
          {f.confidence}
        </span>
      )}
      {f.inconclusive && (
        <span className="tag tag-warn" title={`Inconclusive: ${f.inconclusive_reasons.join(', ')}. Never used for --fail-on.`}>
          inconclusive{short ? '' : `: ${f.inconclusive_reasons.join(', ')}`}
        </span>
      )}
    </>
  )
}

export function SideTag({ side, children }: { side: Side; children?: ReactNode }) {
  return (
    <span className={`side side-${side}`}>
      <span aria-hidden="true">{SIDE_GLYPH[side]}</span> {children ?? (side === 'baseline' ? 'Baseline' : 'Modified')}
    </span>
  )
}

/** A function id with the file de-emphasized; wraps instead of overflowing. */
export function FnName({ id, strong }: { id: string; strong?: boolean }) {
  const { path, name } = splitId(id)
  return (
    <span className={`fn${strong ? ' fn-strong' : ''}`} title={id}>
      {path && <span className="fn-path">{path}:</span>}
      <span className="fn-name">{name}</span>
    </span>
  )
}

export function Delta({ from, to }: { from: number; to: number }) {
  const d = to - from
  return (
    <span className="num">
      {from.toLocaleString('en-US')} <span aria-hidden="true">→</span>
      <span className="sr-only"> to </span> {to.toLocaleString('en-US')}
      {d !== 0 && <span className={d > 0 ? 'delta-up' : 'delta-down'}> ({d > 0 ? '+' : ''}{d.toLocaleString('en-US')})</span>}
    </span>
  )
}

export function Notice({ tone = 'info', children }: { tone?: 'info' | 'warn' | 'error'; children: ReactNode }) {
  return (
    <div className={`notice notice-${tone}`} role={tone === 'error' ? 'alert' : 'status'}>
      {children}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children}
    </div>
  )
}

// Display helpers. Untrusted strings are rendered by React as text, never as HTML.

export function formatNs(ns: number): string {
  const abs = Math.abs(ns)
  if (abs >= 1e9) return `${(ns / 1e9).toFixed(2)} s`
  if (abs >= 1e6) return `${(ns / 1e6).toFixed(abs >= 1e8 ? 0 : 2)} ms`
  if (abs >= 1e3) return `${(ns / 1e3).toFixed(1)} µs`
  return `${Math.round(ns)} ns`
}

export function formatCount(n: number): string {
  return n.toLocaleString('en-US')
}

export function formatRatio(r: number): string {
  return `${Number(r.toPrecision(4))}×`
}

/** Short revision text for a run: commit plus state, or the absence of git data. */
export function revisionText(git: { commit: string; dirty: boolean | null; untracked_files?: boolean | null } | null): string {
  if (!git) return 'no git revision recorded'
  const parts = [git.commit.slice(0, 10)]
  if (git.dirty) parts.push('tracked changes')
  else if (git.dirty === null) parts.push('state unknown')
  if (git.untracked_files) parts.push('untracked files')
  return parts.join(' · ')
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${formatCount(n)} ${n === 1 ? one : many}`
}

const KIND_LABEL: Record<string, string> = {
  call_count_increased: 'More calls',
  call_count_decreased: 'Fewer calls',
  exception_introduced: 'New escaping exception',
  exception_count_increased: 'More escaping exceptions',
  exception_resolved: 'Exception no longer escapes',
  exception_count_decreased: 'Fewer escaping exceptions',
  max_depth_increased: 'Deeper calls',
  function_added: 'Function added',
  function_removed: 'Function removed',
  possible_rename: 'Possible rename',
  edge_added: 'New call path',
  edge_removed: 'Call path gone',
  inclusive_time_increased: 'Slower',
  inclusive_time_decreased: 'Faster',
  outcome_changed: 'Outcome changed',
  excessive_new_function_calls: 'Many calls to a new function',
  total_calls_increased: 'More calls overall',
}

export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind.replace(/_/g, ' ')
}

/** What a finding's confidence means, for a tooltip. */
export function confidenceHelp(confidence: string): string {
  switch (confidence) {
    case 'unconfirmed':
      return 'One instrumented run per side: timing can be noise or recorder overhead. Capped at low severity.'
    case 'repeated':
      return 'Median of paired, alternating runs; every pair moved the same way. Still instrumented, so capped at low.'
    case 'heuristic':
      return 'A rule of thumb, not a measured fact: check it before acting on it.'
    default:
      return 'Derived directly from recorded counts.'
  }
}

export const ADVISORY_HELP =
  'Advisory: a call-volume heuristic. Shown, but never part of the verdict or --fail-on, because added work and an extracted helper look the same in call counts.'

const share = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : 'n/a')

/** Display text for one evidence value, shared by the dashboard and the Markdown export. */
export function evidenceValue(key: string, value: unknown): string {
  if (key.endsWith('_ns') && typeof value === 'number') return formatNs(value)
  if (key === 'ratio' && typeof value === 'number') return `${Number(value.toPrecision(4))}x`
  if (key.startsWith('share_of_')) return share(value)
  if (Array.isArray(value)) {
    if (!value.length) return 'none'
    return value
      .map((it) => {
        if (it === null || typeof it !== 'object') return String(it)
        const o = it as Record<string, unknown>
        if (key === 'callers') {
          const rate = typeof o.calls_per_caller_call === 'number' ? ` (${o.calls_per_caller_call} per call)` : ''
          return `${String(o.caller ?? '<root>')} ${String(o.calls)} calls${rate}`
        }
        if (key === 'top_contributors') {
          return `${String(o.function)} +${String(o.additional_calls)} (${String(o.status)}, ${share(o.share_of_call_growth)} of growth)`
        }
        if ('function' in o) return `${String(o.function)} ${String(o.baseline_calls ?? '')} calls`.trim()
        return JSON.stringify(o)
      })
      .join(', ')
  }
  if (value !== null && typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** Split "path/to/file.py:Qual.name" into its file and qualified name for display. */
export function splitId(id: string): { path: string; name: string } {
  const i = id.lastIndexOf(':')
  return i < 0 ? { path: '', name: id } : { path: id.slice(0, i), name: id.slice(i + 1) }
}

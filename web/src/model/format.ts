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
  inclusive_time_increased: 'Slower (unconfirmed)',
  inclusive_time_decreased: 'Faster (unconfirmed)',
  outcome_changed: 'Outcome changed',
}

export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind.replace(/_/g, ' ')
}

/** Split "path/to/file.py:Qual.name" into its file and qualified name for display. */
export function splitId(id: string): { path: string; name: string } {
  const i = id.lastIndexOf(':')
  return i < 0 ? { path: '', name: id } : { path: id.slice(0, i), name: id.slice(i + 1) }
}

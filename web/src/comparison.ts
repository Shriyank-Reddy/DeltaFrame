// Types and pure logic for DeltaFrame comparison documents (format "deltaframe.comparison" v1).
// Everything displayed by the viewer comes from a comparison file produced by
// `deltaframe compare`; nothing here invents values.

export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'info'
export type Direction = 'regression' | 'improvement' | 'neutral'

export interface Aggregate {
  calls: number
  resumes: number
  inclusive_ns: number
  self_ns: number
  max_depth: number
  exceptions: Record<string, number>
}

export interface FunctionRow {
  function: string
  status: 'added' | 'removed' | 'common'
  baseline: Aggregate | null
  modified: Aggregate | null
  location: { path: string; line: number; qualname: string } | null
}

export interface EdgeRow {
  caller: string | null
  callee: string
  baseline_calls: number
  modified_calls: number
  status: 'added' | 'removed' | 'common'
}

export interface Finding {
  id: string
  kind: string
  severity: Severity
  direction: Direction
  confidence: 'deterministic' | 'unconfirmed' | 'heuristic'
  title: string
  function: string | null
  location: { path: string; line: number; qualname: string } | null
  evidence: Record<string, unknown>
  rule: string
}

export interface RunSummary {
  script: string
  label: string | null
  python: string
  outcome: string
  exit_code: number | null
  exception_type: string | null
  wall_duration_ns: number
  complete: boolean
  truncated: boolean
  totals: { calls: number; functions: number; edges: number; max_depth: number; exceptions: number }
}

export interface Comparison {
  format: 'deltaframe.comparison'
  schema_version: 1
  baseline: RunSummary
  modified: RunSummary
  summary: {
    identical_structure: boolean
    worst_regression_severity: Severity | null
    findings_by_severity: Record<Severity, number>
    regressions: number
    improvements: number
    functions_added: number
    functions_removed: number
    functions_with_changed_calls: number
    edges_added: number
    edges_removed: number
    total_calls: { baseline: number; modified: number }
    max_depth: { baseline: number; modified: number }
  }
  caveats: string[]
  findings: Finding[]
  functions: FunctionRow[]
  edges: EdgeRow[]
}

export const MAX_FILE_BYTES = 50 * 1024 * 1024
const SEVERITIES: Severity[] = ['critical', 'high', 'medium', 'low', 'info']

export class ComparisonError extends Error {}

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

/** Parse and structurally validate an untrusted comparison document. */
export function parseComparison(text: string): Comparison {
  let data: unknown
  try {
    data = JSON.parse(text)
  } catch (e) {
    throw new ComparisonError(`Not valid JSON: ${(e as Error).message}`)
  }
  if (!isObj(data)) throw new ComparisonError('Top-level value must be a JSON object.')
  if (data.format === 'deltaframe.trace') {
    throw new ComparisonError(
      'This is a single trace. Run `deltaframe compare baseline.json modified.json --out comparison.json` and load the comparison file.',
    )
  }
  if (data.format !== 'deltaframe.comparison') {
    throw new ComparisonError('Not a DeltaFrame comparison file (format field missing or wrong).')
  }
  if (data.schema_version !== 1) {
    throw new ComparisonError(`Unsupported comparison schema_version ${String(data.schema_version)}; this viewer supports 1.`)
  }
  for (const key of ['baseline', 'modified', 'summary']) {
    if (!isObj(data[key])) throw new ComparisonError(`Missing or invalid "${key}" section.`)
  }
  for (const key of ['findings', 'functions', 'edges', 'caveats']) {
    if (!Array.isArray(data[key])) throw new ComparisonError(`Missing or invalid "${key}" list.`)
  }
  const functions = data.functions as unknown[]
  const ids = new Set<string>()
  for (const [i, f] of functions.entries()) {
    if (!isObj(f) || typeof f.function !== 'string') {
      throw new ComparisonError(`functions[${i}] is malformed.`)
    }
    ids.add(f.function)
  }
  for (const [i, e] of (data.edges as unknown[]).entries()) {
    if (!isObj(e) || typeof e.callee !== 'string' || !ids.has(e.callee)) {
      throw new ComparisonError(`edges[${i}] references an unknown function.`)
    }
    if (e.caller !== null && (typeof e.caller !== 'string' || !ids.has(e.caller))) {
      throw new ComparisonError(`edges[${i}] references an unknown caller.`)
    }
  }
  for (const [i, f] of (data.findings as unknown[]).entries()) {
    if (!isObj(f) || !SEVERITIES.includes(f.severity as Severity) || typeof f.title !== 'string') {
      throw new ComparisonError(`findings[${i}] is malformed.`)
    }
  }
  return data as unknown as Comparison
}

export type View = 'baseline' | 'modified' | 'comparison'

export type NodeTone = 'regression' | 'improvement' | 'added' | 'removed' | 'unchanged'

export interface GraphNode {
  id: string
  depth: number
  row: number
  tone: NodeTone
  row_data: FunctionRow
  worst: Severity | null
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  baseline: number
  modified: number
  status: EdgeRow['status'] | 'changed'
}

const SEV_RANK: Record<Severity, number> = { critical: 0, high: 1, medium: 2, low: 3, info: 4 }

/** Worst regression/improvement per function, from the findings list. */
export function findingIndex(cmp: Comparison): Map<string, Finding[]> {
  const out = new Map<string, Finding[]>()
  for (const f of cmp.findings) {
    if (!f.function) continue
    const list = out.get(f.function) ?? []
    list.push(f)
    out.set(f.function, list)
  }
  return out
}

/**
 * Lay the call graph out in columns by shortest call distance from the program entry.
 * Deterministic: rows within a column are sorted by function id.
 */
export function buildGraph(cmp: Comparison, view: View): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const visibleFn = (r: FunctionRow) =>
    view === 'comparison' ? true : view === 'baseline' ? r.baseline !== null : r.modified !== null
  const rows = cmp.functions.filter(visibleFn)
  const visible = new Set(rows.map((r) => r.function))
  const edges = cmp.edges.filter((e) => {
    if (!visible.has(e.callee) || (e.caller !== null && !visible.has(e.caller))) return false
    if (view === 'baseline') return e.baseline_calls > 0
    if (view === 'modified') return e.modified_calls > 0
    return true
  })

  const children = new Map<string, string[]>()
  const roots: string[] = []
  for (const e of edges) {
    if (e.caller === null) roots.push(e.callee)
    else children.set(e.caller, [...(children.get(e.caller) ?? []), e.callee])
  }
  const depth = new Map<string, number>()
  const queue = [...new Set(roots)].sort()
  for (const r of queue) depth.set(r, 0)
  while (queue.length) {
    const cur = queue.shift()!
    for (const next of (children.get(cur) ?? []).slice().sort()) {
      if (!depth.has(next)) {
        depth.set(next, depth.get(cur)! + 1)
        queue.push(next)
      }
    }
  }
  const byFinding = findingIndex(cmp)
  const columns = new Map<number, string[]>()
  for (const r of rows) {
    const d = depth.get(r.function) ?? 0
    columns.set(d, [...(columns.get(d) ?? []), r.function])
  }
  const rowOf = new Map<string, number>()
  for (const ids of columns.values()) ids.sort().forEach((id, i) => rowOf.set(id, i))

  const nodes: GraphNode[] = rows.map((r) => {
    const fs = byFinding.get(r.function) ?? []
    const regressions = fs.filter((f) => f.direction === 'regression')
    const improvements = fs.filter((f) => f.direction === 'improvement')
    let tone: NodeTone = 'unchanged'
    if (view === 'comparison') {
      if (regressions.length) tone = 'regression'
      else if (r.status === 'added') tone = 'added'
      else if (r.status === 'removed') tone = 'removed'
      else if (improvements.length) tone = 'improvement'
    }
    const worst = regressions.length
      ? regressions.map((f) => f.severity).sort((a, b) => SEV_RANK[a] - SEV_RANK[b])[0]
      : null
    return {
      id: r.function,
      depth: depth.get(r.function) ?? 0,
      row: rowOf.get(r.function) ?? 0,
      tone,
      row_data: r,
      worst,
    }
  })
  const graphEdges: GraphEdge[] = edges
    .filter((e) => e.caller !== null)
    .map((e) => ({
      id: `${e.caller}->${e.callee}`,
      source: e.caller as string,
      target: e.callee,
      baseline: e.baseline_calls,
      modified: e.modified_calls,
      status:
        e.status === 'common' && e.baseline_calls !== e.modified_calls ? 'changed' : e.status,
    }))
  return { nodes, edges: graphEdges }
}

export function formatMs(ns: number): string {
  return `${(ns / 1e6).toFixed(2)} ms`
}

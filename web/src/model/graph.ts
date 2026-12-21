// Call graph for the React Flow view: columns by shortest call distance from the program
// entry, deterministic rows, and a bounded neighborhood around a selected function so large
// graphs stay readable. Hidden nodes and edges are always counted, never silently dropped.
import { SEV_RANK, findingIndex, type Comparison, type FunctionRow, type Severity } from './comparison'

export type View = 'comparison' | 'baseline' | 'modified'
export type NodeTone = 'regression' | 'improvement' | 'added' | 'removed' | 'unchanged'

export interface GraphNode {
  id: string
  column: number
  row: number
  tone: NodeTone
  data: FunctionRow
  worst: Severity | null
  inconclusive: boolean
  recursive: boolean
  focus: boolean
  unreachable: boolean
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  baseline: number
  modified: number
  status: 'added' | 'removed' | 'common' | 'changed'
}

export interface GraphResult {
  nodes: GraphNode[]
  edges: GraphEdge[]
  total: { nodes: number; edges: number }
  hidden: { nodes: number; edges: number }
  mode: 'full' | 'neighborhood'
}

export interface GraphOptions {
  view: View
  focus: string | null
  hops: number
  maxNodes: number
  /** Show the whole graph when it has at most this many nodes. */
  fullUpTo: number
}

export const DEFAULT_GRAPH_OPTIONS: GraphOptions = { view: 'comparison', focus: null, hops: 2, maxNodes: 40, fullUpTo: 40 }

export function buildGraph(cmp: Comparison, opts: GraphOptions): GraphResult {
  const { view } = opts
  const rows = cmp.functions.filter((r) =>
    view === 'comparison' ? true : view === 'baseline' ? r.baseline !== null : r.modified !== null,
  )
  const rowById = new Map(rows.map((r) => [r.function, r]))
  const edges = cmp.edges.filter((e) => {
    if (!rowById.has(e.callee) || (e.caller !== null && !rowById.has(e.caller))) return false
    if (view === 'baseline') return e.baseline_calls > 0
    if (view === 'modified') return e.modified_calls > 0
    return true
  })

  const out = new Map<string, string[]>()
  const inc = new Map<string, string[]>()
  const roots: string[] = []
  const recursive = new Set<string>()
  for (const e of edges) {
    if (e.caller === null) {
      roots.push(e.callee)
      continue
    }
    if (e.caller === e.callee) recursive.add(e.callee)
    let list = out.get(e.caller)
    if (!list) out.set(e.caller, (list = []))
    list.push(e.callee)
    let back = inc.get(e.callee)
    if (!back) inc.set(e.callee, (back = []))
    back.push(e.caller)
  }

  // Column = shortest call distance from a top-level function (index-pointer BFS).
  const column = new Map<string, number>()
  const queue = [...new Set(roots)].sort()
  for (const r of queue) column.set(r, 0)
  for (let head = 0; head < queue.length; head++) {
    const cur = queue[head]
    const next = (out.get(cur) ?? []).slice().sort()
    for (const n of next) {
      if (!column.has(n)) {
        column.set(n, column.get(cur)! + 1)
        queue.push(n)
      }
    }
  }
  const maxColumn = Math.max(0, ...column.values())

  // Which nodes to show.
  let shown: Set<string>
  let mode: GraphResult['mode'] = 'full'
  const focus = opts.focus && rowById.has(opts.focus) ? opts.focus : null
  if (rows.length <= opts.fullUpTo && !(focus && rows.length > opts.maxNodes)) {
    shown = new Set(rowById.keys())
  } else {
    mode = 'neighborhood'
    const start = focus ?? queue[0] ?? rows[0]?.function
    shown = new Set()
    if (start) {
      const dist = new Map([[start, 0]])
      const q = [start]
      for (let head = 0; head < q.length && shown.size < opts.maxNodes; head++) {
        const cur = q[head]
        shown.add(cur)
        const d = dist.get(cur)!
        if (d >= opts.hops) continue
        const neighbors = [...(inc.get(cur) ?? []), ...(out.get(cur) ?? [])].sort()
        for (const n of neighbors) {
          if (!dist.has(n)) {
            dist.set(n, d + 1)
            q.push(n)
          }
        }
      }
    }
  }

  const byFinding = findingIndex(cmp)
  const columns = new Map<number, string[]>()
  for (const id of shown) {
    const c = column.get(id) ?? maxColumn + 1
    let list = columns.get(c)
    if (!list) columns.set(c, (list = []))
    list.push(id)
  }
  const rowOf = new Map<string, number>()
  for (const ids of columns.values()) ids.sort().forEach((id, i) => rowOf.set(id, i))

  const nodes: GraphNode[] = [...shown].sort().map((id) => {
    const r = rowById.get(id)!
    const fs = byFinding.get(id) ?? []
    const regressions = fs.filter((f) => f.direction === 'regression')
    const conclusive = regressions.filter((f) => !f.inconclusive)
    const improvements = fs.filter((f) => f.direction === 'improvement')
    let tone: NodeTone = 'unchanged'
    if (view === 'comparison') {
      if (regressions.length) tone = 'regression'
      else if (r.status === 'added') tone = 'added'
      else if (r.status === 'removed') tone = 'removed'
      else if (improvements.length) tone = 'improvement'
    }
    const pool = conclusive.length ? conclusive : regressions
    const worst = pool.length ? pool.map((f) => f.severity).sort((a, b) => SEV_RANK[a] - SEV_RANK[b])[0] : null
    return {
      id,
      column: column.get(id) ?? maxColumn + 1,
      row: rowOf.get(id) ?? 0,
      tone,
      data: r,
      worst,
      inconclusive: regressions.length > 0 && conclusive.length === 0,
      recursive: recursive.has(id),
      focus: id === focus,
      unreachable: !column.has(id),
    }
  })
  const graphEdges: GraphEdge[] = []
  let totalEdges = 0 // caller->callee edges, excluding top-level calls and recursion badges
  for (const e of edges) {
    if (e.caller === null || e.caller === e.callee) continue
    totalEdges++
    if (!shown.has(e.caller) || !shown.has(e.callee)) continue
    graphEdges.push({
      id: `${e.caller}\u2192${e.callee}`,
      source: e.caller,
      target: e.callee,
      baseline: e.baseline_calls,
      modified: e.modified_calls,
      status: e.status === 'common' && e.baseline_calls !== e.modified_calls ? 'changed' : e.status,
    })
  }
  return {
    nodes,
    edges: graphEdges,
    total: { nodes: rows.length, edges: totalEdges },
    hidden: { nodes: rows.length - nodes.length, edges: totalEdges - graphEdges.length },
    mode,
  }
}

/** Callers of a function on each side, from the comparison's edge rows. */
export function callersOf(cmp: Comparison, fn: string) {
  return cmp.edges
    .filter((e) => e.callee === fn)
    .map((e) => ({ caller: e.caller, baseline: e.baseline_calls, modified: e.modified_calls, status: e.status }))
    .sort((a, b) => b.modified + b.baseline - (a.modified + a.baseline) || String(a.caller).localeCompare(String(b.caller)))
}

export interface Cause {
  /** The caller whose edge to the function grew the most. */
  caller: string
  callee: string
  /** Calls of `callee` from `caller` in the modified run (the caller edge). */
  edgeCalls: number
  /** The caller's own calls in the modified run, when recorded. */
  callerCalls: number | null
  /** Calls of `callee` per call of `caller`, when both are known. */
  perCallerCall: number | null
  /** All calls of `callee` in the modified run, from every caller. */
  totalCalls: number
  /** The other callers in the modified run and their calls, largest first. */
  others: { caller: string | null; calls: number }[]
}

/**
 * The caller edge that explains most of a call-count increase, from the comparison's own
 * edge and function counts. Null when no single caller edge grew.
 */
export function causeOf(cmp: Comparison, fn: string): Cause | null {
  const rows = callersOf(cmp, fn)
  const grown = rows
    .filter((r) => r.caller !== null && r.modified > r.baseline)
    .sort((a, b) => b.modified - b.baseline - (a.modified - a.baseline))
  const top = grown[0]
  if (!top || top.caller === null) return null
  const callerRow = cmp.functions.find((f) => f.function === top.caller)
  const callerCalls = callerRow?.modified?.calls ?? null
  const totalCalls = cmp.functions.find((f) => f.function === fn)?.modified?.calls ?? 0
  return {
    caller: top.caller,
    callee: fn,
    edgeCalls: top.modified,
    callerCalls,
    perCallerCall: callerCalls ? top.modified / callerCalls : null,
    totalCalls,
    others: rows
      .filter((r) => r !== top && r.modified > 0)
      .map((r) => ({ caller: r.caller, calls: r.modified })),
  }
}

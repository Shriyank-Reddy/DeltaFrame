// Raw traces ("deltaframe.trace" v1), parsed once into a compact columnar index.
// Validation mirrors the structural rules of the Python loader (docs/trace-format.md) for
// everything the viewer reads; the Python loader remains the authority for full checks.
import {
  ParseError,
  Problems,
  isCount,
  isInt,
  isObj,
  isOptText,
  isText,
  oneOf,
  parseJsonText,
  type Obj,
} from './validate'

export const STATUSES = ['return', 'exception', 'yield', 'closed', 'unclosed'] as const
export const ENTRIES = ['call', 'resume', 'throw'] as const
export type InvocationStatus = (typeof STATUSES)[number]
export type InvocationEntry = (typeof ENTRIES)[number]
const OUTCOMES = ['completed', 'exit', 'exception', 'interrupted'] as const
const LIMITS = { functions: 200_000, invocations: 5_000_000, edges: 1_000_000 }

export interface TraceFunction {
  id: string
  path: string
  qualname: string
  first_line: number
  ambiguous: boolean
}

export interface TraceAggregate {
  calls: number
  resumes: number
  inclusive_ns: number
  self_ns: number
  max_depth: number
  exceptions: Record<string, number>
}

export interface TraceMeta {
  runId: string | null
  label: string | null
  script: string
  python: string
  startedAt: string | null
  git: { commit: string; dirty: boolean | null; untracked_files: boolean | null } | null
  outcome: string
  exitCode: number | null
  exceptionType: string | null
  wallNs: number
  complete: boolean
  truncated: boolean
  maxInvocations: number
  recordedInvocations: number
  droppedInvocations: number
  notes: string[]
  issues: string[] // completeness counters that make the trace unreliable
  totals: { calls: number; functions: number; edges: number; max_depth: number; exceptions: number }
}

export interface TraceIndex {
  meta: TraceMeta
  functions: TraceFunction[]
  fnById: Map<string, number>
  aggregates: TraceAggregate[] // by function index
  edges: { caller: string | null; callee: string; calls: number }[]
  /** Number of recorded invocations (segments). */
  n: number
  fn: Int32Array
  parent: Int32Array // -1 for top level
  depth: Int32Array
  start: Float64Array // ns, relative to the trace's own zero
  dur: Float64Array
  status: Uint8Array // index into STATUSES
  entry: Uint8Array // index into ENTRIES
  /** Invocation indices per function, in start order. */
  byFn: Int32Array[]
  /** Invocation indices per depth row, in start order (rows never overlap in time). */
  byDepth: Int32Array[]
  maxDepth: number
  /** End of the last recorded segment (ns). */
  endNs: number
}

const UNRELIABLE = [
  'stack_mismatches',
  'unclosed_invocations',
  'foreign_thread_events',
  'untracked_functions',
  'dropped_edge_calls',
] as const

export function parseTrace(text: string): TraceIndex {
  return indexTrace(parseJsonText(text, 'trace file'))
}

export function indexTrace(data: unknown): TraceIndex {
  if (!isObj(data)) throw new ParseError('The trace file must contain a JSON object.')
  if (data.format === 'deltaframe.comparison') throw new ParseError('This is a comparison, not a trace.')
  if (data.format !== 'deltaframe.trace') {
    throw new ParseError('Not a DeltaFrame trace (the "format" field is missing or different).')
  }
  if (data.schema_version !== 1) {
    throw new ParseError(
      `Unsupported trace schema_version ${String(data.schema_version).slice(0, 20)}; this viewer supports 1.`,
    )
  }
  const p = new Problems('trace')
  for (const [k, kind] of [
    ['run', 'object'],
    ['status', 'object'],
    ['completeness', 'object'],
    ['functions', 'array'],
    ['invocations', 'array'],
    ['aggregates', 'object'],
  ] as const) {
    const ok = kind === 'array' ? Array.isArray(data[k]) : isObj(data[k])
    if (!ok) p.add(`"${k}" is missing or not an ${kind}`)
  }
  p.check()
  const run = data.run as Obj
  const status = data.status as Obj
  const comp = data.completeness as Obj
  const rawFns = data.functions as unknown[]
  const rawInv = data.invocations as unknown[]
  const aggs = data.aggregates as Obj
  if (rawFns.length > LIMITS.functions) p.add(`too many functions (${rawFns.length})`)
  if (rawInv.length > LIMITS.invocations) p.add(`too many invocations (${rawInv.length})`)
  if (!isObj(aggs.functions)) p.add('aggregates.functions must be an object')
  if (!Array.isArray(aggs.edges)) p.add('aggregates.edges must be a list')
  else if (aggs.edges.length > LIMITS.edges) p.add('too many edges')
  if (!isObj(aggs.totals)) p.add('aggregates.totals must be an object')
  p.check()

  // run / status / completeness
  if (!isSafePath(run.script)) p.add('run.script must be a relative path')
  const py = run.python
  if (!isObj(py) || !isText(py.version)) p.add('run.python.version must be a string')
  for (const k of ['id', 'label', 'started_at']) if (!isOptText(run[k])) p.add(`run.${k} must be a string or null`)
  if (!oneOf(status.outcome, OUTCOMES)) p.add(`status.outcome must be one of ${OUTCOMES.join(', ')}`)
  if (!(status.exit_code == null || isInt(status.exit_code))) p.add('status.exit_code must be an integer or null')
  if (!isOptText(status.exception_type)) p.add('status.exception_type must be a string or null')
  if (!isCount(status.wall_duration_ns)) p.add('status.wall_duration_ns must be a non-negative integer')
  for (const k of ['complete', 'truncated']) if (typeof comp[k] !== 'boolean') p.add(`completeness.${k} must be a boolean`)
  for (const k of ['max_invocations', 'recorded_invocations', 'dropped_invocations', 'stack_mismatches', 'unclosed_invocations']) {
    if (!isCount(comp[k])) p.add(`completeness.${k} must be a non-negative integer`)
  }
  for (const k of ['foreign_thread_events', 'untracked_functions', 'dropped_edge_calls']) {
    if (comp[k] != null && !isCount(comp[k])) p.add(`completeness.${k} must be a non-negative integer`)
  }
  p.check()
  if (comp.recorded_invocations !== rawInv.length) {
    p.add(`completeness.recorded_invocations=${String(comp.recorded_invocations)} but ${rawInv.length} invocations are present`)
  }
  if (comp.truncated !== (comp.dropped_invocations as number) > 0) {
    p.add('completeness.truncated must be true exactly when dropped_invocations > 0')
  }
  if (comp.complete === true && (comp.truncated === true || UNRELIABLE.some((k) => ((comp[k] as number) ?? 0) > 0))) {
    p.add('a trace with dropped or unpaired data cannot be marked complete')
  }

  // functions
  const functions: TraceFunction[] = []
  const fnById = new Map<string, number>()
  for (const [i, f] of rawFns.entries()) {
    if (!isObj(f) || !isText(f.id)) {
      p.add(`functions[${i}].id must be a non-empty string`)
      continue
    }
    if (fnById.has(f.id)) p.add(`functions[${i}].id is duplicated`)
    if (!isSafePath(f.path)) p.add(`functions[${i}].path must be a normalized project-relative path`)
    if (!isText(f.qualname)) p.add(`functions[${i}].qualname must be a string`)
    if (!isCount(f.first_line)) p.add(`functions[${i}].first_line must be a non-negative integer`)
    if (isText(f.path) && isText(f.qualname) && !f.id.startsWith(`${f.path}:${f.qualname}`)) {
      p.add(`functions[${i}].id must start with path:qualname`)
    }
    fnById.set(f.id, i)
    functions.push({
      id: f.id,
      path: f.path as string,
      qualname: f.qualname as string,
      first_line: f.first_line as number,
      ambiguous: f.ambiguous === true,
    })
  }
  p.check()

  // invocations -> columns
  const n = rawInv.length
  const nFn = functions.length
  const fn = new Int32Array(n)
  const parent = new Int32Array(n)
  const depth = new Int32Array(n)
  const start = new Float64Array(n)
  const dur = new Float64Array(n)
  const st = new Uint8Array(n)
  const en = new Uint8Array(n)
  let maxDepth = 0
  let endNs = 0
  for (let i = 0; i < n; i++) {
    const inv = rawInv[i]
    if (!isObj(inv)) {
      p.add(`invocations[${i}] must be an object`)
      continue
    }
    if (inv.id !== i) p.add(`invocations[${i}].id must equal its index`)
    const f = inv.fn
    if (!isInt(f) || f < 0 || f >= nFn) p.add(`invocations[${i}].fn must reference a function index`)
    const s = inv.start_ns
    const d = inv.duration_ns
    if (!isCount(s)) p.add(`invocations[${i}].start_ns must be a non-negative integer`)
    if (!isInt(d)) p.add(`invocations[${i}].duration_ns must be an integer`)
    else if (d < 0) p.add(`invocations[${i}].duration_ns is negative`)
    const si = STATUSES.indexOf(inv.status as InvocationStatus)
    const ei = ENTRIES.indexOf(inv.entry as InvocationEntry)
    if (si < 0 || typeof inv.status !== 'string') p.add(`invocations[${i}].status is invalid`)
    if (ei < 0 || typeof inv.entry !== 'string') p.add(`invocations[${i}].entry is invalid`)
    const dep = inv.depth
    if (!isCount(dep)) p.add(`invocations[${i}].depth must be a non-negative integer`)
    const par = inv.parent
    if (par === null) {
      if (dep !== 0) p.add(`invocations[${i}] has no parent but depth ${String(dep)}`)
    } else if (!isInt(par) || par < 0 || par >= i) {
      p.add(`invocations[${i}].parent must reference an earlier invocation`)
    } else {
      if (dep !== depth[par] + 1) p.add(`invocations[${i}].depth must be parent depth + 1`)
      if ((s as number) < start[par]) p.add(`invocations[${i}] starts before its parent`)
      else if ((s as number) + (d as number) > start[par] + dur[par] && inv.status !== 'unclosed') {
        p.add(`invocations[${i}] ends after its parent`)
      }
    }
    fn[i] = f as number
    parent[i] = par === null ? -1 : (par as number)
    depth[i] = dep as number
    start[i] = s as number
    dur[i] = d as number
    st[i] = si
    en[i] = ei
    if ((dep as number) > maxDepth) maxDepth = dep as number
    if ((s as number) + (d as number) > endNs) endNs = (s as number) + (d as number)
  }
  p.check()

  // aggregates
  const afns = aggs.functions as Obj
  const aggregates: TraceAggregate[] = new Array(nFn)
  for (const [i, f] of functions.entries()) {
    const a = afns[f.id]
    if (!isObj(a)) {
      p.add(`aggregates.functions is missing ${f.id.slice(0, 120)}`)
      continue
    }
    for (const k of ['calls', 'resumes', 'inclusive_ns', 'self_ns', 'max_depth']) {
      if (!isCount(a[k])) p.add(`aggregates for ${f.id.slice(0, 120)}: ${k} must be a non-negative integer`)
    }
    const exc = a.exceptions ?? {}
    if (!isObj(exc) || !Object.entries(exc).every(([k, v]) => isText(k) && isCount(v))) {
      p.add(`aggregates for ${f.id.slice(0, 120)}: exceptions must map type names to counts`)
    }
    aggregates[i] = { ...(a as unknown as TraceAggregate), exceptions: (isObj(exc) ? exc : {}) as Record<string, number> }
  }
  const edges: TraceIndex['edges'] = []
  for (const [j, e] of (aggs.edges as unknown[]).entries()) {
    if (!isObj(e) || !isText(e.callee) || !fnById.has(e.callee) || !isCount(e.calls)) {
      p.add(`aggregates.edges[${j}] is malformed or references an unknown function`)
      continue
    }
    if (e.caller !== null && (!isText(e.caller) || !fnById.has(e.caller))) {
      p.add(`aggregates.edges[${j}] references an unknown caller`)
      continue
    }
    edges.push({ caller: e.caller as string | null, callee: e.callee, calls: e.calls })
  }
  const totals = aggs.totals as Obj
  for (const k of ['calls', 'functions', 'edges', 'max_depth', 'exceptions']) {
    if (!isCount(totals[k])) p.add(`aggregates.totals.${k} must be a non-negative integer`)
  }
  p.check()

  // Per-function and per-depth indices (counting sort keeps start order).
  const byFn = bucket(fn, nFn, n)
  const byDepth = bucket(depth, maxDepth + 1, n)
  const notes = Array.isArray(comp.notes) ? comp.notes.filter((x): x is string => isText(x)).slice(0, 50) : []
  const git = isObj(run.git) && isText(run.git.commit) ? run.git : null
  return {
    meta: {
      runId: (run.id as string | null | undefined) ?? null,
      label: (run.label as string | null | undefined) ?? null,
      script: run.script as string,
      python: (py as Obj).version as string,
      startedAt: (run.started_at as string | null | undefined) ?? null,
      git: git
        ? {
            commit: git.commit as string,
            dirty: typeof git.dirty === 'boolean' ? git.dirty : null,
            untracked_files: typeof git.untracked_files === 'boolean' ? git.untracked_files : null,
          }
        : null,
      outcome: status.outcome as string,
      exitCode: (status.exit_code as number | null | undefined) ?? null,
      exceptionType: (status.exception_type as string | null | undefined) ?? null,
      wallNs: status.wall_duration_ns as number,
      complete: comp.complete as boolean,
      truncated: comp.truncated as boolean,
      maxInvocations: comp.max_invocations as number,
      recordedInvocations: comp.recorded_invocations as number,
      droppedInvocations: comp.dropped_invocations as number,
      notes,
      issues: UNRELIABLE.filter((k) => ((comp[k] as number) ?? 0) > 0),
      totals: totals as unknown as TraceMeta['totals'],
    },
    functions,
    fnById,
    aggregates,
    edges,
    n,
    fn,
    parent,
    depth,
    start,
    dur,
    status: st,
    entry: en,
    byFn,
    byDepth,
    maxDepth,
    endNs,
  }
}

function bucket(keys: Int32Array, nKeys: number, n: number): Int32Array[] {
  const counts = new Int32Array(nKeys)
  for (let i = 0; i < n; i++) counts[keys[i]]++
  const out = Array.from({ length: nKeys }, (_, k) => new Int32Array(counts[k]))
  const fill = new Int32Array(nKeys)
  for (let i = 0; i < n; i++) {
    const k = keys[i]
    out[k][fill[k]++] = i
  }
  return out
}

function isSafePath(p: unknown): p is string {
  if (!isText(p) || p.includes('\\') || p.startsWith('/') || /^[A-Za-z]:/.test(p)) return false
  return p.split('/').every((part) => part !== '' && part !== '.' && part !== '..')
}

/** Caller chain (outermost first) of an invocation, bounded. */
export function callerChain(t: TraceIndex, inv: number, limit = 64): number[] {
  const chain: number[] = []
  let cur = t.parent[inv]
  while (cur >= 0 && chain.length < limit) {
    chain.push(cur)
    cur = t.parent[cur]
  }
  return chain.reverse()
}

/** Rough in-memory size of an index (for the session memory budget). */
export function indexBytes(t: TraceIndex): number {
  return t.n * (4 * 3 + 8 * 2 + 2) * 2 + t.functions.length * 200
}

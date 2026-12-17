// Comparison documents ("deltaframe.comparison" v1), produced by `deltaframe compare`.
// The viewer never computes severities: every finding, rule and number comes from the file.
import {
  ParseError,
  Problems,
  depthExceeds,
  isCount,
  isFiniteNum,
  isInt,
  isObj,
  isOptText,
  isText,
  oneOf,
  parseJsonText,
  type Obj,
} from './validate'

export const SEVERITIES = ['critical', 'high', 'medium', 'low', 'info'] as const
export type Severity = (typeof SEVERITIES)[number]
export const DIRECTIONS = ['regression', 'improvement', 'neutral'] as const
export type Direction = (typeof DIRECTIONS)[number]
export const OUTCOMES = ['completed', 'exit', 'exception', 'interrupted'] as const
export const VERDICTS = ['regression', 'inconclusive', 'no_regression'] as const
export type Verdict = (typeof VERDICTS)[number]
const ROW_STATUS = ['added', 'removed', 'common'] as const

export interface Aggregate {
  calls: number
  resumes: number
  inclusive_ns: number
  self_ns: number
  max_depth: number
  exceptions: Record<string, number>
}

export interface Location {
  path: string
  line: number
  qualname: string
}

export interface FunctionRow {
  function: string
  status: (typeof ROW_STATUS)[number]
  baseline: Aggregate | null
  modified: Aggregate | null
  location: Location | null
}

export interface EdgeRow {
  caller: string | null
  callee: string
  baseline_calls: number
  modified_calls: number
  status: (typeof ROW_STATUS)[number]
}

export interface Finding {
  id: string
  kind: string
  severity: Severity
  direction: Direction
  confidence: string
  title: string
  function: string | null
  location: Location | null
  evidence: Record<string, unknown>
  rule: string
  inconclusive: boolean
  inconclusive_reasons: string[]
  /** Shown, but never part of the verdict, worst severity or --fail-on. */
  advisory: boolean
}

export interface ReliabilityIssue {
  code: string
  detail: string
  affects: string
  functions: string[] | null
}

export interface Totals {
  calls: number
  functions: number
  edges: number
  max_depth: number
  exceptions: number
}

export interface RunSummary {
  run_id: string | null
  label: string | null
  script: string
  python: string
  git: { commit: string; dirty: boolean | null; untracked_files?: boolean | null } | null
  outcome: string
  exit_code: number | null
  exception_type: string | null
  wall_duration_ns: number
  complete: boolean
  truncated: boolean
  totals: Totals
  reliability: { reliable: boolean; timeline_truncated: boolean; issues: ReliabilityIssue[] } | null
}

export interface Comparison {
  format: 'deltaframe.comparison'
  schema_version: 1
  baseline: RunSummary
  modified: RunSummary
  summary: {
    verdict: Verdict
    same_recording: boolean
    identical_structure: boolean
    worst_regression_severity: Severity | null
    worst_inconclusive_severity: Severity | null
    inconclusive_findings: number
    advisory_findings: number
    worst_advisory_severity: Severity | null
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
  /** Present when the revisions were recorded several times (`--repeat`). */
  repeat: RepeatSummary | null
}

export interface RepeatTiming {
  function: string
  runs: number
  baseline_median_ns: number
  baseline_iqr_ns: [number, number]
  modified_median_ns: number
  modified_iqr_ns: [number, number]
  paired_delta_median_ns: number
  paired_delta_iqr_ns: [number, number]
  pairs_slower: number
  pairs_faster: number
}

export interface SideVariability {
  stable: boolean
  outcome_varies: boolean
  varying_functions: number
  functions: string[]
}

export interface RepeatSummary {
  runs: number
  warmups: number
  orders: string[]
  variability: { baseline: SideVariability; modified: SideVariability }
  timing: RepeatTiming[]
}

const isInt64 = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v)
const isPair = (v: unknown): v is [number, number] => Array.isArray(v) && v.length === 2 && v.every(isInt64)

function readVariability(v: unknown, where: string, p: Problems): SideVariability {
  if (!isObj(v) || typeof v.stable !== 'boolean' || typeof v.outcome_varies !== 'boolean' || !isCount(v.varying_functions)) {
    p.add(`${where} is malformed`)
    return { stable: false, outcome_varies: false, varying_functions: 0, functions: [] }
  }
  const fns = Array.isArray(v.functions) ? v.functions.filter((f): f is string => isText(f)).slice(0, 1000) : []
  return { stable: v.stable, outcome_varies: v.outcome_varies, varying_functions: v.varying_functions, functions: fns }
}

/** The optional `repeat` section; malformed content is an error, absence is not. */
function readRepeat(v: unknown, p: Problems): RepeatSummary | null {
  if (v === undefined || v === null) return null
  if (!isObj(v) || !isCount(v.runs) || v.runs < 2 || !isCount(v.warmups) || !Array.isArray(v.orders) || !isObj(v.variability) || !Array.isArray(v.timing)) {
    p.add('repeat is malformed')
    return null
  }
  const orders = v.orders.filter((o): o is string => o === 'AB' || o === 'BA')
  if (orders.length !== v.orders.length) p.add('repeat.orders must contain only "AB" or "BA"')
  const timing: RepeatTiming[] = []
  for (const [i, r] of v.timing.slice(0, 1000).entries()) {
    const ok =
      isObj(r) &&
      isText(r.function) &&
      isCount(r.runs) &&
      isCount(r.baseline_median_ns) &&
      isCount(r.modified_median_ns) &&
      isInt64(r.paired_delta_median_ns) &&
      isPair(r.baseline_iqr_ns) &&
      isPair(r.modified_iqr_ns) &&
      isPair(r.paired_delta_iqr_ns) &&
      isCount(r.pairs_slower) &&
      isCount(r.pairs_faster)
    if (!ok) {
      p.add(`repeat.timing[${i}] is malformed`)
      continue
    }
    timing.push(r as unknown as RepeatTiming)
  }
  return {
    runs: v.runs,
    warmups: v.warmups,
    orders,
    variability: {
      baseline: readVariability(v.variability.baseline, 'repeat.variability.baseline', p),
      modified: readVariability(v.variability.modified, 'repeat.variability.modified', p),
    },
    timing,
  }
}

const LIMITS = { functions: 200_000, edges: 1_000_000, findings: 1_000_000, caveats: 1_000 }

function readAggregate(v: unknown, where: string, p: Problems): Aggregate | null {
  if (v === null) return null
  if (!isObj(v)) {
    p.add(`${where} must be an object or null`)
    return null
  }
  for (const k of ['calls', 'resumes', 'inclusive_ns', 'self_ns', 'max_depth']) {
    if (!isCount(v[k])) p.add(`${where}.${k} must be a non-negative integer`)
  }
  const exc = v.exceptions ?? {}
  if (!isObj(exc) || !Object.entries(exc).every(([k, n]) => isText(k) && isCount(n))) {
    p.add(`${where}.exceptions must map type names to counts`)
  }
  return { ...(v as unknown as Aggregate), exceptions: (isObj(exc) ? exc : {}) as Record<string, number> }
}

function readLocation(v: unknown, where: string, p: Problems): Location | null {
  if (v == null) return null
  if (!isObj(v) || !isText(v.path) || !isCount(v.line) || !isText(v.qualname)) {
    p.add(`${where} must be null or {path, line, qualname}`)
    return null
  }
  return { path: v.path, line: v.line, qualname: v.qualname }
}

function readTotals(v: unknown, where: string, p: Problems): Totals {
  const t = isObj(v) ? v : {}
  if (!isObj(v)) p.add(`${where} must be an object`)
  for (const k of ['calls', 'functions', 'edges', 'max_depth', 'exceptions']) {
    if (!isCount(t[k])) p.add(`${where}.${k} must be a non-negative integer`)
  }
  return t as unknown as Totals
}

function readRun(v: unknown, side: string, p: Problems): RunSummary {
  if (!isObj(v)) {
    p.add(`"${side}" must be an object`)
    p.raise()
  }
  if (!isText(v.script)) p.add(`${side}.script must be a string`)
  if (!isText(v.python)) p.add(`${side}.python must be a string`)
  if (!oneOf(v.outcome, OUTCOMES)) p.add(`${side}.outcome must be one of ${OUTCOMES.join(', ')}`)
  if (!(v.exit_code == null || isInt(v.exit_code))) p.add(`${side}.exit_code must be an integer or null`)
  for (const k of ['label', 'exception_type', 'run_id']) {
    if (!isOptText(v[k])) p.add(`${side}.${k} must be a string or null`)
  }
  if (!isCount(v.wall_duration_ns)) p.add(`${side}.wall_duration_ns must be a non-negative integer`)
  for (const k of ['complete', 'truncated']) {
    if (typeof v[k] !== 'boolean') p.add(`${side}.${k} must be a boolean`)
  }
  let git: RunSummary['git'] = null
  if (v.git != null) {
    const g = v.git
    if (!isObj(g) || !isText(g.commit) || !/^[0-9a-f]{7,64}$/.test(g.commit)) {
      p.add(`${side}.git must be null or an object with a hexadecimal commit`)
    } else {
      git = {
        commit: g.commit,
        dirty: typeof g.dirty === 'boolean' ? g.dirty : null,
        untracked_files: typeof g.untracked_files === 'boolean' ? g.untracked_files : null,
      }
    }
  }
  let reliability: RunSummary['reliability'] = null
  if (v.reliability != null) {
    const r = v.reliability
    const issuesOk =
      isObj(r) &&
      Array.isArray(r.issues) &&
      r.issues.length <= 50 &&
      r.issues.every(
        (i) =>
          isObj(i) &&
          isText(i.code) &&
          isText(i.detail, true) &&
          isText(i.affects, true) &&
          (i.functions == null || (Array.isArray(i.functions) && i.functions.every((f) => isText(f)))),
      )
    if (!isObj(r) || typeof r.reliable !== 'boolean' || !issuesOk) {
      p.add(`${side}.reliability is malformed`)
    } else {
      reliability = {
        reliable: r.reliable as boolean,
        timeline_truncated: r.timeline_truncated === true,
        issues: (r.issues as Obj[]).map((i) => ({
          code: i.code as string,
          detail: i.detail as string,
          affects: i.affects as string,
          functions: (i.functions as string[] | null | undefined) ?? null,
        })),
      }
    }
  }
  return {
    run_id: (v.run_id as string | null | undefined) ?? null,
    label: (v.label as string | null | undefined) ?? null,
    script: v.script as string,
    python: v.python as string,
    git,
    outcome: v.outcome as string,
    exit_code: (v.exit_code as number | null | undefined) ?? null,
    exception_type: (v.exception_type as string | null | undefined) ?? null,
    wall_duration_ns: v.wall_duration_ns as number,
    complete: v.complete as boolean,
    truncated: v.truncated as boolean,
    totals: readTotals(v.totals, `${side}.totals`, p),
    reliability,
  }
}

function validEvidence(v: unknown): v is Record<string, unknown> {
  if (!isObj(v) || Object.keys(v).length > 50 || depthExceeds(v, 3)) return false
  const ok = (x: unknown): boolean =>
    x === null ||
    typeof x === 'boolean' ||
    isFiniteNum(x) ||
    isText(x, true) ||
    (isObj(x) && Object.values(x).every(ok)) ||
    (Array.isArray(x) && x.length <= 50 && x.every(ok))
  return Object.values(v).every(ok)
}

/** Parse and validate an untrusted comparison document. Throws ParseError. */
export function parseComparison(text: string): Comparison {
  const data = parseJsonText(text, 'comparison file')
  return validateComparison(data)
}

export function validateComparison(data: unknown): Comparison {
  if (!isObj(data)) throw new ParseError('The comparison file must contain a JSON object.')
  if (data.format === 'deltaframe.trace') {
    throw new ParseError('This is a single trace, not a comparison.')
  }
  if (data.format !== 'deltaframe.comparison') {
    throw new ParseError('Not a DeltaFrame comparison file (the "format" field is missing or different).')
  }
  if (data.schema_version !== 1) {
    throw new ParseError(
      `Unsupported comparison schema_version ${String(data.schema_version).slice(0, 20)}; this viewer supports 1.`,
    )
  }
  const p = new Problems('comparison')
  for (const key of ['baseline', 'modified', 'summary']) {
    if (!isObj(data[key])) p.add(`missing or invalid "${key}" section`)
  }
  for (const key of ['findings', 'functions', 'edges', 'caveats'] as const) {
    const v = data[key]
    if (!Array.isArray(v)) p.add(`missing or invalid "${key}" list`)
    else if (v.length > LIMITS[key]) p.add(`too many ${key} (${v.length} > ${LIMITS[key]})`)
  }
  p.check()
  const baseline = readRun(data.baseline, 'baseline', p)
  const modified = readRun(data.modified, 'modified', p)

  const caveats = data.caveats as unknown[]
  if (!caveats.every((c) => isText(c, true))) p.add('caveats must be strings')

  const functions: FunctionRow[] = []
  const ids = new Set<string>()
  for (const [i, f] of (data.functions as unknown[]).entries()) {
    const where = `functions[${i}]`
    if (!isObj(f) || !isText(f.function)) {
      p.add(`${where} must have a function id`)
      continue
    }
    if (ids.has(f.function)) p.add(`${where}.function is duplicated`)
    ids.add(f.function)
    if (!oneOf(f.status, ROW_STATUS)) p.add(`${where}.status must be added, removed or common`)
    const b = readAggregate(f.baseline, `${where}.baseline`, p)
    const m = readAggregate(f.modified, `${where}.modified`, p)
    const want = b === null ? 'added' : m === null ? 'removed' : 'common'
    if (b === null && m === null) p.add(`${where} has no data for either side`)
    else if (f.status !== want) p.add(`${where}.status does not match which sides have data`)
    functions.push({
      function: f.function,
      status: f.status as FunctionRow['status'],
      baseline: b,
      modified: m,
      location: readLocation(f.location, `${where}.location`, p),
    })
  }

  const edges: EdgeRow[] = []
  const edgeKeys = new Set<string>()
  for (const [i, e] of (data.edges as unknown[]).entries()) {
    const where = `edges[${i}]`
    if (!isObj(e)) {
      p.add(`${where} must be an object`)
      continue
    }
    if (!isText(e.callee) || !ids.has(e.callee)) p.add(`${where} references an unknown function`)
    if (e.caller !== null && (!isText(e.caller) || !ids.has(e.caller))) {
      p.add(`${where} references an unknown caller`)
    }
    if (!isCount(e.baseline_calls) || !isCount(e.modified_calls)) p.add(`${where} call counts must be integers`)
    if (!oneOf(e.status, ROW_STATUS)) p.add(`${where}.status must be added, removed or common`)
    const key = `${String(e.caller)}\u0000${String(e.callee)}`
    if (edgeKeys.has(key)) p.add(`${where} duplicates another caller/callee pair`)
    edgeKeys.add(key)
    edges.push(e as unknown as EdgeRow)
  }

  const findings: Finding[] = []
  const findingIds = new Set<string>()
  for (const [i, f] of (data.findings as unknown[]).entries()) {
    const where = `findings[${i}]`
    if (!isObj(f)) {
      p.add(`${where} must be an object`)
      continue
    }
    if (!isText(f.id)) p.add(`${where}.id must be a string`)
    else if (findingIds.has(f.id)) p.add(`${where}.id is duplicated`)
    else findingIds.add(f.id)
    if (!isText(f.kind)) p.add(`${where}.kind must be a string`)
    if (!oneOf(f.severity, SEVERITIES)) p.add(`${where}.severity must be one of ${SEVERITIES.join(', ')}`)
    if (!oneOf(f.direction, DIRECTIONS)) p.add(`${where}.direction is invalid`)
    if (!isText(f.confidence)) p.add(`${where}.confidence must be a string`)
    if (!isText(f.title)) p.add(`${where}.title must be a string`)
    if (!isText(f.rule, true)) p.add(`${where}.rule must be a string`)
    if (f.function != null && (!isText(f.function) || !ids.has(f.function))) {
      p.add(`${where}.function references an unknown function`)
    }
    if (!validEvidence(f.evidence)) p.add(`${where}.evidence must be a small object of plain values`)
    const reasons = f.inconclusive_reasons ?? []
    if (f.inconclusive != null && typeof f.inconclusive !== 'boolean') p.add(`${where}.inconclusive must be a boolean`)
    if (!Array.isArray(reasons) || !reasons.every((r) => isText(r))) {
      p.add(`${where}.inconclusive_reasons must be a list of strings`)
    }
    if (f.advisory != null && typeof f.advisory !== 'boolean') p.add(`${where}.advisory must be a boolean`)
    findings.push({
      ...(f as unknown as Finding),
      function: (f.function as string | null | undefined) ?? null,
      location: readLocation(f.location, `${where}.location`, p),
      inconclusive: f.inconclusive === true,
      inconclusive_reasons: Array.isArray(reasons) ? (reasons as string[]) : [],
      advisory: f.advisory === true,
    })
  }

  const s = data.summary as Obj
  const pair = (v: unknown, name: string) => {
    if (!isObj(v) || !isCount(v.baseline) || !isCount(v.modified)) p.add(`summary.${name} must hold two counts`)
  }
  pair(s.total_calls, 'total_calls')
  pair(s.max_depth, 'max_depth')
  if (!(s.worst_regression_severity == null || oneOf(s.worst_regression_severity, SEVERITIES))) {
    p.add('summary.worst_regression_severity is invalid')
  }
  if (s.verdict != null && !oneOf(s.verdict, VERDICTS)) p.add('summary.verdict is invalid')
  const counts = s.findings_by_severity
  if (!isObj(counts) || !SEVERITIES.every((k) => isCount(counts[k] ?? 0))) {
    p.add('summary.findings_by_severity must hold counts')
  }
  for (const k of [
    'regressions',
    'improvements',
    'functions_added',
    'functions_removed',
    'functions_with_changed_calls',
    'edges_added',
    'edges_removed',
  ]) {
    if (s[k] != null && !isCount(s[k])) p.add(`summary.${k} must be a non-negative integer`)
  }
  p.check()

  const repeat = readRepeat(data.repeat, p)
  p.check()

  // Older v1 comparisons predate verdicts and reliability; derive only what is implied.
  const worst = (s.worst_regression_severity as Severity | null | undefined) ?? null
  const verdict: Verdict = oneOf(s.verdict, VERDICTS) ? s.verdict : worst ? 'regression' : 'no_regression'
  return {
    format: 'deltaframe.comparison',
    schema_version: 1,
    baseline,
    modified,
    summary: {
      ...(s as unknown as Comparison['summary']),
      verdict,
      same_recording: s.same_recording === true,
      worst_regression_severity: worst,
      worst_inconclusive_severity: oneOf(s.worst_inconclusive_severity, SEVERITIES)
        ? s.worst_inconclusive_severity
        : null,
      inconclusive_findings: isCount(s.inconclusive_findings) ? s.inconclusive_findings : 0,
      advisory_findings: isCount(s.advisory_findings)
        ? s.advisory_findings
        : findings.filter((f) => f.advisory).length,
      worst_advisory_severity: oneOf(s.worst_advisory_severity, SEVERITIES) ? s.worst_advisory_severity : null,
      identical_structure: s.identical_structure === true,
    },
    caveats: caveats as string[],
    findings,
    functions,
    edges,
    repeat,
  }
}

export const SEV_RANK: Record<Severity, number> = { critical: 0, high: 1, medium: 2, low: 3, info: 4 }

/** Findings grouped by function id. */
export function findingIndex(cmp: Comparison): Map<string, Finding[]> {
  const out = new Map<string, Finding[]>()
  for (const f of cmp.findings) {
    if (!f.function) continue
    const list = out.get(f.function)
    if (list) list.push(f)
    else out.set(f.function, [f])
  }
  return out
}

/** A regression that counts for the verdict and --fail-on. */
export function isGating(f: Finding): boolean {
  return f.direction === 'regression' && !f.advisory
}

/**
 * The finding to lead with: the most severe conclusive gating regression, then advisory
 * regressions, then anything else; most severe first within each group.
 */
export function leadFinding(cmp: Comparison, preferFunction?: string): Finding | null {
  const ranked = [...cmp.findings].sort(
    (a, b) =>
      Number(a.inconclusive) - Number(b.inconclusive) ||
      Number(isGating(b)) - Number(isGating(a)) ||
      Number(b.direction === 'regression') - Number(a.direction === 'regression') ||
      SEV_RANK[a.severity] - SEV_RANK[b.severity],
  )
  const top = ranked[0] ?? null
  if (!top || !preferFunction) return top
  // A curated focal function is preferred only among findings as strong as the top one.
  const focal = ranked.find(
    (f) =>
      f.function === preferFunction &&
      f.severity === top.severity &&
      f.inconclusive === top.inconclusive &&
      f.advisory === top.advisory &&
      f.direction === top.direction,
  )
  return focal ?? top
}

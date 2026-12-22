// Turning a set of imported files into one session: a comparison, its two recordings, or both.
// Traces are attached to comparison sides only by run id, and only after their summaries
// agree with the comparison; invocation indices are never matched across sides.
import { validateComparison, type Comparison } from './comparison'
import { indexTrace, type TraceIndex } from './trace'
import { MAX_FILE_BYTES, MAX_SESSION_BYTES, ParseError, isObj, parseJsonText } from './validate'

export interface LoadedFile {
  name: string
  text: string
}

export interface Session {
  kind: 'linked' | 'comparison' | 'pair' | 'single'
  comparison: Comparison | null
  baseline: TraceIndex | null
  modified: TraceIndex | null
  /** Set when both sides are the same recording (a self-comparison). */
  sameRecording: boolean
  /** File names, shown locally only; never placed in URLs or reports. */
  files: { comparison?: string; baseline?: string; modified?: string }
  notices: string[]
  bytes: number
}

export class LinkError extends ParseError {
  readonly recovery: string
  constructor(message: string, recovery: string, problems: string[] = []) {
    super(message, problems)
    this.recovery = recovery
  }
}

type Parsed = { name: string; kind: 'comparison'; value: Comparison } | { name: string; kind: 'trace'; value: TraceIndex }

const MIB = 1024 * 1024

/**
 * Check a selection by the sizes the browser reports, before any file is read. `kept` is a
 * file that stays loaded and will be opened together with the selection.
 */
export function checkSelection(files: readonly { name: string; size: number }[], kept?: { size: number }): void {
  const tooBig = files.find((f) => f.size > MAX_FILE_BYTES)
  if (tooBig) {
    throw new LinkError(
      `${tooBig.name} is larger than ${MAX_FILE_BYTES / MIB} MiB.`,
      'Record with a lower --max-invocations, or inspect it with deltaframe inspect.',
    )
  }
  const total = files.reduce((n, f) => n + f.size, kept?.size ?? 0)
  if (total > MAX_SESSION_BYTES) {
    throw new LinkError(
      `These files are larger than ${MAX_SESSION_BYTES / MIB} MiB together.`,
      'Open fewer or smaller files.',
    )
  }
  const most = kept ? 2 : 3
  if (files.length > most) {
    throw new LinkError(
      `Choose 1 to ${most} files (got ${files.length}).`,
      kept
        ? 'Select the two trace files that belong to this comparison.'
        : 'Select a comparison, one or two traces, or a comparison with its two traces.',
    )
  }
}

function classify(file: LoadedFile): Parsed {
  if (file.text.length > MAX_FILE_BYTES) {
    throw new LinkError(
      `${file.name} is larger than ${MAX_FILE_BYTES / MIB} MiB.`,
      'Record with a lower --max-invocations or inspect it with `deltaframe inspect`.',
    )
  }
  const data = parseJsonText(file.text, `file ${file.name}`)
  const format = isObj(data) ? data.format : undefined
  try {
    if (format === 'deltaframe.comparison') return { name: file.name, kind: 'comparison', value: validateComparison(data) }
    if (format === 'deltaframe.trace') return { name: file.name, kind: 'trace', value: indexTrace(data) }
  } catch (e) {
    const err = e as ParseError
    throw new LinkError(`${file.name}: ${err.message}`, 'Check that the file was written by DeltaFrame and not edited.', err.problems)
  }
  throw new LinkError(
    `${file.name} is not a DeltaFrame trace or comparison.`,
    'Choose files written by `deltaframe record` or `deltaframe compare`.',
  )
}

/** Build a session from 1-3 imported files. Throws LinkError with a recovery hint. */
export function buildSession(files: LoadedFile[]): Session {
  if (files.length === 0 || files.length > 3) {
    throw new LinkError(
      `Choose 1 to 3 files (got ${files.length}).`,
      'Select a comparison, one or two traces, or a comparison with its two traces.',
    )
  }
  const bytes = files.reduce((n, f) => n + f.text.length, 0)
  if (bytes > MAX_SESSION_BYTES) {
    throw new LinkError('These files are too large to open together.', 'Open fewer or smaller files.')
  }
  const parsed = files.map(classify)
  const cmps = parsed.filter((p) => p.kind === 'comparison')
  const traces = parsed.filter((p): p is Extract<Parsed, { kind: 'trace' }> => p.kind === 'trace')
  if (cmps.length > 1) {
    throw new LinkError('More than one comparison was selected.', 'Open one comparison at a time.')
  }
  const cmp = (cmps[0]?.value as Comparison | undefined) ?? null
  const base: Session = {
    kind: 'single',
    comparison: cmp,
    baseline: null,
    modified: null,
    sameRecording: false,
    files: {},
    notices: [],
    bytes,
  }
  if (cmp) base.files.comparison = cmps[0].name

  if (cmp && traces.length === 0) return { ...base, kind: 'comparison' }
  if (cmp && traces.length === 1) {
    throw new LinkError(
      'Only one recording was selected for this comparison.',
      'Select the comparison together with both of its trace files.',
    )
  }
  if (cmp) return link(base, cmp, traces[0], traces[1])
  if (traces.length === 1) {
    return { ...base, kind: 'single', baseline: traces[0].value, files: { baseline: traces[0].name } }
  }
  // Two traces, no comparison: order by label when they say so, otherwise as selected.
  let [a, b] = traces
  if (a.value.meta.label === 'modified' && b.value.meta.label !== 'modified') [a, b] = [b, a]
  const same = a.value.meta.runId !== null && a.value.meta.runId === b.value.meta.runId
  return {
    ...base,
    kind: 'pair',
    baseline: a.value,
    modified: b.value,
    sameRecording: same,
    files: { baseline: a.name, modified: b.name },
    notices: [
      'No comparison file was loaded, so there are no findings. Findings and severities come only from the DeltaFrame CLI.',
      ...(same ? ['Both files are the same recording.'] : []),
    ],
  }
}

function link(
  session: Session,
  cmp: Comparison,
  a: Extract<Parsed, { kind: 'trace' }>,
  b: Extract<Parsed, { kind: 'trace' }>,
): Session {
  const want = { baseline: cmp.baseline.run_id, modified: cmp.modified.run_id }
  const recovery =
    'Select the comparison together with the two trace files it was created from, or create a new comparison with `deltaframe compare baseline.json modified.json --out comparison.json`.'
  if (!want.baseline || !want.modified) {
    throw new LinkError('This comparison does not record run ids, so its traces cannot be matched safely.', recovery)
  }
  const ids = [a.value.meta.runId, b.value.meta.runId]
  if (want.baseline === want.modified) {
    // A self-comparison: both files must be that one recording.
    if (ids[0] !== want.baseline || ids[1] !== want.baseline) {
      throw new LinkError('These traces are not the recording this comparison was made from.', recovery)
    }
    checkSide(cmp, 'baseline', a.value)
    return {
      ...session,
      kind: 'linked',
      baseline: a.value,
      modified: a.value,
      sameRecording: true,
      files: { ...session.files, baseline: a.name, modified: b.name },
      notices: ['Both sides are the same recording; this checks the comparison itself, not two executions.'],
    }
  }
  if (ids[0] !== null && ids[0] === ids[1]) {
    throw new LinkError('Both trace files are the same recording.', recovery)
  }
  const byId = new Map([
    [a.value.meta.runId, a],
    [b.value.meta.runId, b],
  ])
  const baseline = byId.get(want.baseline)
  const modified = byId.get(want.modified)
  const missing = [!baseline && 'baseline', !modified && 'modified'].filter(Boolean)
  if (missing.length) {
    throw new LinkError(
      `The selected traces do not include the ${missing.join(' and ')} recording of this comparison (run ids differ).`,
      recovery,
    )
  }
  checkSide(cmp, 'baseline', baseline!.value)
  checkSide(cmp, 'modified', modified!.value)
  return {
    ...session,
    kind: 'linked',
    baseline: baseline!.value,
    modified: modified!.value,
    files: { ...session.files, baseline: baseline!.name, modified: modified!.name },
  }
}

/** The comparison's side summary must match the trace before evidence is linked. */
function checkSide(cmp: Comparison, side: 'baseline' | 'modified', t: TraceIndex): void {
  const s = cmp[side]
  const problems: string[] = []
  if (s.script !== t.meta.script) problems.push('entry script differs')
  if (s.outcome !== t.meta.outcome) problems.push('outcome differs')
  for (const k of ['calls', 'functions', 'edges', 'max_depth', 'exceptions'] as const) {
    if (s.totals[k] !== t.meta.totals[k]) problems.push(`total ${k} differs (${s.totals[k]} vs ${t.meta.totals[k]})`)
  }
  for (const row of cmp.functions) {
    const agg = row[side]
    const idx = t.fnById.get(row.function)
    if ((agg === null) !== (idx === undefined)) {
      problems.push(`function ${row.function.slice(0, 80)} is ${agg ? 'missing from' : 'unexpected in'} the trace`)
    } else if (agg && idx !== undefined && t.aggregates[idx].calls !== agg.calls) {
      problems.push(`call count of ${row.function.slice(0, 80)} differs`)
    }
    if (problems.length > 5) break
  }
  if (problems.length) {
    throw new LinkError(
      `The ${side} trace does not match this comparison: ${problems.slice(0, 3).join('; ')}.`,
      'The trace may have been re-recorded after the comparison was made. Re-run `deltaframe compare` on the traces you have.',
      problems,
    )
  }
}

/** The CLI command that produces authoritative findings for two loaded traces. */
export function compareCommand(files: Session['files']): string {
  const q = (s: string) => (/^[\w.\-/]+$/.test(s) ? s : `"${s.replace(/["\\$`]/g, '')}"`)
  return `deltaframe compare ${q(files.baseline ?? 'baseline.json')} ${q(files.modified ?? 'modified.json')} --out comparison.json --markdown report.md`
}

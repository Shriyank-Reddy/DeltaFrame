// Pure timeline geometry over a TraceIndex. On one thread at most one frame is active per
// depth, so each depth row is a list of disjoint segments sorted by start (and by end). All
// lookups are binary searches; nothing here allocates per event except the bounded results.
import type { TraceIndex } from './trace'

export interface DrawItem {
  /** Segment (or merged group) start and end in ns. */
  start: number
  end: number
  /** Number of recorded segments merged into this item (1 = a single segment). */
  count: number
  /** First invocation in the item. */
  first: number
  /** Function index when every merged segment belongs to one function, else -1. */
  fn: number
  /** Status index of the single segment, or -1 for merged groups. */
  status: number
  /** Whether any merged segment matches the highlight predicate. */
  highlighted: boolean
}

/** First position in `row` whose segment ends at or after `t`. */
export function firstEndingAfter(trace: TraceIndex, row: Int32Array, t: number): number {
  let lo = 0
  let hi = row.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    const i = row[mid]
    if (trace.start[i] + trace.dur[i] < t) lo = mid + 1
    else hi = mid
  }
  return lo
}

/**
 * Items to draw for one depth row in [t0, t1], merging segments that would share a pixel.
 * `minNs` is the width of one pixel in ns. Output size is bounded by the visible pixels.
 */
export function rowItems(
  trace: TraceIndex,
  depth: number,
  t0: number,
  t1: number,
  minNs: number,
  highlight?: (inv: number) => boolean,
  cutoff = Infinity,
): DrawItem[] {
  const row = trace.byDepth[depth]
  if (!row) return []
  const out: DrawItem[] = []
  let cur: DrawItem | null = null
  for (let k = firstEndingAfter(trace, row, t0); k < row.length; k++) {
    const i = row[k]
    const s = trace.start[i]
    if (s > t1 || s > cutoff) break
    const e = Math.min(s + trace.dur[i], cutoff)
    const hl = highlight ? highlight(i) : false
    // Merge sub-pixel segments into the previous item when it is itself a sub-pixel group;
    // segments wider than a pixel are always drawn on their own.
    const tiny = e - s < minNs
    const curTiny = cur !== null && (cur.count > 1 || cur.end - cur.start < minNs)
    if (cur && tiny && curTiny && s - cur.end < minNs) {
      cur.end = Math.max(cur.end, e)
      cur.count++
      if (cur.fn !== trace.fn[i]) cur.fn = -1
      cur.status = -1
      cur.highlighted ||= hl
      continue
    }
    cur = { start: s, end: e, count: 1, first: i, fn: trace.fn[i], status: trace.status[i], highlighted: hl }
    out.push(cur)
  }
  return out
}

/** Invocations at `depth` overlapping [t - tol, t + tol], at most `limit` of them. */
export function hitTest(trace: TraceIndex, depth: number, t: number, tol: number, limit = 1000): number[] {
  const row = trace.byDepth[depth]
  if (!row) return []
  const out: number[] = []
  for (let k = firstEndingAfter(trace, row, t - tol); k < row.length && out.length < limit; k++) {
    const i = row[k]
    if (trace.start[i] > t + tol) break
    out.push(i)
  }
  return out
}

/** The active invocation at each depth at time `t` (outermost first). */
export function stackAt(trace: TraceIndex, t: number): number[] {
  const out: number[] = []
  for (let d = 0; d <= trace.maxDepth; d++) {
    const row = trace.byDepth[d]
    const k = firstEndingAfter(trace, row, t)
    if (k >= row.length) break
    const i = row[k]
    if (trace.start[i] > t) break
    out.push(i)
  }
  // Keep only a consistent chain (each frame the parent of the next).
  for (let j = 1; j < out.length; j++) {
    if (trace.parent[out[j]] !== out[j - 1]) return out.slice(0, j)
  }
  return out
}

/** Next (dir = 1) or previous (dir = -1) occurrence of a function relative to time `t`. */
export function stepOccurrence(trace: TraceIndex, fn: number, t: number, dir: 1 | -1): number | null {
  const list = trace.byFn[fn]
  if (!list || list.length === 0) return null
  let lo = 0
  let hi = list.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (trace.start[list[mid]] <= t) lo = mid + 1
    else hi = mid
  }
  // lo = first occurrence starting after t
  if (dir === 1) return lo < list.length ? list[lo] : null
  // previous: the last one starting strictly before t
  let k = lo - 1
  while (k >= 0 && trace.start[list[k]] >= t) k--
  return k >= 0 ? list[k] : null
}

/** Position (1-based) of an invocation among its function's occurrences. */
export function occurrenceNumber(trace: TraceIndex, inv: number): number {
  const list = trace.byFn[trace.fn[inv]]
  let lo = 0
  let hi = list.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (list[mid] < inv) lo = mid + 1
    else hi = mid
  }
  return lo + 1
}

/** Number of segments started at or before `t` (the replay progress of a lane). */
export function segmentsStartedBy(trace: TraceIndex, t: number): number {
  let lo = 0
  let hi = trace.n
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (trace.start[mid] <= t) lo = mid + 1
    else hi = mid
  }
  return lo
}

/** A "nice" ruler step (1, 2 or 5 × 10^k) so that `span` holds about `ticks` steps. */
export function rulerStep(span: number, ticks: number): number {
  const raw = Math.max(span / Math.max(ticks, 1), 1e-9)
  const pow = 10 ** Math.floor(Math.log10(raw))
  const m = raw / pow
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * pow
}

/**
 * The first recorded call of `fn` whose direct caller is `caller` (a function id), else the
 * first call of `fn`. Undefined when `fn` was not recorded.
 */
export function firstOccurrenceFrom(trace: TraceIndex, fn: string, caller: string | null): number | undefined {
  const idx = trace.fnById.get(fn)
  if (idx === undefined) return undefined
  const calls = trace.byFn[idx]
  const callerIdx = caller === null ? undefined : trace.fnById.get(caller)
  if (callerIdx !== undefined) {
    for (const inv of calls) {
      const parent = trace.parent[inv]
      if (parent >= 0 && trace.fn[parent] === callerIdx) return inv
    }
  }
  return calls.length ? calls[0] : undefined
}

import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { parseComparison, type Comparison } from './comparison'
import { buildGraph, callersOf, DEFAULT_GRAPH_OPTIONS } from './graph'
import { indexTrace, parseTrace, type TraceIndex } from './trace'
import { hitTest, rowItems, rulerStep, segmentsStartedBy, stackAt, stepOccurrence } from './timeline'

const repo = join(__dirname, '..', '..', '..')
const art = (s: string, f: string) => readFileSync(join(repo, 'examples', 'artifacts', s, f), 'utf-8')

/** A synthetic trace of `n` sibling calls under one root, for structural checks only. */
function synthetic(n: number, dur = 10): TraceIndex {
  const invocations = [{ id: 0, fn: 0, parent: null, depth: 0, start_ns: 0, duration_ns: n * dur + 10, status: 'return', entry: 'call' }]
  for (let i = 1; i <= n; i++) {
    invocations.push({ id: i, fn: 1, parent: 0 as never, depth: 1, start_ns: (i - 1) * dur, duration_ns: dur - 1, status: 'return', entry: 'call' })
  }
  return indexTrace({
    format: 'deltaframe.trace',
    schema_version: 1,
    run: { script: 'main.py', python: { version: '3.14' } },
    status: { outcome: 'completed', exit_code: 0, wall_duration_ns: n * dur + 10 },
    completeness: { complete: true, truncated: false, max_invocations: n + 1, recorded_invocations: n + 1, dropped_invocations: 0, stack_mismatches: 0, unclosed_invocations: 0 },
    functions: [
      { id: 'main.py:<module>', path: 'main.py', qualname: '<module>', first_line: 1 },
      { id: 'main.py:f', path: 'main.py', qualname: 'f', first_line: 2 },
    ],
    invocations,
    aggregates: {
      totals: { calls: n + 1, functions: 2, edges: 2, max_depth: 1, exceptions: 0 },
      functions: {
        'main.py:<module>': { calls: 1, resumes: 0, inclusive_ns: 1, self_ns: 1, max_depth: 0, exceptions: {} },
        'main.py:f': { calls: n, resumes: 0, inclusive_ns: 1, self_ns: 1, max_depth: 1, exceptions: {} },
      },
      edges: [
        { caller: null, callee: 'main.py:<module>', calls: 1 },
        { caller: 'main.py:<module>', callee: 'main.py:f', calls: n },
      ],
    },
  })
}

describe('timeline geometry', () => {
  it('merges sub-pixel segments into bounded draw items with exact counts', () => {
    const t = synthetic(100_000)
    const items = rowItems(t, 1, 0, t.endNs, t.endNs / 1000) // ~1000 px wide
    expect(items.length).toBeLessThanOrEqual(1001)
    expect(items.reduce((n, it) => n + it.count, 0)).toBe(100_000)
    expect(items.every((it) => it.fn === 1)).toBe(true)
  })

  it('keeps segments wider than a pixel separate', () => {
    const t = synthetic(10, 1000)
    const items = rowItems(t, 1, 0, t.endNs, 1)
    expect(items.map((i) => i.count)).toEqual(Array(10).fill(1))
  })

  it('hit-tests and steps through occurrences by binary search', () => {
    const t = synthetic(1000)
    expect(hitTest(t, 1, 55, 0)).toEqual([6])
    expect(stepOccurrence(t, 1, 55, 1)).toBe(7)
    expect(stepOccurrence(t, 1, 55, -1)).toBe(6)
    expect(stepOccurrence(t, 1, 1e9, 1)).toBeNull()
    expect(segmentsStartedBy(t, 55)).toBe(7)
    expect(stackAt(t, 55)).toEqual([0, 6])
  })

  it('reconstructs the real call stack inside the orders N+1 loop', () => {
    const t = parseTrace(art('orders', 'modified.trace-v1.json'))
    const q = t.fnById.get('db.py:run_query')!
    const last = t.byFn[q][80]
    const names = stackAt(t, t.start[last] + 1).map((i) => t.functions[t.fn[i]].id)
    expect(names.slice(-3)).toEqual(['report.py:build_report', 'report.py:load_customer', 'db.py:run_query'])
  })

  it('picks readable ruler steps', () => {
    expect(rulerStep(10_000_000, 10)).toBe(1_000_000)
    expect(rulerStep(23_000, 5)).toBe(5_000)
  })
})

describe('call graph', () => {
  const cmp: Comparison = parseComparison(art('orders', 'comparison.json'))

  it('shows the whole small graph with the regression marked', () => {
    const g = buildGraph(cmp, DEFAULT_GRAPH_OPTIONS)
    expect(g.mode).toBe('full')
    expect(g.hidden).toEqual({ nodes: 0, edges: 0 })
    const q = g.nodes.find((n) => n.id === 'db.py:run_query')!
    expect(q.tone).toBe('regression')
    expect(q.worst).toBe('high')
  })

  it('bounds large graphs to a neighborhood and counts what is hidden', () => {
    const g = buildGraph(cmp, { ...DEFAULT_GRAPH_OPTIONS, focus: 'db.py:run_query', hops: 1, maxNodes: 3, fullUpTo: 2 })
    expect(g.mode).toBe('neighborhood')
    expect(g.nodes.length).toBeLessThanOrEqual(3)
    expect(g.nodes.find((n) => n.focus)!.id).toBe('db.py:run_query')
    expect(g.hidden.nodes).toBe(g.total.nodes - g.nodes.length)
    expect(g.hidden.edges).toBe(g.total.edges - g.edges.length)
  })

  it('lists the real callers of the regressed function', () => {
    const callers = callersOf(cmp, 'db.py:run_query')
    expect(callers[0]).toMatchObject({ caller: 'report.py:load_customer', baseline: 0, modified: 80 })
  })

  it('marks recursion and keeps disconnected functions', () => {
    const data = structuredClone(cmp) as Comparison
    data.edges.push({ caller: 'db.py:run_query', callee: 'db.py:run_query', baseline_calls: 1, modified_calls: 1, status: 'common' })
    data.functions.push({ function: 'lonely.py:f', status: 'added', baseline: null, modified: data.functions[0].baseline, location: null })
    const g = buildGraph(data, { ...DEFAULT_GRAPH_OPTIONS, fullUpTo: 100 })
    expect(g.nodes.find((n) => n.id === 'db.py:run_query')!.recursive).toBe(true)
    expect(g.nodes.find((n) => n.id === 'lonely.py:f')!.unreachable).toBe(true)
  })
})

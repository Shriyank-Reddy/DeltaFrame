import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { ComparisonError, buildGraph, parseComparison } from './comparison'

// Real artifact produced by scripts/generate_demo_artifacts.py.
const ordersText = readFileSync(
  join(__dirname, '..', '..', 'examples', 'artifacts', 'orders', 'comparison.json'),
  'utf-8',
)

describe('parseComparison', () => {
  it('accepts a real comparison artifact', () => {
    const cmp = parseComparison(ordersText)
    expect(cmp.summary.worst_regression_severity).toBe('high')
    expect(cmp.findings[0].function).toBe('db.py:run_query')
  })
  it('rejects invalid JSON', () => {
    expect(() => parseComparison('{')).toThrow(ComparisonError)
  })
  it('explains that a single trace is not a comparison', () => {
    expect(() => parseComparison('{"format":"deltaframe.trace","schema_version":1}')).toThrow(/single trace/)
  })
  it('rejects unsupported schema versions', () => {
    expect(() => parseComparison('{"format":"deltaframe.comparison","schema_version":9}')).toThrow(/schema_version 9/)
  })
  it('rejects edges that reference unknown functions', () => {
    const data = JSON.parse(ordersText)
    data.edges.push({ caller: null, callee: 'ghost.py:f', baseline_calls: 0, modified_calls: 1, status: 'added' })
    expect(() => parseComparison(JSON.stringify(data))).toThrow(/unknown function/)
  })
})

describe('buildGraph', () => {
  const cmp = parseComparison(ordersText)
  it('marks the regressed function red in the comparison view', () => {
    const { nodes } = buildGraph(cmp, 'comparison')
    const q = nodes.find((n) => n.id === 'db.py:run_query')!
    expect(q.tone).toBe('regression')
    expect(q.worst).toBe('high')
    expect(nodes.find((n) => n.id === 'main.py:<module>')!.depth).toBe(0)
  })
  it('shows only functions that ran in each side', () => {
    const base = buildGraph(cmp, 'baseline').nodes.map((n) => n.id)
    const mod = buildGraph(cmp, 'modified').nodes.map((n) => n.id)
    expect(base).toContain('report.py:load_customers')
    expect(base).not.toContain('report.py:load_customer')
    expect(mod).toContain('report.py:load_customer')
    expect(mod).not.toContain('report.py:load_customers')
  })
  it('labels changed edges with both call counts', () => {
    const { edges } = buildGraph(cmp, 'comparison')
    const e = edges.find((x) => x.id === 'report.py:load_customer->db.py:run_query')!
    expect(e).toMatchObject({ baseline: 0, modified: 80, status: 'added' })
  })
  it('is deterministic', () => {
    expect(buildGraph(cmp, 'comparison')).toEqual(buildGraph(cmp, 'comparison'))
  })
})

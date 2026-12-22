import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { leadFinding, parseComparison } from './comparison'
import { causeOf } from './graph'
import { buildSession, checkSelection, compareCommand, LinkError } from './link'
import { comparisonMarkdown, mdText } from './markdown'
import { firstOccurrenceFrom } from './timeline'
import { parseTrace } from './trace'
import { ParseError } from './validate'

const repo = join(__dirname, '..', '..', '..')
const read = (...p: string[]) => readFileSync(join(repo, ...p), 'utf-8')
const art = (scenario: string, file: string) => read('examples', 'artifacts', scenario, file)
const file = (scenario: string, name: string) => ({ name: `${scenario}-${name}`, text: art(scenario, name) })
const CMP = 'comparison.json'
const BASE = 'baseline.trace-v1.json'
const MOD = 'modified.trace-v1.json'

describe('parseComparison', () => {
  it('accepts the generated demo artifacts with their real evidence', () => {
    const orders = parseComparison(art('orders', CMP))
    const lead = leadFinding(orders, 'db.py:run_query')!
    expect(lead.function).toBe('db.py:run_query')
    expect(lead.evidence).toMatchObject({ baseline_calls: 2, modified_calls: 81, additional_calls: 79, ratio: 40.5 })
    expect(orders.summary.verdict).toBe('regression')
    const inv = parseComparison(art('inventory', CMP))
    expect(inv.summary.total_calls).toEqual({ baseline: 47, modified: 47 })
    expect(leadFinding(inv)!.kind).toBe('exception_introduced')
  })

  it('reads the optional repeat section and rejects a malformed one', () => {
    const base = JSON.parse(art('orders', CMP))
    expect(parseComparison(JSON.stringify(base)).repeat).toBeNull()
    const row = {
      function: 'db.py:run_query',
      runs: 3,
      baseline_median_ns: 100,
      baseline_iqr_ns: [90, 110],
      modified_median_ns: 400,
      modified_iqr_ns: [380, 420],
      paired_delta_median_ns: 300,
      paired_delta_iqr_ns: [290, 310],
      pairs_slower: 3,
      pairs_faster: 0,
    }
    const side = { stable: true, outcome_varies: false, varying_functions: 0, varying_edges: 0, functions: [] }
    const repeat = { runs: 3, warmups: 1, orders: ['AB', 'BA', 'AB'], variability: { baseline: side, modified: side }, timing: [row] }
    const parsed = parseComparison(JSON.stringify({ ...base, repeat })).repeat!
    expect(parsed.runs).toBe(3)
    expect(parsed.timing[0].paired_delta_median_ns).toBe(300)
    expect(parsed.variability.modified.stable).toBe(true)
    for (const bad of [
      { ...repeat, runs: 1 },
      { ...repeat, orders: ['AB', 'rm -rf'] },
      { ...repeat, timing: [{ ...row, baseline_iqr_ns: [1] }] },
      { ...repeat, variability: { baseline: side, modified: { stable: 'yes' } } },
      'yes',
    ]) {
      expect(() => parseComparison(JSON.stringify({ ...base, repeat: bad }))).toThrow(ParseError)
    }
  })

  it('accepts legacy v1 comparisons written before verdicts existed', () => {
    const legacy = parseComparison(read('tests', 'fixtures', 'legacy-v1', 'orders', CMP))
    expect(legacy.summary.verdict).toBe('regression')
    expect(legacy.findings.every((f) => f.inconclusive === false)).toBe(true)
  })

  it.each([
    ['empty input', '', /empty/],
    ['invalid JSON', '{', /not valid JSON/],
    ['a trace', '{"format":"deltaframe.trace","schema_version":1}', /single trace/],
    ['an unsupported version', '{"format":"deltaframe.comparison","schema_version":9}', /schema_version 9/],
    ['an array', '[]', /JSON object/],
  ])('rejects %s', (_label, text, pattern) => {
    expect(() => parseComparison(text)).toThrow(pattern)
  })

  const mutate = (fn: (d: Record<string, any>) => void) => {
    const d = JSON.parse(art('orders', CMP))
    fn(d)
    return JSON.stringify(d)
  }

  it.each([
    ['non-finite numbers', (d: any) => (d.summary.total_calls.baseline = Infinity), /total_calls/],
    ['a string count', (d: any) => (d.baseline.totals.calls = '16'), /totals\.calls/],
    ['an unknown severity', (d: any) => (d.findings[0].severity = 'catastrophic'), /severity/],
    ['a list as severity', (d: any) => (d.findings[0].severity = ['high']), /severity/],
    ['duplicate function rows', (d: any) => d.functions.push(d.functions[0]), /duplicated/],
    ['duplicate edges', (d: any) => d.edges.push(d.edges[0]), /duplicates/],
    ['unknown edge callee', (d: any) => d.edges.push({ ...d.edges[0], callee: 'ghost.py:f' }), /unknown function/],
    ['finding for an unknown function', (d: any) => (d.findings[0].function = 'ghost.py:f'), /unknown function/],
    ['deeply nested evidence', (d: any) => (d.findings[0].evidence = { a: { b: { c: { d: { e: 1 } } } } }), /evidence/],
    ['status contradicting the data', (d: any) => (d.functions[0].status = 'added'), /status/],
    ['missing totals', (d: any) => delete d.modified.totals, /modified\.totals/],
    ['bad git commit', (d: any) => (d.baseline.git = { commit: '<script>' }), /git/],
  ])('rejects %s', (_label, fn, pattern) => {
    expect(() => parseComparison(mutate(fn))).toThrow(pattern)
  })

  it('keeps legitimate nulls emitted by Python', () => {
    const text = mutate((d) => {
      d.baseline.label = null
      d.baseline.git = null
      d.baseline.exception_type = null
      d.findings.push({ ...d.findings[0], id: 'x1', function: null, location: null, kind: 'outcome_changed' })
    })
    expect(parseComparison(text).findings.some((f) => f.function === null)).toBe(true)
  })

  it('rejects oversized input before parsing', () => {
    expect(() => parseComparison(' '.repeat(50 * 1024 * 1024 + 1))).toThrow(ParseError)
  })
})

describe('parseTrace and shared fixtures', () => {
  const cases = JSON.parse(read('tests', 'fixtures', 'shared', 'cases.json')).cases as {
    file: string
    valid: boolean
  }[]
  it.each(cases)('$file is valid: $valid (same verdict as the Python loader)', ({ file: name, valid }) => {
    const text = read('tests', 'fixtures', 'shared', name)
    if (valid) expect(parseTrace(text).n).toBeGreaterThan(0)
    else expect(() => parseTrace(text)).toThrow(ParseError)
  })

  it('indexes a real trace consistently with its aggregates', () => {
    const t = parseTrace(art('orders', MOD))
    const q = t.fnById.get('db.py:run_query')!
    expect(t.aggregates[q].calls).toBe(81)
    expect(t.byFn[q].length).toBe(81) // complete timeline: one segment per call (no resumes)
    expect(t.byDepth.reduce((n, r) => n + r.length, 0)).toBe(t.n)
    for (let i = 1; i < t.n; i++) expect(t.start[i]).toBeGreaterThanOrEqual(t.start[i - 1])
  })
})

describe('buildSession', () => {
  it('links a comparison with its traces in any order', () => {
    for (const order of [
      [file('orders', CMP), file('orders', BASE), file('orders', MOD)],
      [file('orders', MOD), file('orders', CMP), file('orders', BASE)],
    ]) {
      const s = buildSession(order)
      expect(s.kind).toBe('linked')
      expect(s.baseline!.meta.label).toBe('baseline')
      expect(s.modified!.meta.label).toBe('modified')
    }
  })

  it('refuses traces from another comparison instead of attaching them', () => {
    expect(() => buildSession([file('orders', CMP), file('pricing', BASE), file('pricing', MOD)])).toThrow(
      /do not include/,
    )
  })

  it('refuses a comparison with only one trace, and the same trace twice', () => {
    expect(() => buildSession([file('orders', CMP), file('orders', BASE)])).toThrow(/Only one recording/)
    expect(() => buildSession([file('orders', CMP), file('orders', BASE), file('orders', BASE)])).toThrow(LinkError)
  })

  it('refuses a trace whose summary disagrees with the comparison', () => {
    const tampered = JSON.parse(art('orders', CMP))
    tampered.modified.totals.calls = 999
    expect(() =>
      buildSession([{ name: 'c.json', text: JSON.stringify(tampered) }, file('orders', BASE), file('orders', MOD)]),
    ).toThrow(/does not match this comparison/)
  })

  it('opens two traces side by side, ordered by label, with the CLI command for findings', () => {
    const s = buildSession([file('orders', MOD), file('orders', BASE)])
    expect(s.kind).toBe('pair')
    expect(s.baseline!.meta.label).toBe('baseline')
    expect(s.comparison).toBeNull()
    expect(compareCommand(s.files)).toBe(
      'deltaframe compare orders-baseline.trace-v1.json orders-modified.trace-v1.json --out comparison.json --markdown report.md',
    )
  })

  it('opens single traces and comparison-only files', () => {
    expect(buildSession([file('inventory', BASE)]).kind).toBe('single')
    expect(buildSession([file('inventory', CMP)]).kind).toBe('comparison')
  })

  it('handles a self-comparison explicitly', () => {
    const t = JSON.parse(art('orders', BASE))
    const self = JSON.parse(art('orders', CMP))
    self.modified = { ...self.baseline }
    self.summary.same_recording = true
    const text = JSON.stringify(t)
    const s = buildSession([
      { name: 'c.json', text: JSON.stringify(self) },
      { name: 'a.json', text },
      { name: 'b.json', text },
    ])
    expect(s.sameRecording).toBe(true)
  })
})

describe('markdown export', () => {
  it('escapes markup, links and mentions', () => {
    const out = mdText('<img src=x> [a](https://e.example) @team | **x**')
    expect(out).not.toContain('<img')
    expect(out).not.toContain('https://')
    expect(out).not.toContain('@team')
    expect(out).not.toMatch(/(^|[^\\])\|/)
  })

  it('reports the same findings table as the CLI for the demo', () => {
    const cmp = parseComparison(art('orders', CMP))
    const ours = comparisonMarkdown(cmp).split('\n').filter((l) => l.startsWith('| high'))
    const cli = art('orders', 'comparison.md').split('\n').filter((l) => l.startsWith('| high'))
    expect(ours).toEqual(cli)
  })
})

describe('advisory call-volume findings', () => {
  // A real comparison of two recorded revisions of DeltaFrame's own validator.
  const refactor = () => read('tests', 'fixtures', 'validator-refactor', CMP)

  it('reads the advisory flag and summary counts', () => {
    const cmp = parseComparison(refactor())
    const adv = cmp.findings.filter((f) => f.advisory)
    expect(adv.map((f) => f.kind).sort()).toEqual([
      'excessive_new_function_calls',
      'excessive_new_function_calls',
      'total_calls_increased',
    ])
    expect(cmp.summary.advisory_findings).toBe(3)
    expect(cmp.summary.worst_advisory_severity).toBe('low')
    const total = adv.find((f) => f.kind === 'total_calls_increased')!
    expect(total.evidence).toMatchObject({ baseline_calls: 7990, modified_calls: 14056, additional_calls: 6066 })
    expect(cmp.findings.filter((f) => !f.advisory).every((f) => f.advisory === false)).toBe(true)
  })

  it('leads with a gating regression before an advisory one', () => {
    const cmp = parseComparison(refactor())
    expect(leadFinding(cmp)!.advisory).toBe(false)
    // Without gating regressions, the advisory finding leads (and is labelled as such).
    const data = JSON.parse(refactor())
    data.findings = data.findings.filter((f: { direction: string; advisory?: boolean }) =>
      f.direction !== 'regression' || f.advisory,
    )
    const onlyAdvisory = parseComparison(JSON.stringify(data))
    expect(leadFinding(onlyAdvisory)!.advisory).toBe(true)
  })

  it('rejects a non-boolean advisory flag', () => {
    const data = JSON.parse(refactor())
    data.findings[0].advisory = 'yes'
    expect(() => parseComparison(JSON.stringify(data))).toThrow(/advisory must be a boolean/)
  })

  it('exports readable evidence and marks advisory rows', () => {
    const md = comparisonMarkdown(parseComparison(refactor()))
    expect(md).not.toContain('[object Object]')
    expect(md).toContain('advisory finding\\(s\\), worst low')
    const rows = md.split('\n').filter((l) => l.startsWith('| low'))
    const firstAdvisory = rows.findIndex((l) => l.startsWith('| low (advisory)'))
    expect(firstAdvisory).toBeGreaterThan(0)
    expect(rows.slice(firstAdvisory).every((l) => l.startsWith('| low (advisory)'))).toBe(true)
    expect(md).toMatch(/top contributors: dfcore\/schema\\\.py:\\_is\\_count \\\+2942/)
  })
})

describe('JSON nesting limit', () => {
  it('matches the Python loader: 64 levels, brackets in strings ignored', async () => {
    const { jsonDepth, MAX_JSON_DEPTH, parseJsonText } = await import('./validate')
    expect(MAX_JSON_DEPTH).toBe(64)
    expect(jsonDepth('{"a": "]]]}}}", "b": [[1]]}')).toBe(3)
    expect(jsonDepth(String.raw`["\"[[[", [[]]]`)).toBe(3)
    expect(jsonDepth(String.raw`["\\", [[]]]`)).toBe(3)
    const ok = '['.repeat(64) + ']'.repeat(64)
    expect(() => parseJsonText(ok, 'file')).not.toThrow()
    const deep = '['.repeat(100_000) + ']'.repeat(100_000)
    expect(() => parseJsonText(deep, 'file')).toThrow(/100000 levels deep; at most 64/)
    for (const s of ['orders', 'pricing', 'inventory']) expect(jsonDepth(art(s, CMP))).toBe(5)
  })
})

describe('Orders cause and replay start', () => {
  it('names the caller edge that grew, apart from the total', () => {
    const cause = causeOf(parseComparison(art('orders', CMP)), 'db.py:run_query')!
    expect(cause).toMatchObject({
      caller: 'report.py:load_customer',
      edgeCalls: 80,
      callerCalls: 80,
      perCallerCall: 1,
      totalCalls: 81,
      others: [{ caller: 'report.py:load_orders', calls: 1 }],
    })
    // No caller edge grew: no cause is claimed.
    expect(causeOf(parseComparison(art('inventory', CMP)), 'parsing.py:parse_quantity')).toBeNull()
  })

  it('starts the replay at the first call from that caller', () => {
    const t = parseTrace(art('orders', MOD))
    const inv = firstOccurrenceFrom(t, 'db.py:run_query', 'report.py:load_customer')!
    expect(t.functions[t.fn[t.parent[inv]]].id).toBe('report.py:load_customer')
    expect(t.byFn[t.fnById.get('db.py:run_query')!].indexOf(inv)).toBe(1)
    // Unknown caller or none: the first call.
    expect(firstOccurrenceFrom(t, 'db.py:run_query', null)).toBe(t.byFn[t.fnById.get('db.py:run_query')!][0])
    expect(firstOccurrenceFrom(t, 'nope.py:x', null)).toBeUndefined()
  })
})

describe('selection limits', () => {
  const MIB = 1024 * 1024
  const files = (...sizes: number[]) => sizes.map((mib, i) => ({ name: `${i}.json`, size: mib * MIB }))

  it('accepts normal selections, including files exactly at the limit', () => {
    expect(() => checkSelection(files(1, 50, 50))).not.toThrow()
    expect(() => checkSelection(files(50, 50), { size: 50 * MIB })).not.toThrow()
  })

  it('rejects one oversized file, an oversized batch and too many files', () => {
    expect(() => checkSelection([{ name: 'big.json', size: 50 * MIB + 1 }])).toThrow('big.json is larger than 50 MiB')
    expect(() => checkSelection(files(45, 45, 45, 45, 45))).toThrow('larger than 200 MiB together')
    expect(() => checkSelection(files(50, 50, 50), { size: 50 * MIB + 1 })).toThrow('larger than 200 MiB together')
    expect(() => checkSelection(files(1, 1, 1, 1))).toThrow('Choose 1 to 3 files')
    expect(() => checkSelection(files(1, 1, 1), { size: 1 })).toThrow('Choose 1 to 2 files')
  })
})

// Markdown export of a loaded comparison, mirroring `deltaframe compare --markdown`.
// Every value from the file is escaped so names cannot inject markup, links or mentions.
import type { Comparison, Finding } from './comparison'
import { evidenceValue } from './format'

// oxlint-disable-next-line no-control-regex -- matching control characters is the point
const UNSAFE = /[\u0000-\u001f\u007f-\u009f​-‏‪-‮⁠-⁩﻿]/g
const MD_SPECIAL = /([\\`*_{}[\]()#+\-.!|~>])/g

export function mdText(value: unknown, limit = 300): string {
  let text = String(value).replace(UNSAFE, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`)
  if (text.length > limit) text = `${text.slice(0, limit - 3)}...`
  text = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  text = text.replace(MD_SPECIAL, '\\$1')
  return text.replace(/@/g, '@⁠').replace(/:\/\//g, ':⁠//').replace(/www\./g, 'www⁠.')
}

const ms = (ns: number) => `${(ns / 1e6).toFixed(3)} ms`

function evidenceText(ev: Record<string, unknown>): string {
  return Object.entries(ev)
    .filter(([k]) => k !== 'relative_change')
    .map(([k, v]) => {
      const value = k.endsWith('_ns') && typeof v === 'number' ? ms(v) : evidenceValue(k, v)
      return `${k.replace(/_/g, ' ')}: ${value}`
    })
    .join('; ')
}

export function comparisonMarkdown(cmp: Comparison, limit = 25): string {
  const s = cmp.summary
  const b = cmp.baseline
  const m = cmp.modified
  const head =
    s.verdict === 'regression'
      ? `**Regression found: worst severity ${mdText(s.worst_regression_severity)}**`
      : s.verdict === 'inconclusive'
        ? '**Inconclusive: the recordings cannot support a clean result**'
        : s.advisory_findings > 0
          ? '**No gating regressions detected**'
          : '**No structural regressions detected**'
  const advisory =
    s.advisory_findings > 0
      ? [
          mdText(
            `${s.advisory_findings} advisory finding(s)${s.worst_advisory_severity ? `, worst ${s.worst_advisory_severity}` : ''}: call-volume heuristics that are shown but never used for the verdict or --fail-on`,
          ) + '.',
          '',
        ]
      : []
  const out = [
    '## DeltaFrame runtime comparison',
    '',
    head,
    '',
    ...advisory,
    '| | baseline | modified |',
    '|---|---|---|',
    `| outcome | ${mdText(b.outcome)} | ${mdText(m.outcome)} |`,
    `| function calls | ${s.total_calls.baseline} | ${s.total_calls.modified} |`,
    `| max call depth | ${s.max_depth.baseline} | ${s.max_depth.modified} |`,
    `| wall time (instrumented, ${cmp.repeat ? 'run 1' : '1 run'}) | ${ms(b.wall_duration_ns)} | ${ms(m.wall_duration_ns)} |`,
    '',
  ]
  for (const c of cmp.caveats) out.push(`> caveat: ${mdText(c, 600)}`, '>')
  if (cmp.caveats.length) out.pop()
  // Gating findings first, advisory after; otherwise the comparison's own order.
  const rows = cmp.findings
    .filter((f) => f.severity !== 'info')
    .sort((a, b) => Number(a.advisory) - Number(b.advisory))
  if (rows.length) {
    if (out[out.length - 1] !== '') out.push('')
    out.push('| severity | finding | location | evidence |', '|---|---|---|---|')
    for (const f of rows.slice(0, limit)) out.push(row(f))
    if (rows.length > limit) out.push('', `${rows.length - limit} more finding(s) in the comparison JSON.`)
  }
  const info = cmp.findings.length - rows.length
  if (info) out.push('', `${info} informational finding(s) (added/removed functions and call paths).`)
  out.push(
    '',
    `<sub>Exported by the DeltaFrame viewer from a comparison file. ${
      cmp.repeat
        ? 'Timing values are instrumented medians over paired runs, not benchmarks.'
        : 'Timing values come from single instrumented runs and are not benchmarks.'
    } Names come from the recorded code and may be sensitive.</sub>`,
  )
  return out.join('\n') + '\n'
}

function row(f: Finding): string {
  let title = mdText(f.title)
  if (f.confidence !== 'deterministic') title += ` (${mdText(f.confidence)})`
  if (f.inconclusive) title += ` (inconclusive: ${mdText(f.inconclusive_reasons.join(', '))})`
  const where = f.location ? mdText(`${f.location.path}:${f.location.line}`) : 'program'
  const sev = mdText(f.severity) + (f.advisory ? ' (advisory)' : '')
  return `| ${sev} | ${title} | ${where} | ${mdText(evidenceText(f.evidence), 400)} |`
}

# Comparison rules

`deltaframe compare` matches functions by id (`path:qualname`) and compares the two traces'
aggregates. It is deterministic: the same two traces always produce byte-identical
comparison JSON (findings are sorted by severity, kind and a stable id).

Each finding has:

- `kind`, `severity` (`critical` > `high` > `medium` > `low` > `info`), `direction`
  (`regression`, `improvement`, `neutral`);
- `confidence`: `deterministic` (structural facts), `unconfirmed` (single-run timing) or
  `heuristic` (rename guesses);
- `evidence`: the exact baseline and modified values the finding was computed from;
- `rule`: the rule text that produced the severity;
- `function` and `location` (path, first line) where applicable.

## Rules

| kind | condition | severity |
|---|---|---|
| `outcome_changed` | outcome or exit code differs | completed → not completed: **critical**; not completed → completed: info (improvement); other changes: high |
| `exception_introduced` | an exception type escapes a function that it never escaped in the baseline | **high** |
| `exception_count_increased` | an existing escaping exception type escapes more often | medium |
| `exception_resolved` / `_count_decreased` | fewer escapes | info (improvement) |
| `call_count_increased` | function in both runs, baseline calls > 0, modified calls > baseline | **high** if added ≥ 10 and ratio ≥ 5×; **medium** if added ≥ 3 and ratio ≥ 2×; otherwise low |
| `call_count_decreased` | fewer calls | info (improvement) |
| `max_depth_increased` | deepest call depth of a function grew | medium if by ≥ 10 frames, otherwise low |
| `function_added` / `function_removed` | function executed in only one run | info |
| `edge_added` / `edge_removed` | caller → callee relationship in only one run | info |
| `possible_rename` | a removed and an added function have the same short name in different files, or the same file, call count and callers | info, `heuristic` |
| `inclusive_time_increased` / `_decreased` | \|Δ\| ≥ 5 ms **and** \|relative\| ≥ 50% (configurable) | low (increase) / info (decrease), always `unconfirmed` |
| `excessive_new_function_calls` | a function absent from the baseline has ≥ 1,000 calls **and** ≥ 5% of all modified calls (configurable) | **advisory**, `heuristic`: low; medium at ≥ 10,000 calls and ≥ 10%; info when removed functions in the same file had ≥ 50% as many calls; not reported for a `possible_rename` target |
| `total_calls_increased` | the whole program makes ≥ 1,000 more calls **and** ≥ 10% more (configurable) | **advisory**, `heuristic`: low; medium at ≥ 10,000 more and ≥ 50% |

Notes:

- A function with zero baseline calls is reported as `function_added`, never as an infinite
  percentage increase.
- "Changed execution paths" are represented by edge additions/removals: the comparison works
  on the caller→callee graph, not on full call sequences.
- Severity thresholds are deliberately simple so a reviewer can check them by hand. They are
  starting points, not tuned values; tuning them needs real-world data.

Call-count increases also carry `ratio` (modified ÷ baseline, for example 40.5 for 2 → 81).

## Advisory call-volume findings

`call_count_increased` needs a baseline count, so many calls to a **new** function (an N+1
pattern introduced through a new helper) were only an informational `function_added`. Two
rules now report call volume, with the numbers needed to judge it:

- `excessive_new_function_calls`: calls, share of all modified calls, share of the total
  call growth, the callers (with each caller's own call count on both sides and the calls
  per caller call), and removed functions in the same file with their baseline calls.
  `pattern` is `replaces_removed_functions` when those removed functions account for at
  least half the calls (then severity is info), otherwise `new_work_or_extraction`.
- `total_calls_increased`: baseline and modified totals, added calls, ratio and relative
  change, calls in new functions vs calls added to existing ones, and the top five
  contributors with their share of the growth.

They are **advisory**: `"advisory": true`, confidence `heuristic`. They appear in reports
and the viewer, but are left out of `summary.verdict`, `worst_regression_severity` and
`--fail-on`; `summary.advisory_findings` and `worst_advisory_severity` count them. The
reason is that call counts cannot tell added per-item work from a helper extracted out of
existing code: both add one new function with one call per item. Renamed functions
(`possible_rename`) are not reported; removed code in the same file lowers the severity to
info. Like other function-level facts, they become inconclusive on unreliable traces
(`total_calls_increased` depends on every function) or when the counts vary between
repeated runs.

The thresholds come from the measured workloads ([usefulness.md](usefulness.md)): the three
examples add at most 413 calls and never reach the 1,000-call minimum; the large workload's
new `lookup` (14,770 calls, 16% of all calls) is medium; the validator refactor (+6,066
calls, +76%) gives three low findings; identical and repeated runs give none. Change them
with `--new-function-min-calls` and `--total-calls-min-added` (`compare` and
`compare-revisions`); the values used are recorded in `thresholds`. They will stay advisory
until they have been checked against real projects.

## Reliability, inconclusive findings and the verdict

Each side of a comparison carries `reliability`: whether its trace can support conclusions,
and if not, which issues apply and what they affect. A capped timeline is *not* an issue
(`timeline_truncated` only limits what the viewer can draw; aggregate counts are complete).

| issue code | cause | facts it makes unreliable |
|---|---|---|
| `foreign_threads` | project functions also ran on other threads (not recorded) | counts, call paths, depth, exceptions and timing of the listed functions (all functions for older traces without the list) |
| `unpaired_events` | `stack_mismatches` or `unclosed_invocations` | call paths, depth, escaping exceptions, timing (call counts stay exact: every start is counted) |
| `function_limit` | `untracked_functions` > 0 | every function-level fact |
| `edge_limit` | `dropped_edge_calls` > 0 | call paths |
| `unspecified` | `complete` is false for a reason this version does not know | every function-level fact |

A finding whose facts are affected gets `inconclusive: true` and `inconclusive_reasons`.
Its evidence, severity and rule are kept so a reviewer can still read it, but:

- `summary.worst_regression_severity` is computed from **conclusive** regressions only, so
  inconclusive findings never trip `--fail-on`. `worst_inconclusive_severity` reports them.
- `summary.verdict` is `regression` (a conclusive regression exists), `inconclusive` (none,
  but some evidence is unreliable) or `no_regression`. An unreliable comparison is never
  reported as clean.
- `outcome_changed` is never inconclusive: the process outcome is independent evidence.

Gating (exit codes of `deltaframe compare`):

| situation | default | `--fail-on SEV` | `--fail-on SEV --fail-on-inconclusive` |
|---|---|---|---|
| conclusive regression ≥ SEV | 0 | **4** | **4** |
| only inconclusive regressions, or unreliable traces | 0 | 0 | **5** |
| clean | 0 | 0 | 0 |

## Caveats attached to a comparison

The `caveats` list explains when a comparison is weaker than usual: a truncated timeline,
unreliable traces (with the issue and what it affects), both sides being the same recording
(`summary.same_recording`), different Python versions (timing not comparable), different
entry scripts, or skipped rename detection (more than 250,000 removed × added pairs).

## Why timing is capped at `low`

Timings come from one instrumented run per side. The recorder adds roughly 4 µs per call
(see [benchmarks.md](benchmarks.md)), so functions with many tiny calls are inflated more
than functions with few long calls, and import or cache warm-up effects can dominate small
programs. A timing finding is a prompt to benchmark, not a confirmed regression.

## Repeated runs

`deltaframe compare-revisions --repeat N [--warmup W]` records each revision N times
(2 to 50), after W discarded warm-up pairs (0 to 10). Pairs are recorded back to back in
alternating order (baseline then modified, then modified then baseline, ...) so that drift
such as warming caches affects both sides equally. The comparison document gains a
`repeat` section and two rules change:

**Structural variability.** For each revision, DeltaFrame checks whether call counts, call
paths, escaping exceptions or the outcome differ between its runs. A structural finding
whose functions varied on either side is kept but marked inconclusive with the reason
`varies_between_runs` (an `outcome_changed` finding when the outcome varied). Structural
findings themselves still come from the first pair; with a deterministic program, repeats
change nothing about them.

**Paired timing.** For every function present on both sides, `repeat.timing` lists the
median and interquartile range of inclusive time per side and of the paired deltas
(modified run *i* minus baseline run *i*), and how many pairs were slower or faster
(the 100 largest median deltas are listed). The single-run timing rule is replaced by:

| finding | severity | rule |
|---|---|---|
| `inclusive_time_increased` | low | median paired delta ≥ the absolute threshold and ≥ the relative threshold of the baseline median, and the modified run was slower in **every** pair |
| `inclusive_time_decreased` | info | the same, faster in every pair |

These findings have confidence `repeated`. Quartiles use the inclusive method, which is
exact for small samples. Timings are still instrumented (every call pays the recorder's
overhead), so repeated timing findings remain capped at `low` and never trip
`--fail-on high` or `medium`.

## CI usage

```bash
deltaframe compare base.json head.json --markdown report.md --fail-on high
```

exits with code 4 when a conclusive regression of severity `high` or `critical` is found.
Add `--fail-on-inconclusive` to also fail (code 5) when a recording is too unreliable to
confirm the absence of regressions.

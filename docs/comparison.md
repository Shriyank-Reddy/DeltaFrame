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

Notes:

- A function with zero baseline calls is reported as `function_added`, never as an infinite
  percentage increase.
- "Changed execution paths" are represented by edge additions/removals: the comparison works
  on the caller→callee graph, not on full call sequences.
- Severity thresholds are deliberately simple so a reviewer can check them by hand. They are
  starting points, not tuned values; tuning them needs real-world data.

## Caveats attached to a comparison

The `caveats` list explains when a comparison is weaker than usual: a truncated timeline,
unpaired events, ignored threads, different Python versions (timing not comparable),
different entry scripts, or skipped rename detection (more than 250,000 removed × added
pairs).

## Why timing is capped at `low`

Timings come from one instrumented run per side. The recorder adds roughly 4 µs per call
(see [benchmarks.md](benchmarks.md)), so functions with many tiny calls are inflated more
than functions with few long calls, and import or cache warm-up effects can dominate small
programs. A timing finding is a prompt to benchmark, not a confirmed regression.

## CI usage

```bash
deltaframe compare base.json head.json --markdown report.md --fail-on high
```

exits with code 4 when any regression of severity `high` or `critical` is found.

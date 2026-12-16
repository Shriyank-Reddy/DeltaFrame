# Architecture

DeltaFrame is a small Python package with no runtime dependencies. Data flows one way:

```
target script ──run under──▶ Recorder ──build──▶ trace (JSON, schema v1)
                                                     │ validate on load
baseline trace + modified trace ──▶ compare_traces ──▶ comparison (JSON)
                                                     └──▶ text / Markdown reports
```

| module | responsibility |
|---|---|
| `recorder.py` | `sys.monitoring` callbacks; scope filtering; invocation timeline; live aggregates |
| `runner.py` | runs a script as `__main__`, captures its outcome, restores interpreter state, collects run metadata |
| `schema.py` | builds the v1 trace document; validates untrusted traces; size-limited loading; atomic writes |
| `comparison.py` | deterministic diff of two validated traces into evidence-backed findings |
| `reporting.py` | terminal and Markdown rendering |
| `cli.py` | argparse CLI, exit codes, error handling |

The brief suggested a deeper package layout (`recorder/`, `graph/`, `comparison/`, ...).
At the current size (about 1,500 lines) one module per responsibility is easier to read and
review; modules can become packages when one of them outgrows a single file.

## Design decisions

### ADR-1: `sys.monitoring` instead of `sys.setprofile`, so Python 3.12+ only

`sys.setprofile` reports a frame that exits because of an exception as an ordinary
`return` event with value `None`, which cannot be told apart from a real `return None`.
`sys.monitoring` (PEP 669) reports `PY_UNWIND`, so exception exits are observed directly.
It also lets the recorder return `DISABLE` for out-of-scope code locations (the standard
library stops generating events after the first one), and it uses a tool id, so it coexists
with debuggers and coverage tools instead of replacing their hook.

Cost: Python 3.11 is not supported. 3.12 was released in October 2023.

### ADR-2: Function identity is `relative/path.py:qualname`

Identity must match across two checkouts in different directories and across edits that
shift line numbers. The id is the POSIX path relative to `--root` plus `co_qualname`
(e.g. `pkg/shapes.py:Square.area.<locals>.mul`). Line numbers are stored but are not part
of the id.

Ambiguity: when one run executes several distinct code objects with the same path and
qualname (several lambdas in one scope, a function redefined at module level, conditional
definitions), they get `@1`, `@2`, ... suffixes in source-line order and `"ambiguous": true`.
This numbering only considers code objects that executed, so it can shift between runs;
the comparison treats suffixed ids as ordinary ids. Renames and moves cannot be identified
reliably from identity; the comparison reports *candidate* renames with
`confidence: "heuristic"` (see [comparison.md](comparison.md)).

### ADR-3: Record only code under the root

Recording the standard library and site-packages would make traces large, slow, and
dependent on library versions that are not part of the change under review. Calls into
excluded code are not recorded; their time is part of the calling project function's
self time. If excluded code calls back into project code (for example a callback passed to
`sorted` or a framework), the callback's parent is the nearest *recorded* frame.

### ADR-4: Aggregates are always complete; the timeline is bounded

The recorder maintains per-function aggregates and per-edge call counts for the whole run.
Individual invocation records stop at `--max-invocations` (default 250,000). When the cap is
hit, the trace says so (`completeness.truncated = true`, `dropped_invocations = N`) and the
validator rejects any trace that is truncated but claims to be complete. Comparison uses the
aggregates, so a truncated trace still compares correctly; it carries a caveat.

### ADR-5: Recursion-safe inclusive time

Inclusive time is added only when the outermost activation of a function returns (the same
convention as cProfile's cumulative time), so recursive functions are not double counted.
Self time is duration minus the durations of recorded direct children.

### ADR-6: In-process execution with explicit restoration

The target runs in the recorder's process via `runpy.run_path(..., run_name="__main__")`.
This keeps the measured program identical to `python script.py`. Everything the run touches
is restored in `finally` blocks: monitoring callbacks and events are cleared and the tool id
is freed (`restart_events()` re-enables any per-location `DISABLE`), and `sys.argv`,
`sys.path`, the working directory and modules imported from the root are restored. Tests
verify this after successful and failing targets; a pytest fixture checks that no test leaks
a tool id.

### ADR-7: Hand-written validation, no JSON Schema dependency

The validator checks structure and semantics that JSON Schema cannot express (parents must
precede children, child intervals must lie inside parent intervals, aggregate call counts
must equal the timeline's call count when the timeline is complete, edge totals must match).
Keeping it in Python avoids a runtime dependency and gives precise error messages.

### ADR-8: Timing is never the primary signal

Single instrumented runs are noisy and biased by the recorder's own overhead. Structural
facts are deterministic for deterministic programs. The comparison therefore caps timing
findings at `low` and marks them `unconfirmed`; benchmarks are a separate tool
(`benchmarks/run_benchmarks.py`) with repeated, interleaved runs.

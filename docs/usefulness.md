# Usefulness validation

What DeltaFrame told us on changes where the right answer is known, and where it fell short.
All numbers below were produced on 2026-12-16 (Windows 11, CPython 3.14.7) by the commands
shown; nothing was edited by hand.

## 1. Planted regressions (examples/)

| scenario | change | what DeltaFrame reports |
|---|---|---|
| orders | one SQLite query per order (N+1) | `db.py:run_query` 2 → 81 calls (+79, 40.5×), high; new caller edge `report.py:load_customer → db.py:run_query` 0 → 80 |
| pricing | parsed-rules cache dropped | `rules.py:parse_rules` 1 → 60 and `rules.py:parse_rule` 6 → 360, high |
| inventory | parser now raises and is caught | `ValueError` escapes `parsing.py:parse_quantity` 0 → 6 times, high, while total calls stay 47 → 47 and the program still completes |

In every case the example's printed output is identical before and after (checked byte for
byte by `scripts/generate_demo_artifacts.py`), so a test that compares output would pass.
CI asserts these exact values with `scripts/check_evidence.py` on recordings made by the
installed wheel.

## 2. No structural noise across repeated runs

`compare-revisions --repeat 3 --warmup 1` (orders) and `--repeat 4 --warmup 1` (pricing)
found call counts, call paths and exceptions identical in every run of each revision. Timing
differences in these small programs (about 1.5 ms) stayed under the 5 ms threshold and
produced no timing finding.

## 3. A real refactor: DeltaFrame's own validator rewrite

The Gate 1 commit (`99f67d5`) rewrote trace validation. To see what DeltaFrame reports on
a change nobody planted, its core at `7227201` and at `99f67d5` was copied into a disposable
repository (as `dfcore`, so it cannot collide with the recorder), with a fixed probe that
validates and compares the example traces:

```bash
python benchmarks/usefulness/make_refactor_repo.py /tmp/df-refactor
deltaframe compare-revisions HEAD~1 HEAD --repo /tmp/df-refactor --script probe.py \
    --repeat 3 --warmup 1 --markdown report.md
```

Report: [`benchmarks/results/2026-12-16-usefulness-refactor.md`](../benchmarks/results/2026-12-16-usefulness-refactor.md).

What it showed:

- **Structure.** Total calls 7,990 → 14,056; 22 functions added (`_is_count` called 2,942
  times, `_in` 2,454 times), 1 removed; 36 new call paths; depth +1 in two helpers. Stable in
  all three runs of each revision.
- **Timing.** `validate_trace` median 33.4 → 63.7 ms, slower in 3 of 3 paired runs (low,
  `repeated`). The plain probe without the recorder measured **41.6 → 56.2 ms (+35%)**
  over 8 interleaved runs, so the slowdown is real, but the instrumented +90% overstates it:
  the recorder charges about 4 µs per call and the new code makes ~6,000 more calls. This is
  why timing findings stay capped at `low`.
- **Verdict.** "regression found, worst severity low". That is a fair summary of the
  change (a stricter validator that costs time), and `--fail-on medium` would not block it.

## 4. Gap found, now reported as advisory: many calls in *new* functions

A new function used to be reported only as `function_added` (info) however often it ran, and
total call growth was not a finding. In the refactor above, 6,066 extra calls (+76%) were
only informational, and the large viewer workload (a new `lookup` called 14,770 times) got
"no structural regressions".

Two advisory rules now cover this (`excessive_new_function_calls`, `total_calls_increased`;
see [comparison.md](comparison.md#advisory-call-volume-findings)):

| scenario | result |
|---|---|
| large workload, new `lookup` (14,770 calls, 16% of all calls) | medium advisory for `lookup`, low advisory for +14,770 calls (+19%) |
| validator refactor (+6,066 calls, +76%) | low advisory for `_is_count` (2,942) and `_in` (2,454), low advisory for the total |
| helper extracted from a loop (3,000 rows) | low advisory only; no structural regression |
| renamed function | `possible_rename`, no advisory finding |
| orders, pricing, inventory | unchanged findings and severities, no advisory finding |
| identical runs | nothing |

They stay advisory: they never change the verdict or trip `--fail-on`. Call counts cannot
separate added per-item work from an extracted helper, and timing does not separate them
either on these workloads (the run with the extra `lookup` was faster than the baseline
because of machine noise). Promoting them to gating findings needs validation on real
projects.

## 5. Not validated

- Third-party projects: by policy, no downloaded code was run during development. The
  next step is to run `compare-revisions` on the owner's own projects.
- Linux, macOS, Python 3.12 and 3.13 locally (CI covers them for the test suite).
- False-positive rates over a realistic history of commits.

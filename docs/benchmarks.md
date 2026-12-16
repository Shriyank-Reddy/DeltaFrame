# Benchmarks

Run:

```bash
python benchmarks/run_benchmarks.py --runs 7 --save
```

## Methodology

For each workload the harness:

1. warms up once in each mode (imports, bytecode caches);
2. runs the script **N times plain and N times recorded, interleaved**, in the same process
   via `runpy.run_path`, with stdout captured, and reports medians;
   - *instrumented execution* = the target's run with hooks active (`status.wall_duration_ns`);
   - *record total* = instrumented execution + trace construction + metadata collection;
3. serializes one trace compactly and reports its size;
4. records once more under `tracemalloc` and reports the peak traced Python heap (this run's
   timing is discarded because tracemalloc slows execution);
5. for each example scenario, times JSON parse + validation + comparison of the trace pair
   (median of N) and checks that the expected regression is detected.

The script exits non-zero if an expected regression is not detected, so it doubles as a
detection-correctness check.

Workloads: the three example applications, plus `benchmarks/workloads/calls` (recursive
Fibonacci), a deliberate worst case: thousands of tiny functions where per-call overhead
dominates.

## Results: 2026-12-16, Windows 11, CPython 3.14.7, Intel (20 logical CPUs), N = 7

Raw data: [`benchmarks/results/2026-12-16-windows-py3.14.7.json`](../benchmarks/results/2026-12-16-windows-py3.14.7.json).

| workload | recorded calls | plain (median) | instrumented exec | ratio | record total | trace size | peak heap |
|---|---:|---:|---:|---:|---:|---:|---:|
| orders/baseline | 16 | 5.31 ms | 10.84 ms | 2.04x | 12.51 ms | 8.6 KB | 222 KB |
| orders/modified | 173 | 5.04 ms | 10.44 ms | 2.07x | 12.24 ms | 22.5 KB | 222 KB |
| pricing/modified | 605 | 4.32 ms | 10.31 ms | 2.39x | 12.26 ms | 76.2 KB | 347 KB |
| calls (fib, worst case) | 13,513 | 3.07 ms | 55.77 ms | 18.17x | 66.65 ms | 1,538 KB | 6,755 KB |

| scenario | expected finding | detected | severity | parse + validate + compare |
|---|---|---|---|---:|
| orders | `call_count_increased` on `db.py:run_query` | yes | high | 2.75 ms |
| pricing | `call_count_increased` on `rules.py:parse_rules` | yes | high | 6.28 ms |
| inventory | `exception_introduced` on `parsing.py:parse_quantity` | yes | high | 1.37 ms |

Interpretation: about 4 µs per recorded call and about 5 ms of fixed setup on this machine.
These figures are from one machine and one session. They have not been reproduced on Linux
or on other Python versions yet; CI does not run benchmarks.

## Not measured yet

- Linux and macOS, Python 3.12 and 3.13
- Large real-world projects (trace size and overhead at 10⁵–10⁶ calls)
- Memory of the comparison step on large traces
- False-positive rates on real changes (only the three constructed examples are checked)

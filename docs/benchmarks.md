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

## Web viewer on large recordings: 2026-12-16, Windows 11, Edge 159 (Chromium), Intel Core Ultra 7 255HX

Raw data: [`benchmarks/results/2026-12-16-viewer-windows-edge159.json`](../benchmarks/results/2026-12-16-viewer-windows-edge159.json).

The workloads `benchmarks/workloads/large_baseline` and `large_modified` are recorded with the
real recorder (the modified version adds one lookup per record), then imported into the
production build of the viewer by `web/e2e/perf.spec.ts`:

```bash
cd benchmarks/workloads/large_baseline && deltaframe record --root . --script main.py --out ../../../out/perf/baseline.json --label baseline
cd ../large_modified && deltaframe record --root . --script main.py --out ../../../out/perf/modified.json --label modified
cd ../../.. && deltaframe compare out/perf/baseline.json out/perf/modified.json --out out/perf/comparison.json
cd web && npm run build && PERF_DIR=../out/perf npx playwright test e2e/perf.spec.ts
```

| measurement (one run, 1440×900) | result |
|---|---:|
| input | 93,606 + 108,376 recorded segments (10.5 MiB + 12.1 MiB JSON) |
| import of comparison + both traces until the overview shows | 160 ms |
| switch to the timeline until both lanes are drawn | 223 ms |
| playback frame rate over 3 s (p95 / worst frame) | 59 fps (17 ms / 83 ms) |
| zoom button click round trip, including Playwright overhead | 50 ms |
| JS heap after loading (Chromium `performance.memory`) | 50 MiB |

Times include Playwright round trips. The viewer refuses files over 50 MiB and keeps at most
200 MiB of imported text in memory, forgetting the oldest imports first.

## Not measured yet

- Linux and macOS, Python 3.12 and 3.13
- Large real-world projects (trace size and recorder overhead at 10⁵–10⁶ calls; the viewer measurement above uses a constructed workload)
- Memory of the comparison step on large traces
- False-positive rates on real changes (only the three constructed examples are checked)

"""Reproducible DeltaFrame benchmarks.

    python benchmarks/run_benchmarks.py [--runs 7] [--save]

Measures, for each workload:
  * wall time of the plain script vs. the same script under the recorder
    (both in-process via runpy, interleaved, median of N runs). "instrumented exec" is the
    target's execution with hooks active; "record total" adds trace construction and
    run metadata collection;
  * trace size (serialized JSON bytes) and number of recorded invocations;
  * peak Python heap allocated during one recording (tracemalloc, separate run);
  * time to validate and compare the baseline/modified trace pair (median of N runs);
  * detection correctness on the known example regressions.

Results describe *this machine only*. They are printed and, with --save, written to
benchmarks/results/ together with the environment description.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import platform
import runpy
import statistics
import sys
import time
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path

from deltaframe import __version__
from deltaframe.comparison import compare_traces, severity_at_least
from deltaframe.runner import _forget_modules_under, record_script
from deltaframe.schema import validate_trace

REPO = Path(__file__).resolve().parents[1]
WORKLOADS = {
    "orders/baseline": REPO / "examples/orders/baseline",
    "orders/modified": REPO / "examples/orders/modified",
    "pricing/modified": REPO / "examples/pricing/modified",
    "calls (fib, worst case)": REPO / "benchmarks/workloads/calls",
}
EXPECTED = {
    # scenario: (finding kind, function, minimum severity)
    "orders": ("call_count_increased", "db.py:run_query", "high"),
    "pricing": ("call_count_increased", "rules.py:parse_rules", "high"),
    "inventory": ("exception_introduced", "parsing.py:parse_quantity", "high"),
}


def run_plain(root: Path) -> int:
    saved_path, saved_mods = sys.path[:], set(sys.modules)
    sys.path.insert(0, str(root))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            t = time.perf_counter_ns()
            runpy.run_path(str(root / "main.py"), run_name="__main__")
            return time.perf_counter_ns() - t
    finally:
        sys.path[:] = saved_path
        _forget_modules_under(root, saved_mods)


def run_recorded(root: Path):
    with contextlib.redirect_stdout(io.StringIO()):
        t = time.perf_counter_ns()
        result = record_script(root, "main.py", include_git=False)
        return time.perf_counter_ns() - t, result.trace


def bench_workload(name: str, root: Path, runs: int) -> dict:
    run_plain(root)  # warm imports / bytecode caches for both modes
    run_recorded(root)
    plain, recorded, executed = [], [], []
    trace = None
    for _ in range(runs):
        plain.append(run_plain(root))
        dt, trace = run_recorded(root)
        recorded.append(dt)
        executed.append(trace["status"]["wall_duration_ns"])
    tracemalloc.start()
    with contextlib.redirect_stdout(io.StringIO()):
        record_script(root, "main.py", include_git=False)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    size = len(json.dumps(trace, separators=(",", ":")).encode())
    mp, mr, me = statistics.median(plain), statistics.median(recorded), statistics.median(executed)
    return {
        "workload": name,
        "runs": runs,
        "calls_recorded": trace["aggregates"]["totals"]["calls"],
        "plain_median_ms": round(mp / 1e6, 3),
        "plain_min_ms": round(min(plain) / 1e6, 3),
        "instrumented_exec_median_ms": round(me / 1e6, 3),
        "record_total_median_ms": round(mr / 1e6, 3),
        "exec_overhead_ratio_median": round(me / mp, 2) if mp else None,
        "trace_bytes": size,
        "peak_heap_bytes_during_record": peak,
    }


def bench_compare(runs: int) -> list[dict]:
    rows = []
    for scenario, (kind, fn, _sev) in EXPECTED.items():
        traces = {}
        for side in ("baseline", "modified"):
            _, traces[side] = run_recorded(REPO / "examples" / scenario / side)
        times = []
        cmp = None
        for _ in range(runs):
            t = time.perf_counter_ns()
            b = validate_trace(json.loads(json.dumps(traces["baseline"])))
            m = validate_trace(json.loads(json.dumps(traces["modified"])))
            cmp = compare_traces(b, m)
            times.append(time.perf_counter_ns() - t)
        hit = [
            f
            for f in cmp["findings"]
            if f["kind"] == kind and f["function"] == fn and severity_at_least(f["severity"], _sev)
        ]
        rows.append(
            {
                "scenario": scenario,
                "expected": f"{kind} on {fn} (>= {_sev})",
                "detected": bool(hit),
                "severity": hit[0]["severity"] if hit else None,
                "regressions_reported": cmp["summary"]["regressions"],
                "parse_validate_compare_median_ms": round(statistics.median(times) / 1e6, 3),
            }
        )
    return rows


def environment() -> dict:
    return {
        "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "deltaframe": __version__,
        "python": f"{platform.python_implementation()} {platform.python_version()}",
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "cpu_count": os.cpu_count(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=7)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    env = environment()
    workloads = [bench_workload(n, r, args.runs) for n, r in WORKLOADS.items()]
    detection = bench_compare(args.runs)
    print(json.dumps(env, indent=1))
    print(f"\nRecorder overhead (median of {args.runs} interleaved in-process runs)")
    print(
        f"{'workload':<26}{'calls':>7}{'plain ms':>10}{'instr. exec ms':>16}{'ratio':>7}"
        f"{'record total ms':>17}{'trace KB':>10}{'peak heap KB':>14}"
    )
    for w in workloads:
        print(
            f"{w['workload']:<26}{w['calls_recorded']:>7}{w['plain_median_ms']:>10.3f}"
            f"{w['instrumented_exec_median_ms']:>16.3f}{w['exec_overhead_ratio_median']:>7.2f}"
            f"{w['record_total_median_ms']:>17.3f}{w['trace_bytes'] / 1024:>10.1f}"
            f"{w['peak_heap_bytes_during_record'] / 1024:>14.1f}"
        )
    print("\nDetection on known example regressions")
    for d in detection:
        print(
            f"  {d['scenario']:<10} detected={d['detected']} severity={d['severity']}"
            f"  parse+validate+compare {d['parse_validate_compare_median_ms']} ms"
        )
    if args.save:
        out = (
            REPO
            / "benchmarks"
            / "results"
            / (
                f"{env['date_utc'][:10]}-{platform.system().lower()}-py"
                f"{platform.python_version()}.json"
            )
        )
        out.write_text(
            json.dumps(
                {"environment": env, "workloads": workloads, "detection": detection}, indent=1
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"\nsaved {out.relative_to(REPO)}")
    return 0 if all(d["detected"] for d in detection) else 1


if __name__ == "__main__":
    raise SystemExit(main())

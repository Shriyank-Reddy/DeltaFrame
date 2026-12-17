"""Statistics over repeated recordings of the same two revisions.

Repeated runs answer two questions a single pair cannot:

* **Is the structure stable?** If call counts, call paths, escaping exceptions or the
  outcome differ between runs of the *same* revision, a difference between the revisions
  in those facts may be noise. Findings that depend on varying facts are marked
  inconclusive (reason ``varies_between_runs``).
* **Is a timing change consistent?** Inclusive times are compared as paired runs
  (baseline run *i* with modified run *i*, recorded back to back in alternating order).
  A timing change is reported only when every pair moves in the same direction and the
  median paired delta passes the thresholds. Timings are still instrumented, so timing
  findings stay advisory: never above ``low``.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

MAX_REPEATS = 50
MAX_VARYING_LISTED = 1000
MAX_TIMING_ROWS = 100


@dataclass
class RepeatRuns:
    """All recordings of each side; index 0 is the pair used for structural findings."""

    baselines: Sequence[dict[str, Any]]
    modifieds: Sequence[dict[str, Any]]
    warmups: int = 0
    orders: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if len(self.baselines) != len(self.modifieds) or len(self.baselines) < 2:
            raise ValueError("repeated runs need the same number (>= 2) of runs per side")
        if len(self.baselines) > MAX_REPEATS:
            raise ValueError(f"at most {MAX_REPEATS} repeated runs are supported")

    @property
    def n(self) -> int:
        return len(self.baselines)


def quartiles(values: Sequence[float]) -> tuple[float, float, float]:
    """(Q1, median, Q3) with the inclusive method; exact for small samples."""
    if len(values) == 1:
        v = float(values[0])
        return v, v, v
    q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, q2, q3


def _structure(trace: dict[str, Any]) -> dict[str, Any]:
    aggs = trace["aggregates"]["functions"]
    return {
        "calls": {fid: a["calls"] for fid, a in aggs.items()},
        "exceptions": {fid: a.get("exceptions", {}) for fid, a in aggs.items()},
        "edges": {(e["caller"], e["callee"]): e["calls"] for e in trace["aggregates"]["edges"]},
        "outcome": (trace["status"]["outcome"], trace["status"].get("exit_code")),
    }


def variability(traces: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Which structural facts differ between runs of one revision."""
    shapes = [_structure(t) for t in traces]
    varying: set[str] = set()
    fids = set().union(*(s["calls"] for s in shapes))
    for fid in fids:
        if len({s["calls"].get(fid, 0) for s in shapes}) > 1:
            varying.add(fid)
        excs = {tuple(sorted(s["exceptions"].get(fid, {}).items())) for s in shapes}
        if len(excs) > 1:
            varying.add(fid)
    edges = set().union(*(s["edges"] for s in shapes))
    varying_edges = 0
    for key in edges:
        if len({s["edges"].get(key, 0) for s in shapes}) > 1:
            varying_edges += 1
            varying.add(key[1])
    listed = sorted(varying)
    return {
        "stable": not varying and len({s["outcome"] for s in shapes}) == 1,
        "outcome_varies": len({s["outcome"] for s in shapes}) > 1,
        "varying_functions": len(listed),
        "varying_edges": varying_edges,
        "functions": listed[:MAX_VARYING_LISTED],
        "functions_truncated": len(listed) > MAX_VARYING_LISTED,
    }


def timing_rows(runs: RepeatRuns) -> list[dict[str, Any]]:
    """Per-function inclusive-time statistics for functions present on both sides."""
    common = set(runs.baselines[0]["aggregates"]["functions"]) & set(
        runs.modifieds[0]["aggregates"]["functions"]
    )
    rows = []
    for fid in sorted(common):
        b = [
            t["aggregates"]["functions"].get(fid, {}).get("inclusive_ns", 0) for t in runs.baselines
        ]
        m = [
            t["aggregates"]["functions"].get(fid, {}).get("inclusive_ns", 0) for t in runs.modifieds
        ]
        deltas = [mi - bi for bi, mi in zip(b, m, strict=True)]
        bq, mq, dq = quartiles(b), quartiles(m), quartiles(deltas)
        rows.append(
            {
                "function": fid,
                "runs": runs.n,
                "baseline_median_ns": round(bq[1]),
                "baseline_iqr_ns": [round(bq[0]), round(bq[2])],
                "modified_median_ns": round(mq[1]),
                "modified_iqr_ns": [round(mq[0]), round(mq[2])],
                "paired_delta_median_ns": round(dq[1]),
                "paired_delta_iqr_ns": [round(dq[0]), round(dq[2])],
                "pairs_slower": sum(1 for d in deltas if d > 0),
                "pairs_faster": sum(1 for d in deltas if d < 0),
            }
        )
    rows.sort(key=lambda r: (-abs(r["paired_delta_median_ns"]), r["function"]))
    return rows


def summary(runs: RepeatRuns, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "runs": runs.n,
        "warmups": runs.warmups,
        "orders": list(runs.orders),
        "variability": {
            "baseline": variability(runs.baselines),
            "modified": variability(runs.modifieds),
        },
        "timing": rows[:MAX_TIMING_ROWS],
        "timing_rows_total": len(rows),
    }

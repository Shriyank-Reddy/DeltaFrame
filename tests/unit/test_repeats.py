"""Repeated runs: structural variability, paired timing statistics and their gating."""

from __future__ import annotations

import copy
import uuid
from pathlib import Path

import pytest

from deltaframe.comparison import Thresholds, compare_traces
from deltaframe.repeats import RepeatRuns, quartiles, variability
from deltaframe.runner import record_script
from deltaframe.schema import validate_trace

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
# Wall time depends on the machine, and a slow run adds a (low) timing finding that counts
# toward the verdict. Tests of structural verdicts switch timing findings off.
NO_TIMING = Thresholds(timing_min_absolute_ns=10**12)


def record(root: Path) -> dict:
    return record_script(root, "main.py", include_git=False).trace


def test_quartiles() -> None:
    assert quartiles([5]) == (5.0, 5.0, 5.0)
    assert quartiles([1, 2, 3, 4, 5]) == (2.0, 3.0, 4.0)
    assert quartiles([10, 20]) == (12.5, 15.0, 17.5)


def test_repeat_runs_validation() -> None:
    t = record(EXAMPLES / "orders" / "baseline")
    with pytest.raises(ValueError):
        RepeatRuns([t], [t])
    with pytest.raises(ValueError):
        RepeatRuns([t, t], [t])
    with pytest.raises(ValueError):
        RepeatRuns([t] * 51, [t] * 51)
    other = copy.deepcopy(t)
    with pytest.raises(ValueError, match="first pair"):
        compare_traces(other, t, repeats=RepeatRuns([t, t], [t, t]))


def test_stable_program_keeps_structural_findings() -> None:
    bases = [record(EXAMPLES / "orders" / "baseline") for _ in range(3)]
    mods = [record(EXAMPLES / "orders" / "modified") for _ in range(3)]
    runs = RepeatRuns(bases, mods, warmups=1, orders=["AB", "BA", "AB"])
    cmp = compare_traces(bases[0], mods[0], repeats=runs)
    single = compare_traces(bases[0], mods[0])
    rep = cmp["repeat"]
    assert rep["runs"] == 3 and rep["warmups"] == 1 and rep["orders"] == ["AB", "BA", "AB"]
    assert rep["variability"]["baseline"]["stable"] and rep["variability"]["modified"]["stable"]
    structural = lambda c: [  # noqa: E731
        (f["kind"], f["function"], f["severity"])
        for f in c["findings"]
        if not f["kind"].startswith("inclusive_time")
    ]
    assert structural(cmp) == structural(single)
    lead = next(f for f in cmp["findings"] if f["function"] == "db.py:run_query")
    assert not lead["inconclusive"]
    assert cmp["summary"]["verdict"] == "regression"
    row = next(r for r in rep["timing"] if r["function"] == "db.py:run_query")
    assert row["runs"] == 3 and row["pairs_slower"] + row["pairs_faster"] <= 3
    assert "repeat" not in single


def test_varying_structure_marks_findings_inconclusive(tmp_path: Path) -> None:
    # Each run calls step() one more time than the previous run: structure is not stable.
    (tmp_path / "counter.txt").write_text("1", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "from pathlib import Path\n"
        "p = Path(__file__).with_name('counter.txt')\n"
        "n = int(p.read_text())\n"
        "p.write_text(str(n + 1))\n"
        "def step():\n    pass\n"
        "for _ in range(n * 10):\n    step()\n",
        encoding="utf-8",
    )
    traces = [record(tmp_path) for _ in range(6)]  # b1 m1 b2 m2 b3 m3
    runs = RepeatRuns(traces[0::2], traces[1::2])
    cmp = compare_traces(traces[0], traces[1], NO_TIMING, runs)
    var = cmp["repeat"]["variability"]
    assert not var["baseline"]["stable"]
    assert "main.py:step" in var["baseline"]["functions"]
    f = next(f for f in cmp["findings"] if f["function"] == "main.py:step")
    assert f["kind"] == "call_count_increased"
    assert f["inconclusive"] and "varies_between_runs" in f["inconclusive_reasons"]
    assert cmp["summary"]["verdict"] == "inconclusive"
    assert cmp["summary"]["worst_regression_severity"] is None
    assert any("differed between runs" in c for c in cmp["caveats"])
    assert variability(traces[0::2])["varying_functions"] >= 1


def _timed_copies(trace: dict, fid: str, times_ns: list[int]) -> list[dict]:
    """Copies of a real trace whose inclusive time for one function is set per run."""
    out = []
    for ns in times_ns:
        t = copy.deepcopy(trace)
        t["run"]["id"] = str(uuid.uuid4())
        agg = t["aggregates"]["functions"][fid]
        agg["inclusive_ns"] = ns
        agg["self_ns"] = min(agg["self_ns"], ns)
        out.append(t)
    return out


def test_paired_timing_rule() -> None:
    base = record(EXAMPLES / "orders" / "baseline")
    fid = "db.py:run_query"
    th = Thresholds(timing_min_relative=0.5, timing_min_absolute_ns=5_000_000)
    bs = _timed_copies(base, fid, [10_000_000, 11_000_000, 9_000_000, 10_500_000])

    ms = _timed_copies(base, fid, [30_000_000, 32_000_000, 28_000_000, 31_000_000])
    cmp = compare_traces(bs[0], ms[0], th, RepeatRuns(bs, ms))
    f = next(f for f in cmp["findings"] if f["kind"] == "inclusive_time_increased")
    assert f["function"] == fid and f["severity"] == "low" and f["confidence"] == "repeated"
    assert f["evidence"]["runs"] == 4 and f["evidence"]["pairs_in_direction"] == 4
    assert f["evidence"]["baseline_inclusive_ns"] == 10_250_000
    assert f["evidence"]["delta_ns"] == 20_250_000

    # One pair goes the other way: not consistent, so no timing finding.
    mixed = _timed_copies(base, fid, [30_000_000, 32_000_000, 8_000_000, 31_000_000])
    cmp = compare_traces(bs[0], mixed[0], th, RepeatRuns(bs, mixed))
    assert not [f for f in cmp["findings"] if f["kind"].startswith("inclusive_time")]

    # Consistent but small: below the absolute threshold.
    small = _timed_copies(base, fid, [12_000_000, 13_000_000, 11_000_000, 12_500_000])
    cmp = compare_traces(bs[0], small[0], th, RepeatRuns(bs, small))
    assert not [f for f in cmp["findings"] if f["kind"].startswith("inclusive_time")]

    # Consistently faster: informational improvement.
    fast = _timed_copies(base, fid, [1_000_000, 1_500_000, 900_000, 1_200_000])
    th_fast = Thresholds(timing_min_relative=0.5, timing_min_absolute_ns=1_000_000)
    cmp = compare_traces(bs[0], fast[0], th_fast, RepeatRuns(bs, fast))
    f = next(f for f in cmp["findings"] if f["kind"] == "inclusive_time_decreased")
    assert f["severity"] == "info" and f["direction"] == "improvement"


def test_timing_never_gates_above_low() -> None:
    base = record(EXAMPLES / "orders" / "baseline")
    fid = "db.py:run_query"
    bs = _timed_copies(base, fid, [1_000_000] * 5)
    ms = _timed_copies(base, fid, [900_000_000] * 5)
    cmp = compare_traces(bs[0], ms[0], repeats=RepeatRuns(bs, ms))
    assert cmp["summary"]["worst_regression_severity"] == "low"
    for t in bs + ms:
        validate_trace(t)

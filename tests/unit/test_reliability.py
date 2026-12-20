"""Unreliable evidence: marked inconclusive, never a confident verdict or an automatic failure."""

from __future__ import annotations

import copy

import pytest

from deltaframe.cli import EXIT_INCONCLUSIVE, EXIT_OK, EXIT_REGRESSION, gate_exit_code
from deltaframe.comparison import Thresholds, compare_traces
from deltaframe.reporting import render_comparison_markdown, render_comparison_text
from deltaframe.runner import record_script
from deltaframe.schema import validate_trace

BASE = """
def query():
    return 1
def work():
    for _ in range(2):
        query()
work()
"""
MORE = BASE.replace("range(2)", "range(40)")

# Wall time depends on the machine, and a slow run adds a (low) timing finding that counts
# toward the verdict. Tests of structural verdicts switch timing findings off.
NO_TIMING = Thresholds(timing_min_absolute_ns=10**12)


@pytest.fixture
def traces(project):
    b = record_script(project({"main.py": BASE}, "b"), "main.py", include_git=False).trace
    m = record_script(project({"main.py": MORE}, "m"), "main.py", include_git=False).trace
    return b, m


def degrade(trace, **counters):
    t = copy.deepcopy(trace)
    t["completeness"].update(counters, complete=False)
    validate_trace(t)
    return t


def focal(cmp):
    [f] = [f for f in cmp["findings"] if f["kind"] == "call_count_increased"]
    return f


def test_reliable_regression_gates_normally(traces):
    cmp = compare_traces(*traces)
    f = focal(cmp)
    assert f["severity"] == "high" and f["inconclusive"] is False
    assert cmp["summary"]["verdict"] == "regression"
    assert gate_exit_code(cmp, "high", True) == EXIT_REGRESSION


def test_threads_touching_the_function_make_its_finding_inconclusive(traces):
    b, m = traces
    m = degrade(m, foreign_thread_events=3, foreign_thread_functions=["main.py:query"])
    cmp = compare_traces(b, m, NO_TIMING)
    f = focal(cmp)
    assert f["inconclusive"] is True and f["inconclusive_reasons"] == ["foreign_threads"]
    assert f["severity"] == "high"  # evidence and rule unchanged, but it does not gate
    assert cmp["summary"]["worst_regression_severity"] is None
    assert cmp["summary"]["worst_inconclusive_severity"] == "high"
    assert cmp["summary"]["verdict"] == "inconclusive"
    assert gate_exit_code(cmp, "high", False) == EXIT_OK
    assert gate_exit_code(cmp, "high", True) == EXIT_INCONCLUSIVE
    assert "inconclusive" in render_comparison_text(cmp)
    assert "Inconclusive" in render_comparison_markdown(cmp)


def test_threads_elsewhere_leave_unrelated_findings_conclusive(traces):
    b, m = traces
    m = degrade(m, foreign_thread_events=1, foreign_thread_functions=["other.py:bg"])
    cmp = compare_traces(b, m)
    assert focal(cmp)["inconclusive"] is False
    assert cmp["summary"]["verdict"] == "regression"
    assert gate_exit_code(cmp, "high", True) == EXIT_REGRESSION  # 4 takes precedence over 5


def test_old_traces_without_a_thread_list_affect_every_function(traces):
    b, m = traces
    m = degrade(m, foreign_thread_events=1)
    m["completeness"].pop("foreign_thread_functions", None)
    assert focal(compare_traces(b, m))["inconclusive"] is True


def test_unpaired_events_do_not_invalidate_call_counts(traces):
    b, m = traces
    m = degrade(m, stack_mismatches=2)
    cmp = compare_traces(b, m)
    assert focal(cmp)["inconclusive"] is False  # every call start was still counted
    edge_findings = [f for f in cmp["findings"] if f["kind"].startswith("edge_")]
    assert all(f["inconclusive"] for f in edge_findings)


def test_unreliable_identical_runs_are_not_called_clean(traces):
    b, _ = traces
    shaky = degrade(b, stack_mismatches=1)
    cmp = compare_traces(b, shaky)
    assert cmp["summary"]["verdict"] == "inconclusive"
    assert gate_exit_code(cmp, "low", False) == EXIT_OK
    assert gate_exit_code(cmp, "low", True) == EXIT_INCONCLUSIVE


def test_truncated_timeline_alone_is_not_inconclusive(project):
    root = project({"main.py": BASE})
    full = record_script(root, "main.py", include_git=False).trace
    capped = record_script(root, "main.py", include_git=False, max_invocations=2).trace
    assert capped["completeness"]["truncated"] is True
    cmp = compare_traces(full, capped, NO_TIMING)
    assert cmp["summary"]["verdict"] == "no_regression"
    assert cmp["modified"]["reliability"]["reliable"] is True
    assert cmp["modified"]["reliability"]["timeline_truncated"] is True


def test_outcome_change_stays_conclusive_despite_unreliable_traces(project):
    ok = record_script(project({"main.py": BASE}, "ok"), "main.py", include_git=False).trace
    bad_src = BASE + "raise SystemExit(3)\n"
    bad = record_script(project({"main.py": bad_src}, "bad"), "main.py", include_git=False).trace
    bad = degrade(bad, stack_mismatches=1)
    cmp = compare_traces(ok, bad)
    [f] = [f for f in cmp["findings"] if f["kind"] == "outcome_changed"]
    assert f["inconclusive"] is False and f["severity"] == "critical"
    assert gate_exit_code(cmp, "high", True) == EXIT_REGRESSION

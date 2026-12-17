from __future__ import annotations

import copy
import json

import pytest

from deltaframe.comparison import Thresholds, compare_traces, severity_at_least
from deltaframe.runner import record_script
from deltaframe.schema import validate_trace


def rec(project, src, name, files=None, **kw):
    root = project({"main.py": src, **(files or {})}, name=name)
    t = record_script(root, "main.py", include_git=False, **kw).trace
    return validate_trace(t)


def kinds(cmp, kind=None):
    fs = cmp["findings"]
    return [f for f in fs if f["kind"] == kind] if kind else [f["kind"] for f in fs]


LOOP = """
def work(i):
    return i + 1
def main(n):
    for i in range(n):
        work(i)
main({n})
"""


def test_identical_programs_produce_no_structural_findings(project):
    a = rec(project, LOOP.format(n=5), "a")
    b = rec(project, LOOP.format(n=5), "b")
    cmp = compare_traces(a, b, Thresholds(timing_min_absolute_ns=10**12))
    assert cmp["findings"] == []
    assert cmp["summary"]["identical_structure"] is True
    assert cmp["summary"]["worst_regression_severity"] is None


def test_comparison_is_deterministic(project):
    a = rec(project, LOOP.format(n=3), "a")
    b = rec(project, LOOP.format(n=40), "b")
    one = compare_traces(a, b)
    two = compare_traces(copy.deepcopy(a), copy.deepcopy(b))
    assert json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)


@pytest.mark.parametrize(
    ("base", "mod", "severity"),
    [
        (1, 48, "high"),
        (2, 4, "low"),  # only 2 added calls: below the medium rule
        (2, 5, "medium"),
        (2, 12, "high"),
        (10, 12, "low"),
        (5, 9, "low"),
    ],
)
def test_call_count_increase_severity_rules(project, base, mod, severity):
    a = rec(project, LOOP.format(n=base), "a")
    b = rec(project, LOOP.format(n=mod), "b")
    [f] = kinds(compare_traces(a, b), "call_count_increased")
    assert f["function"] == "main.py:work"
    assert f["severity"] == severity
    ev = f["evidence"]
    assert ev["baseline_calls"] == base
    assert ev["modified_calls"] == mod
    assert ev["additional_calls"] == mod - base
    assert ev["relative_change"] == pytest.approx((mod - base) / base)


def test_call_count_decrease_is_an_improvement(project):
    a = rec(project, LOOP.format(n=10), "a")
    b = rec(project, LOOP.format(n=2), "b")
    [f] = kinds(compare_traces(a, b), "call_count_decreased")
    assert f["direction"] == "improvement" and f["severity"] == "info"
    assert f["evidence"]["removed_calls"] == 8


def test_added_and_removed_functions_and_edges(project):
    a = rec(project, "def old():\n    pass\ndef main():\n    old()\nmain()\n", "a")
    b = rec(project, "def new():\n    pass\ndef main():\n    new()\nmain()\n", "b")
    cmp = compare_traces(a, b)
    assert [f["function"] for f in kinds(cmp, "function_added")] == ["main.py:new"]
    assert [f["function"] for f in kinds(cmp, "function_removed")] == ["main.py:old"]
    added_edges = {
        (f["evidence"]["caller"], f["evidence"]["callee"]) for f in kinds(cmp, "edge_added")
    }
    removed_edges = {
        (f["evidence"]["caller"], f["evidence"]["callee"]) for f in kinds(cmp, "edge_removed")
    }
    assert added_edges == {("main.py:main", "main.py:new")}
    assert removed_edges == {("main.py:main", "main.py:old")}
    # A function that appears from nothing is not reported as an infinite % increase.
    assert kinds(cmp, "call_count_increased") == []
    # Same file, same calls, same callers -> rename candidate (heuristic).
    [r] = kinds(cmp, "possible_rename")
    assert r["confidence"] == "heuristic"
    assert r["evidence"]["removed"] == "main.py:old" and r["evidence"]["added"] == "main.py:new"


def test_moved_function_is_flagged_as_possible_move(project):
    a = rec(project, "from a import f\nf()\n", "a", {"a.py": "def f():\n    pass\n"})
    b = rec(project, "from b import f\nf()\n", "b", {"b.py": "def f():\n    pass\n"})
    moves = kinds(compare_traces(a, b), "possible_rename")
    assert any(
        m["evidence"]["removed"] == "a.py:f" and m["evidence"]["added"] == "b.py:f" for m in moves
    )


def test_changed_relationship_with_same_functions(project):
    a = rec(project, "def x():\n    y()\ndef y():\n    pass\nx()\n", "a")
    b = rec(project, "def x():\n    pass\ndef y():\n    pass\nx()\ny()\n", "b")
    cmp = compare_traces(a, b)
    assert kinds(cmp, "function_added") == kinds(cmp, "function_removed") == []
    assert {f["evidence"]["caller"] for f in kinds(cmp, "edge_added")} == {"main.py:<module>"}
    assert {f["evidence"]["caller"] for f in kinds(cmp, "edge_removed")} == {"main.py:x"}


def test_recursion_growth_raises_depth_finding(project):
    src = "def r(n):\n    return 0 if n == 0 else r(n - 1)\nr({n})\n"
    a = rec(project, src.format(n=3), "a")
    b = rec(project, src.format(n=30), "b")
    cmp = compare_traces(a, b)
    [d] = kinds(cmp, "max_depth_increased")
    assert d["severity"] == "medium"
    assert d["evidence"] == {"baseline_max_depth": 4, "modified_max_depth": 31, "delta": 27}


def test_new_exception_and_outcome_regression(project):
    a = rec(project, "def main():\n    return 1\nmain()\n", "a")
    b = rec(project, "def main():\n    raise ValueError('x')\nmain()\n", "b")
    cmp = compare_traces(a, b)
    assert cmp["findings"][0]["kind"] == "outcome_changed"
    assert cmp["findings"][0]["severity"] == "critical"
    exc = kinds(cmp, "exception_introduced")
    assert {f["function"] for f in exc} == {"main.py:main", "main.py:<module>"}
    assert all(f["evidence"]["exception_type"] == "ValueError" for f in exc)
    assert cmp["summary"]["worst_regression_severity"] == "critical"


def test_fixed_program_is_an_improvement(project):
    a = rec(project, "raise ValueError('x')\n", "a")
    b = rec(project, "pass\n", "b")
    [f] = kinds(compare_traces(a, b), "outcome_changed")
    assert f["direction"] == "improvement"


def test_timing_findings_are_unconfirmed_and_capped(project):
    a = rec(project, "import time\ndef f():\n    time.sleep(0.001)\nf()\n", "a")
    b = rec(project, "import time\ndef f():\n    time.sleep(0.05)\nf()\n", "b")
    timing = kinds(compare_traces(a, b), "inclusive_time_increased")
    # Both f and the enclosing <module> got slower.
    assert {t["function"] for t in timing} == {"main.py:f", "main.py:<module>"}
    [f] = [t for t in timing if t["function"] == "main.py:f"]
    assert f["confidence"] == "unconfirmed"
    assert f["severity"] == "low"
    assert f["evidence"]["delta_ns"] > 0


def test_timing_below_threshold_is_not_reported(project):
    a = rec(project, "def f():\n    pass\nf()\n", "a")
    b = rec(project, "def f():\n    pass\nf()\n", "b")
    assert kinds(compare_traces(a, b), "inclusive_time_increased") == []


def test_empty_trace_comparisons(project):
    empty = rec(project, "# nothing to see\n", "empty")
    busy = rec(project, LOOP.format(n=3), "busy")
    # A module with no functions still records <module>.
    assert list(empty["aggregates"]["functions"]) == ["main.py:<module>"]
    forward = compare_traces(empty, busy)
    assert {f["function"] for f in kinds(forward, "function_added")} == {
        "main.py:main",
        "main.py:work",
    }
    backward = compare_traces(busy, empty)
    assert len(kinds(backward, "function_removed")) == 2


def test_entirely_different_traces(project):
    a = rec(project, "def a():\n    pass\na()\n", "a", files={})
    b_root = project({"other.py": "def z():\n    pass\nz()\n"}, name="b")
    b = validate_trace(record_script(b_root, "other.py", include_git=False).trace)
    cmp = compare_traces(a, b)
    assert {f["function"] for f in kinds(cmp, "function_removed")} == {
        "main.py:a",
        "main.py:<module>",
    }
    assert {f["function"] for f in kinds(cmp, "function_added")} == {
        "other.py:z",
        "other.py:<module>",
    }
    assert any("different entry scripts" in c for c in cmp["caveats"])


def test_truncated_trace_produces_caveat_but_uses_full_aggregates(project):
    a = rec(project, LOOP.format(n=5), "a")
    b = rec(project, LOOP.format(n=60), "b", max_invocations=5)
    cmp = compare_traces(a, b)
    assert any("truncated" in c for c in cmp["caveats"])
    [f] = kinds(cmp, "call_count_increased")
    assert f["evidence"]["modified_calls"] == 60


def test_findings_are_ordered_by_severity(project):
    a = rec(project, LOOP.format(n=1), "a")
    b = rec(project, LOOP.format(n=50) + "raise RuntimeError()\n", "b")
    order = ["critical", "high", "medium", "low", "info"]
    sev = [order.index(f["severity"]) for f in compare_traces(a, b)["findings"]]
    assert sev == sorted(sev)


def test_severity_at_least():
    assert severity_at_least("critical", "high")
    assert severity_at_least("high", "high")
    assert not severity_at_least("medium", "high")
    assert not severity_at_least(None, "low")


def test_rename_detection_is_bounded(project, monkeypatch):
    import deltaframe.comparison as comparison

    monkeypatch.setattr(comparison, "MAX_RENAME_PAIRS", 0)
    a = rec(project, "def old():\n    pass\nold()\n", "a")
    b = rec(project, "def new():\n    pass\nnew()\n", "b")
    cmp = comparison.compare_traces(a, b)
    assert kinds(cmp, "possible_rename") == []
    assert any("rename/move detection skipped" in c for c in cmp["caveats"])


def test_more_escapes_of_an_existing_exception_type_is_medium(project):
    src = """
def risky(i):
    if i % {k} == 0:
        raise ValueError()
def main():
    for i in range(12):
        try:
            risky(i)
        except ValueError:
            pass
main()
"""
    a = rec(project, src.format(k=6), "a")  # raises for i = 0, 6
    b = rec(project, src.format(k=3), "b")  # raises for i = 0, 3, 6, 9
    [f] = kinds(compare_traces(a, b), "exception_count_increased")
    assert f["severity"] == "medium"
    assert f["evidence"] == {
        "exception_type": "ValueError",
        "baseline_count": 2,
        "modified_count": 4,
    }

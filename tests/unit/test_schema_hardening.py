"""Hostile and malformed traces: rejected with bounded, field-specific errors, never a crash."""

from __future__ import annotations

import copy
import json
import subprocess
import sys

import pytest

from deltaframe.runner import record_script
from deltaframe.schema import (
    MAX_COLLECTED_PROBLEMS,
    TraceValidationError,
    load_trace,
    validate_trace,
)
from tests.conftest import REPO_ROOT


@pytest.fixture(scope="module")
def trace(tmp_path_factory):
    root = tmp_path_factory.mktemp("hardening") / "proj"
    root.mkdir()
    (root / "main.py").write_text(
        "def b():\n    pass\n"
        "def g():\n    yield 1\n    yield 2\n"
        "def a():\n    b(); b()\n    list(g())\n"
        "    try:\n        raise ValueError('x')\n    except ValueError:\n        pass\n"
        "a()\n",
        encoding="utf-8",
    )
    t = record_script(root, "main.py", include_git=False).trace
    validate_trace(t)
    return t


def invalid(trace, mutate, match):
    t = copy.deepcopy(trace)
    mutate(t)
    with pytest.raises(TraceValidationError) as info:
        validate_trace(t)
    problems = info.value.problems
    assert any(match in p for p in problems), problems
    assert len(problems) <= MAX_COLLECTED_PROBLEMS + 1
    return problems


def fn_id(t, suffix):
    return next(f["id"] for f in t["functions"] if f["id"].endswith(suffix))


UNHASHABLE = [[], {}, [1, 2], {"a": 1}]


@pytest.mark.parametrize("value", UNHASHABLE)
def test_unhashable_enum_values_are_rejected_not_crashing(trace, value):
    invalid(trace, lambda t: t["status"].__setitem__("outcome", value), "status.outcome")
    invalid(trace, lambda t: t["invocations"][0].__setitem__("status", value), ".status")
    invalid(trace, lambda t: t["invocations"][0].__setitem__("entry", value), ".entry")


@pytest.mark.parametrize("value", UNHASHABLE + [True, 7])
def test_unhashable_or_wrong_edge_endpoints_are_rejected(trace, value):
    invalid(trace, lambda t: t["aggregates"]["edges"][0].__setitem__("callee", value), "callee")
    invalid(trace, lambda t: t["aggregates"]["edges"][1].__setitem__("caller", value), "caller")


@pytest.mark.parametrize(
    "path, value",
    [
        (("invocations", 0, "id"), True),
        (("invocations", 1, "fn"), True),
        (("invocations", 1, "parent"), False),
        (("invocations", 0, "start_ns"), 1.5),
        (("invocations", 0, "duration_ns"), 2**80),
        (("invocations", 0, "depth"), -1),
        (("functions", 0, "first_line"), "3"),
        (("status", "wall_duration_ns"), None),
        (("completeness", "dropped_invocations"), 1.0),
    ],
)
def test_bad_numbers_and_boolean_ids_are_rejected(trace, path, value):
    def mutate(t):
        target = t
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    invalid(trace, mutate, path[-1] if isinstance(path[-1], str) else "")


def test_missing_totals_is_rejected(trace):
    invalid(trace, lambda t: t["aggregates"].pop("totals"), "aggregates.totals")


@pytest.mark.parametrize("key", ["calls", "functions", "edges", "max_depth", "exceptions"])
def test_wrong_totals_are_rejected(trace, key):
    invalid(trace, lambda t: t["aggregates"]["totals"].__setitem__(key, 999), f"totals.{key}")


def test_duplicate_caller_callee_pairs_are_rejected(trace):
    def mutate(t):
        e = t["aggregates"]["edges"]
        e.append(dict(e[0]))

    invalid(trace, mutate, "duplicates an earlier caller/callee pair")


@pytest.mark.parametrize(
    "counter", ["stack_mismatches", "unclosed_invocations", "foreign_thread_events"]
)
def test_complete_flag_must_agree_with_the_counters(trace, counter):
    invalid(trace, lambda t: t["completeness"].__setitem__(counter, 1), "cannot be marked complete")


@pytest.mark.parametrize(
    "path",
    [
        "/abs/main.py",
        "C:/x/main.py",
        "c:main.py",
        "../main.py",
        "a/../main.py",
        "./main.py",
        "a//b.py",
        "a\\b.py",
        "",
        "x" * 5000,
        "nul\x00byte.py",
    ],
)
def test_malformed_paths_are_rejected(trace, path):
    invalid(trace, lambda t: t["functions"][0].__setitem__("path", path), "path")


def test_function_id_must_match_path_and_qualname(trace):
    invalid(trace, lambda t: t["functions"][0].__setitem__("id", "other.py:f"), "path:qualname")


def test_broken_parent_links_are_rejected(trace):
    invalid(trace, lambda t: t["invocations"][2].__setitem__("parent", 5), "earlier invocation")
    invalid(trace, lambda t: t["invocations"][2].__setitem__("depth", 7), "parent depth + 1")


def test_call_and_resume_counts_are_checked_separately(trace):
    gen = fn_id(trace, ":g")

    def resumes(t):
        t["aggregates"]["functions"][gen]["resumes"] += 1

    invalid(trace, resumes, "resume/throw")

    def entry_swap(t):
        # Turn one resume into a call: totals no longer agree with the timeline.
        inv = next(i for i in t["invocations"] if i["entry"] == "resume")
        inv["entry"] = "call"

    invalid(trace, entry_swap, "")


def test_timeline_edges_and_exceptions_are_cross_checked(trace):
    a = fn_id(trace, ":a")

    def exc(t):
        t["aggregates"]["functions"][a]["exceptions"] = {"KeyError": 1}
        t["aggregates"]["totals"]["exceptions"] += 1

    invalid(trace, exc, "exceptions")


def test_capped_timeline_checks_only_provable_bounds(trace):
    t = copy.deepcopy(trace)
    keep = 3
    t["invocations"] = t["invocations"][:keep]
    c = t["completeness"]
    c.update(
        complete=False,
        truncated=True,
        max_invocations=keep,
        recorded_invocations=keep,
        dropped_invocations=len(trace["invocations"]) - keep,
    )
    validate_trace(t)  # aggregates exceed the prefix, which is allowed
    b = fn_id(t, ":b")
    t2 = copy.deepcopy(t)
    t2["aggregates"]["functions"][b]["calls"] = 0
    with pytest.raises(TraceValidationError):
        validate_trace(t2)  # but never fewer than the prefix proves


def test_unknown_optional_fields_are_preserved(trace):
    t = copy.deepcopy(trace)
    t["future_section"] = {"anything": [1, 2]}
    t["run"]["extra"] = "kept"
    assert validate_trace(t)["future_section"] == {"anything": [1, 2]}


def test_problem_list_is_bounded(trace):
    t = copy.deepcopy(trace)
    t["functions"] = [{"id": 1}] * 5000
    t["aggregates"]["functions"] = {}
    with pytest.raises(TraceValidationError) as info:
        validate_trace(t)
    assert len(info.value.problems) == MAX_COLLECTED_PROBLEMS + 1
    assert "validation stopped early" in info.value.problems[-1]
    assert str(info.value).count("\n") < 40


@pytest.mark.parametrize(
    "text, match",
    [
        ('{"a": NaN}', "NaN"),
        ('{"a": Infinity}', "Infinity"),
        ('{"a": 1e400}', "out of range"),
        ('{"a": ' + "9" * 5000 + "}", "not valid JSON"),
        ("[" * 100_000 + "]" * 100_000, "nesting"),
        ("", "not valid JSON"),
    ],
)
def test_loader_rejects_nonfinite_huge_and_deep_input(tmp_path, text, match):
    p = tmp_path / "t.json"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(TraceValidationError) as info:
        load_trace(p)
    assert any(match in x for x in info.value.problems), info.value.problems


@pytest.mark.parametrize(
    "payload",
    [
        {"format": "deltaframe.trace", "schema_version": 1, "run": [], "status": {}},
        {"format": "deltaframe.trace", "schema_version": True},
        {"format": ["deltaframe.trace"]},
        [],
        "trace",
    ],
)
def test_cli_rejects_malformed_traces_with_exit_2_and_no_traceback(tmp_path, payload):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    for cmd in (["inspect", str(p)], ["compare", str(p), str(p)], ["validate", str(p)]):
        proc = subprocess.run(
            [sys.executable, "-m", "deltaframe", *cmd],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 2, (cmd, proc.stderr)
        assert "Traceback" not in proc.stderr
        assert "invalid trace" in proc.stderr


# ------------------------------------------------------------- explicit JSON nesting limit
# Regression: on Python 3.14 (Linux) json.loads parsed 100,000 nested arrays without a
# RecursionError, so the loader's behavior depended on the interpreter. The limit is now
# explicit and checked before parsing.


@pytest.mark.parametrize(
    "text, depth",
    [
        ("1", 0),
        ('"[[[{{{"', 0),
        ("[]", 1),
        ('{"a": [1, {"b": []}]}', 4),
        ('{"a": "]]]}}}"}', 1),  # closing brackets inside a string
        ('{"[[[": ["{{{"]}', 2),  # brackets inside keys
        (r'["\"[[[", [[]]]', 3),  # escaped quote does not end the string
        (r'["\\", [[]]]', 3),  # escaped backslash does
        ('["\\u005b", []]', 2),
        ('["日本[[", [["é"]]]', 3),
    ],
)
def test_json_depth_ignores_brackets_inside_strings(text, depth):
    from deltaframe.schema import json_depth

    assert json_depth(text) == depth
    assert json_depth(text.encode("utf-8")) == depth


def test_nesting_limit_boundary():
    from deltaframe.limits import MAX_JSON_DEPTH
    from deltaframe.schema import JSONNestingError, parse_json_text

    ok = "[" * MAX_JSON_DEPTH + "]" * MAX_JSON_DEPTH
    assert parse_json_text(ok) is not None
    too_deep = "[" * (MAX_JSON_DEPTH + 1) + "]" * (MAX_JSON_DEPTH + 1)
    with pytest.raises(JSONNestingError, match=f"at most {MAX_JSON_DEPTH} levels"):
        parse_json_text(too_deep)
    # Deep brackets inside a string are data, not nesting.
    assert parse_json_text('{"s": "' + "[" * 10_000 + '"}') == {"s": "[" * 10_000}


def test_deep_input_is_rejected_before_parsing(tmp_path, monkeypatch):
    from deltaframe import schema

    def never(*a, **k):
        raise AssertionError("json.loads must not see over-deep input")

    monkeypatch.setattr(schema.json, "loads", never)
    p = tmp_path / "deep.json"
    p.write_text('{"a":' * 5000 + "1" + "}" * 5000, encoding="utf-8")
    with pytest.raises(TraceValidationError) as info:
        load_trace(p)
    assert info.value.problems == [
        "JSON nesting is 5000 levels deep; at most 64 levels are allowed"
    ]


def test_committed_traces_still_load():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    files = sorted((root / "examples" / "artifacts").glob("*/*.trace-v1.json"))
    files += sorted((root / "tests" / "fixtures" / "repeat-orders").glob("*line.json"))
    files += sorted((root / "tests" / "fixtures" / "repeat-orders").glob("modified.json"))
    assert len(files) >= 8
    for f in files:
        assert load_trace(f)["format"] == "deltaframe.trace"

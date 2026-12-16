from __future__ import annotations

import copy
import json

import pytest

from deltaframe.runner import record_script
from deltaframe.schema import TraceValidationError, load_trace, validate_trace, write_json


@pytest.fixture
def trace(project):
    root = project(
        {
            "main.py": """
            def a():
                b(); b()
            def b():
                pass
            a()
            """
        }
    )
    return record_script(root, "main.py", include_git=False).trace


def broken(trace, mutate):
    t = copy.deepcopy(trace)
    mutate(t)
    return t


def assert_invalid(t, match):
    with pytest.raises(TraceValidationError) as info:
        validate_trace(t)
    assert any(match in p for p in info.value.problems), info.value.problems


def test_valid_trace_round_trips_through_disk(trace, tmp_path):
    p = write_json(trace, tmp_path / "t.json")
    assert load_trace(p) == trace


def test_rejects_non_object_and_wrong_format():
    assert_invalid([], "JSON object")
    assert_invalid({"format": "other"}, "'format'")


@pytest.mark.parametrize("version", [0, 2, 999])
def test_rejects_unsupported_schema_version(trace, version):
    assert_invalid(broken(trace, lambda t: t.update(schema_version=version)), "unsupported")


def test_rejects_non_integer_schema_version(trace):
    assert_invalid(broken(trace, lambda t: t.update(schema_version="1")), "integer")


@pytest.mark.parametrize("key", ["run", "status", "completeness", "functions", "invocations"])
def test_rejects_missing_sections(trace, key):
    assert_invalid(broken(trace, lambda t: t.pop(key)), key)


def test_rejects_negative_duration(trace):
    assert_invalid(broken(trace, lambda t: t["invocations"][1].update(duration_ns=-5)), "negative")


def test_rejects_dangling_function_reference(trace):
    assert_invalid(broken(trace, lambda t: t["invocations"][1].update(fn=99)), "function index")


def test_rejects_parent_that_is_not_earlier(trace):
    assert_invalid(broken(trace, lambda t: t["invocations"][1].update(parent=3)), "earlier")


def test_rejects_wrong_depth_for_parent(trace):
    assert_invalid(broken(trace, lambda t: t["invocations"][2].update(depth=5)), "depth")


def test_rejects_child_outside_parent_interval(trace):
    def mutate(t):
        t["invocations"][2]["duration_ns"] = t["invocations"][1]["duration_ns"] * 10 + 10**9

    assert_invalid(broken(trace, mutate), "ends after its parent")


def test_rejects_mismatched_aggregate_counts(trace):
    def mutate(t):
        t["aggregates"]["functions"]["main.py:b"]["calls"] = 7

    assert_invalid(broken(trace, mutate), "does not match")


def test_rejects_edges_to_unknown_functions(trace):
    def mutate(t):
        t["aggregates"]["edges"].append({"caller": None, "callee": "ghost.py:x", "calls": 1})

    assert_invalid(broken(trace, mutate), "unknown function")


def test_rejects_truncated_trace_claiming_completeness(trace):
    def mutate(t):
        t["completeness"].update(truncated=True, complete=True, dropped_invocations=3)

    assert_invalid(broken(trace, mutate), "cannot be marked complete")


def test_rejects_hidden_truncation(trace):
    def mutate(t):
        t["completeness"].update(dropped_invocations=3)  # truncated stays False

    assert_invalid(broken(trace, mutate), "truncated must be true")


def test_rejects_recorded_count_mismatch(trace):
    assert_invalid(broken(trace, lambda t: t["invocations"].pop()), "recorded_invocations")


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "C:\\Users\\me\\main.py", "C:/x.py", "../outside.py", ""]
)
def test_rejects_absolute_or_escaping_function_paths(trace, path):
    assert_invalid(broken(trace, lambda t: t["functions"][0].update(path=path)), "relative")


def test_rejects_duplicate_function_ids(trace):
    def mutate(t):
        t["functions"][1]["id"] = t["functions"][0]["id"]

    assert_invalid(broken(trace, mutate), "duplicated")


def test_rejects_booleans_posing_as_integers(trace):
    assert_invalid(broken(trace, lambda t: t["invocations"][0].update(start_ns=True)), "start_ns")


def test_load_rejects_oversized_file(trace, tmp_path):
    p = write_json(trace, tmp_path / "t.json")
    with pytest.raises(TraceValidationError, match="limit"):
        load_trace(p, max_bytes=100)


def test_load_rejects_malformed_json(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text('{"format": "deltaframe.trace", ', encoding="utf-8")
    with pytest.raises(TraceValidationError, match="not valid JSON"):
        load_trace(p)


def test_load_rejects_non_utf8(tmp_path):
    p = tmp_path / "bad.json"
    p.write_bytes(b"\xff\xfe\x00garbage")
    with pytest.raises(TraceValidationError, match="UTF-8"):
        load_trace(p)


def test_load_rejects_deep_nesting(tmp_path):
    p = tmp_path / "deep.json"
    p.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
    with pytest.raises(TraceValidationError):
        load_trace(p)


def test_load_missing_file(tmp_path):
    with pytest.raises(TraceValidationError, match="not found"):
        load_trace(tmp_path / "nope.json")


def test_write_json_refuses_to_overwrite(trace, tmp_path):
    p = write_json(trace, tmp_path / "t.json")
    with pytest.raises(FileExistsError):
        write_json(trace, p)
    write_json({"x": 1}, p, overwrite=True)
    assert json.loads(p.read_text()) == {"x": 1}


def test_error_message_lists_problems(trace):
    t = broken(trace, lambda t: t["invocations"][1].update(duration_ns=-1, status="weird"))
    with pytest.raises(TraceValidationError) as info:
        validate_trace(t, source="x.json")
    msg = str(info.value)
    assert msg.startswith("x.json: invalid trace")
    assert "negative" in msg and "status" in msg

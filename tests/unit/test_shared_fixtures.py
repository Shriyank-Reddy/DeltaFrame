"""Fixtures shared with the viewer's test suite, plus legacy v1 artifacts."""

from __future__ import annotations

import json

import pytest

from deltaframe.comparison import compare_traces
from deltaframe.schema import TraceValidationError, load_trace
from tests.conftest import EXAMPLES, REPO_ROOT

SHARED = REPO_ROOT / "tests" / "fixtures" / "shared"
LEGACY = REPO_ROOT / "tests" / "fixtures" / "legacy-v1" / "orders"
CASES = json.loads((SHARED / "cases.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["file"] for c in CASES])
def test_shared_trace_fixture(case):
    path = SHARED / case["file"]
    if case["valid"]:
        load_trace(path)
        return
    with pytest.raises(TraceValidationError) as info:
        load_trace(path)
    assert any(case["python_error"] in p for p in info.value.problems), info.value.problems


def test_legacy_v1_artifacts_still_load_and_compare():
    base = load_trace(LEGACY / "baseline.trace-v1.json")
    mod = load_trace(LEGACY / "modified.trace-v1.json")
    cmp = compare_traces(base, mod)
    [f] = [
        f
        for f in cmp["findings"]
        if f["function"] == "db.py:run_query" and f["kind"] == "call_count_increased"
    ]
    assert (f["evidence"]["baseline_calls"], f["evidence"]["modified_calls"]) == (2, 81)
    assert cmp["summary"]["verdict"] == "regression"


def test_demo_manifest_matches_the_committed_artifacts():
    import hashlib

    manifest = json.loads((EXAMPLES / "artifacts" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "deltaframe.demo-manifest"
    assert [s["id"] for s in manifest["scenarios"]] == ["orders", "pricing", "inventory"]
    for s in manifest["scenarios"]:
        assert s["same_example_output"] is True
        for name, meta in s["files"].items():
            data = (EXAMPLES / "artifacts" / s["id"] / name).read_bytes()
            assert hashlib.sha256(data).hexdigest() == meta["sha256"], (s["id"], name)
        cmp = json.loads((EXAMPLES / "artifacts" / s["id"] / "comparison.json").read_bytes())
        assert cmp["baseline"]["run_id"] == s["run_ids"]["baseline"]
        assert cmp["modified"]["run_id"] == s["run_ids"]["modified"]

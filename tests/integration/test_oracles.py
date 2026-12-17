"""Regression oracles: the three planted regressions and their controls, end to end.

Each side is recorded in a fresh interpreter through the CLI. The target programs' own
output is compared independently of the traces, and every focal finding is asserted with
its exact kind, direction, severity, function and evidence. Exit code 4 alone proves little.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES, REPO_ROOT

SCENARIOS = ("orders", "pricing", "inventory")


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "deltaframe", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def program_output(path: Path) -> str:
    proc = subprocess.run(
        [sys.executable, "main.py"], cwd=path, capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def record(scenario: str, side: str, out: Path) -> dict:
    proc = cli(
        "record",
        "--root",
        str(EXAMPLES / scenario / side),
        "--script",
        "main.py",
        "--out",
        str(out),
        "--label",
        side,
        "--no-git",
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(out.read_text(encoding="utf-8"))


def compare(base: Path, mod: Path, out: Path, *extra: str) -> tuple[dict, int, str]:
    proc = cli("compare", str(base), str(mod), "--out", str(out), "--force", *extra)
    assert proc.returncode in (0, 4, 5), proc.stderr
    return json.loads(out.read_text(encoding="utf-8")), proc.returncode, proc.stdout


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    d = tmp_path_factory.mktemp("oracles")
    paths = {}
    for scenario in SCENARIOS:
        for side in ("baseline", "modified"):
            p = d / f"{scenario}-{side}.json"
            record(scenario, side, p)
            paths[(scenario, side)] = p
    return d, paths


def only(cmp: dict, kind: str, function: str) -> dict:
    matches = [f for f in cmp["findings"] if f["kind"] == kind and f["function"] == function]
    assert len(matches) == 1, [(f["kind"], f["function"]) for f in cmp["findings"]]
    return matches[0]


def edge(cmp: dict, caller: str | None, callee: str) -> dict:
    [row] = [e for e in cmp["edges"] if e["caller"] == caller and e["callee"] == callee]
    return row


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_example_output_is_unchanged_by_the_regression(scenario):
    assert program_output(EXAMPLES / scenario / "baseline") == program_output(
        EXAMPLES / scenario / "modified"
    )


def test_orders_oracle(recordings):
    d, p = recordings
    cmp, code, text = compare(
        p["orders", "baseline"], p["orders", "modified"], d / "o.json", "--fail-on", "high"
    )
    assert code == 4
    f = only(cmp, "call_count_increased", "db.py:run_query")
    assert (f["severity"], f["direction"], f["confidence"]) == (
        "high",
        "regression",
        "deterministic",
    )
    assert f["inconclusive"] is False
    ev = f["evidence"]
    assert (ev["baseline_calls"], ev["modified_calls"], ev["additional_calls"]) == (2, 81, 79)
    assert ev["ratio"] == 40.5
    assert f["location"]["path"] == "db.py"
    assert f["rule"] == "added >= 10 calls and modified/baseline >= 5x"
    # The repeated calls come from a real caller edge: one query per order.
    caller = edge(cmp, "report.py:load_customer", "db.py:run_query")
    assert (caller["baseline_calls"], caller["modified_calls"], caller["status"]) == (
        0,
        80,
        "added",
    )
    assert edge(cmp, "report.py:build_report", "report.py:load_customer")["modified_calls"] == 80
    assert cmp["summary"]["verdict"] == "regression"
    assert cmp["summary"]["worst_regression_severity"] == "high"
    assert "40.5x" in text
    # It is the only non-informational finding.
    assert [x["function"] for x in cmp["findings"] if x["severity"] != "info"] == [
        "db.py:run_query"
    ]


def test_pricing_oracle(recordings):
    d, p = recordings
    cmp, code, _ = compare(
        p["pricing", "baseline"], p["pricing", "modified"], d / "p.json", "--fail-on", "high"
    )
    assert code == 4
    rules = only(cmp, "call_count_increased", "rules.py:parse_rules")
    assert rules["severity"] == "high" and rules["direction"] == "regression"
    assert (rules["evidence"]["baseline_calls"], rules["evidence"]["modified_calls"]) == (1, 60)
    rule = only(cmp, "call_count_increased", "rules.py:parse_rule")
    assert (rule["evidence"]["baseline_calls"], rule["evidence"]["modified_calls"]) == (6, 360)
    assert rule["severity"] == "high"
    assert edge(cmp, "pricing.py:get_rules", "rules.py:parse_rules")["modified_calls"] == 60


def test_inventory_oracle(recordings):
    d, p = recordings
    cmp, code, _ = compare(
        p["inventory", "baseline"], p["inventory", "modified"], d / "i.json", "--fail-on", "high"
    )
    assert code == 4
    f = only(cmp, "exception_introduced", "parsing.py:parse_quantity")
    assert (f["severity"], f["direction"]) == ("high", "regression")
    assert f["evidence"] == {
        "exception_type": "ValueError",
        "baseline_count": 0,
        "modified_count": 6,
    }
    # Total calls stay flat and the program still completes: an exception escaping a
    # function is not an uncaught program failure.
    assert cmp["summary"]["total_calls"] == {"baseline": 47, "modified": 47}
    assert cmp["baseline"]["outcome"] == cmp["modified"]["outcome"] == "completed"
    assert not [x for x in cmp["findings"] if x["kind"] == "outcome_changed"]
    assert not [x for x in cmp["findings"] if x["kind"].startswith("call_count")]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_saved_trace_against_itself_is_clean(recordings, scenario):
    d, p = recordings
    path = p[scenario, "modified"]
    cmp, code, _ = compare(
        path, path, d / f"self-{scenario}.json", "--fail-on", "low", "--fail-on-inconclusive"
    )
    assert code == 0
    assert cmp["findings"] == []
    assert cmp["summary"]["verdict"] == "no_regression"
    assert cmp["summary"]["same_recording"] is True


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_two_fresh_unchanged_runs_have_no_structural_regressions(recordings, scenario, tmp_path):
    d, p = recordings
    again = tmp_path / "again.json"
    record(scenario, "baseline", again)
    cmp, code, _ = compare(
        p[scenario, "baseline"],
        again,
        tmp_path / "c.json",
        "--fail-on",
        "medium",
        "--timing-threshold-ms",
        "1000000",
    )
    assert code == 0
    assert cmp["summary"]["identical_structure"] is True
    assert cmp["summary"]["same_recording"] is False
    assert cmp["summary"]["verdict"] == "no_regression"


def test_reversed_pairs_show_the_focal_finding_as_an_improvement(recordings):
    d, p = recordings
    orders, code, _ = compare(
        p["orders", "modified"],
        p["orders", "baseline"],
        d / "ro.json",
        "--fail-on",
        "low",
        "--timing-threshold-ms",
        "1000000",
    )
    assert code == 0
    f = only(orders, "call_count_decreased", "db.py:run_query")
    assert f["direction"] == "improvement" and f["severity"] == "info"
    assert (f["evidence"]["baseline_calls"], f["evidence"]["modified_calls"]) == (81, 2)

    inv, _, _ = compare(p["inventory", "modified"], p["inventory", "baseline"], d / "ri.json")
    f = only(inv, "exception_resolved", "parsing.py:parse_quantity")
    assert f["direction"] == "improvement"
    assert (f["evidence"]["baseline_count"], f["evidence"]["modified_count"]) == (6, 0)

    pricing, _, _ = compare(p["pricing", "modified"], p["pricing", "baseline"], d / "rp.json")
    assert only(pricing, "call_count_decreased", "rules.py:parse_rules")["direction"] == (
        "improvement"
    )


def test_comparison_json_is_deterministic_for_the_same_inputs(recordings):
    d, p = recordings
    a, b = d / "det-a.json", d / "det-b.json"
    compare(p["orders", "baseline"], p["orders", "modified"], a)
    compare(p["orders", "baseline"], p["orders", "modified"], b)
    assert a.read_bytes() == b.read_bytes()

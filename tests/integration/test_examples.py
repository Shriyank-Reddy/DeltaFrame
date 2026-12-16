"""End-to-end: run the real example programs through the CLI in fresh processes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES, REPO_ROOT


def cli(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "deltaframe", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def run_example(path: Path) -> str:
    proc = subprocess.run(
        [sys.executable, "main.py"], cwd=path, capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def record_pair(scenario: str, tmp_path: Path) -> tuple[Path, Path, subprocess.CompletedProcess]:
    base, mod = tmp_path / f"{scenario}-baseline.json", tmp_path / f"{scenario}-modified.json"
    for side, out in (("baseline", base), ("modified", mod)):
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
    cmp_path = tmp_path / f"{scenario}-comparison.json"
    proc = cli("compare", str(base), str(mod), "--out", str(cmp_path), "--fail-on", "high")
    return base, cmp_path, proc


def findings(cmp_path: Path, kind: str) -> list[dict]:
    data = json.loads(cmp_path.read_text(encoding="utf-8"))
    return [f for f in data["findings"] if f["kind"] == kind]


def test_orders_n_plus_one_is_detected_while_output_is_identical(tmp_path):
    scenario = EXAMPLES / "orders"
    assert run_example(scenario / "baseline") == run_example(scenario / "modified")

    _, cmp_path, proc = record_pair("orders", tmp_path)
    assert proc.returncode == 4, proc.stdout + proc.stderr  # --fail-on high tripped
    [f] = [
        f for f in findings(cmp_path, "call_count_increased") if f["function"] == "db.py:run_query"
    ]
    assert f["severity"] == "high"
    assert f["evidence"]["baseline_calls"] == 2
    # One query for the orders plus one per order (N_ORDERS = 80 in db.py).
    assert f["evidence"]["modified_calls"] == 81
    assert "run_query is called 81 times instead of 2" in proc.stdout


def test_pricing_repeated_parsing_is_detected(tmp_path):
    scenario = EXAMPLES / "pricing"
    assert run_example(scenario / "baseline") == run_example(scenario / "modified")
    _, cmp_path, proc = record_pair("pricing", tmp_path)
    assert proc.returncode == 4, proc.stdout + proc.stderr
    parse = [
        f
        for f in findings(cmp_path, "call_count_increased")
        if f["function"] == "rules.py:parse_rules"
    ]
    assert parse and parse[0]["severity"] == "high"
    assert parse[0]["evidence"]["baseline_calls"] == 1


def test_inventory_new_exception_is_detected(tmp_path):
    scenario = EXAMPLES / "inventory"
    assert run_example(scenario / "baseline") == run_example(scenario / "modified")
    _, cmp_path, proc = record_pair("inventory", tmp_path)
    assert proc.returncode == 4, proc.stdout + proc.stderr
    exc = findings(cmp_path, "exception_introduced")
    assert any(
        f["function"] == "parsing.py:parse_quantity"
        and f["evidence"]["exception_type"] == "ValueError"
        for f in exc
    )


def test_identical_versions_compare_clean(tmp_path):
    base = tmp_path / "a.json"
    again = tmp_path / "b.json"
    for out in (base, again):
        proc = cli(
            "record",
            "--root",
            str(EXAMPLES / "orders" / "baseline"),
            "--script",
            "main.py",
            "--out",
            str(out),
            "--no-git",
        )
        assert proc.returncode == 0, proc.stderr
    proc = cli("compare", str(base), str(again), "--fail-on", "low", "--timing-threshold-ms", "1e9")
    assert proc.returncode == 0, proc.stdout
    assert "identical" in proc.stdout


def test_cli_inspect_and_validate(tmp_path):
    base, _, _ = record_pair("orders", tmp_path)
    proc = cli("inspect", str(base), "--tree")
    assert proc.returncode == 0, proc.stderr
    assert "db.py:run_query" in proc.stdout
    assert "complete" in proc.stdout
    proc = cli("validate", str(base))
    assert proc.returncode == 0 and "valid" in proc.stdout


def test_cli_failed_target_writes_trace_and_exits_3(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "main.py").write_text("def main():\n    raise KeyError('k')\nmain()\n")
    out = tmp_path / "t.json"
    proc = cli("record", "--root", str(root), "--script", "main.py", "--out", str(out), "--no-git")
    assert proc.returncode == 3
    assert "KeyError" in proc.stderr
    data = json.loads(out.read_text())
    assert data["status"]["outcome"] == "exception"


@pytest.mark.parametrize(
    "args",
    [
        ["record", "--root", "does-not-exist", "--script", "main.py", "--out", "x.json"],
        ["compare", "missing-a.json", "missing-b.json"],
        ["inspect", "missing.json"],
    ],
)
def test_cli_usage_errors_exit_2(args, tmp_path):
    proc = cli(*args, cwd=tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr


def test_cli_refuses_to_overwrite_without_force(tmp_path):
    out = tmp_path / "exists.json"
    out.write_text("{}")
    proc = cli(
        "record",
        "--root",
        str(EXAMPLES / "orders" / "baseline"),
        "--script",
        "main.py",
        "--out",
        str(out),
    )
    assert proc.returncode == 2
    assert out.read_text() == "{}"


def test_cli_rejects_invalid_trace_with_clear_message(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"format": "deltaframe.trace", "schema_version": 42}))
    proc = cli("validate", str(bad))
    assert proc.returncode == 2
    assert "unsupported schema_version 42" in proc.stderr


def test_cli_passes_script_arguments(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "main.py").write_text("import sys\nassert sys.argv[1:] == ['--n', '3'], sys.argv\n")
    out = tmp_path / "t.json"
    proc = cli(
        "record",
        "--root",
        str(root),
        "--script",
        "main.py",
        "--out",
        str(out),
        "--no-git",
        "--",
        "--n",
        "3",
    )
    assert proc.returncode == 0, proc.stderr

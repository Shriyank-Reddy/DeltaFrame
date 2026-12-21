"""Advisory call-volume findings: excessive_new_function_calls and total_calls_increased.

Every scenario records real programs (or uses committed real recordings); nothing here is a
hand-written finding. Advisory findings must never change the verdict, the worst
regression severity or --fail-on.
"""

from __future__ import annotations

import copy
import json
import textwrap
from pathlib import Path

import pytest

from deltaframe.cli import main as cli_main
from deltaframe.comparison import Thresholds, compare_traces
from deltaframe.repeats import RepeatRuns
from deltaframe.runner import record_script
from deltaframe.schema import load_trace

REPO = Path(__file__).resolve().parents[2]
ADVISORY_KINDS = {"excessive_new_function_calls", "total_calls_increased"}
# Wall time depends on the machine, and a slow run adds a (low) timing finding that counts
# toward the verdict. Tests of structural verdicts switch timing findings off.
NO_TIMING = Thresholds(timing_min_absolute_ns=10**12)


def record(tmp_path: Path, name: str, source: str, args: tuple[str, ...] = ()) -> dict:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "main.py").write_text(textwrap.dedent(source), encoding="utf-8")
    result = record_script(root, "main.py", list(args), include_git=False, label=name)
    assert result.trace["status"]["outcome"] == "completed"
    return result.trace


def advisory(cmp: dict) -> dict[str, dict]:
    out = {}
    for f in cmp["findings"]:
        if f["kind"] in ADVISORY_KINDS:
            assert f.get("advisory") is True
            assert f["confidence"] == "heuristic"
            out[f"{f['kind']}|{f['function']}"] = f
    return out


def assert_never_gates(cmp: dict) -> None:
    s = cmp["summary"]
    gating = [
        f
        for f in cmp["findings"]
        if f["direction"] == "regression" and not f.get("advisory") and not f["inconclusive"]
    ]
    expected = min(
        (["critical", "high", "medium", "low", "info"].index(f["severity"]) for f in gating),
        default=None,
    )
    worst = s["worst_regression_severity"]
    assert (
        None if worst is None else ["critical", "high", "medium", "low", "info"].index(worst)
    ) == expected


# ------------------------------------------------------------ the real workloads


def test_new_lookup_function_with_14770_calls(tmp_path):
    work = REPO / "benchmarks" / "workloads"
    b = record_script(work / "large_baseline", "main.py", include_git=False).trace
    m = record_script(work / "large_modified", "main.py", include_git=False).trace
    cmp = compare_traces(b, m, NO_TIMING)
    adv = advisory(cmp)
    f = adv["excessive_new_function_calls|main.py:lookup"]
    ev = f["evidence"]
    assert ev["baseline_calls"] == 0 and ev["modified_calls"] == 14_770
    assert ev["additional_calls"] == 14_770 and ev["relative_change"] is None
    assert ev["share_of_call_growth"] == 1.0
    assert ev["callers"][0]["caller"] == "main.py:process_record"
    assert ev["callers"][0]["calls"] == 14_770
    assert ev["callers"][0]["caller_calls_baseline"] == ev["callers"][0]["caller_calls_modified"]
    assert f["severity"] == "medium" and not f["inconclusive"]
    total = adv["total_calls_increased|None"]
    assert total["evidence"]["additional_calls"] == 14_770
    assert total["evidence"]["top_contributors"][0]["function"] == "main.py:lookup"
    assert total["severity"] == "low"
    # The gap is now visible, but still advisory: no gating regression.
    assert cmp["summary"]["verdict"] == "no_regression"
    assert cmp["summary"]["worst_regression_severity"] is None
    assert cmp["summary"]["advisory_findings"] == 2
    assert cmp["summary"]["worst_advisory_severity"] == "medium"


def test_validator_refactor_with_6066_extra_calls():
    fx = REPO / "tests" / "fixtures" / "validator-refactor"
    cmp = compare_traces(load_trace(fx / "baseline.json"), load_trace(fx / "modified.json"))
    adv = advisory(cmp)
    total = adv["total_calls_increased|None"]["evidence"]
    assert (total["baseline_calls"], total["modified_calls"]) == (7990, 14056)
    assert total["additional_calls"] == 6066
    assert total["calls_in_new_functions"] == 5933
    assert total["calls_added_to_existing_functions"] == 192
    assert adv["total_calls_increased|None"]["severity"] == "low"
    assert adv["excessive_new_function_calls|dfcore/schema.py:_is_count"]["severity"] == "low"
    assert adv["excessive_new_function_calls|dfcore/schema.py:_in"]["severity"] == "low"
    assert {f["severity"] for f in adv.values()} == {"low"}
    assert_never_gates(cmp)


# ------------------------------------------------------------ controls

EXTRACTION_BASE = """
def report(rows):
    out = []
    for r in rows:
        out.append(r.strip().lower().replace("-", "_"))
    return out

report([f"Row-{i} " for i in range(3000)])
"""

EXTRACTION_MOD = """
def _normalize(r):
    return r.strip().lower().replace("-", "_")

def report(rows):
    return [_normalize(r) for r in rows]

report([f"Row-{i} " for i in range(3000)])
"""


def test_harmless_helper_extraction_is_advisory_low_only(tmp_path):
    cmp = compare_traces(
        record(tmp_path, "base", EXTRACTION_BASE), record(tmp_path, "mod", EXTRACTION_MOD)
    )
    adv = advisory(cmp)
    helper = adv["excessive_new_function_calls|main.py:_normalize"]
    assert helper["evidence"]["modified_calls"] == 3000
    assert helper["evidence"]["pattern"] == "new_work_or_extraction"
    assert all(f["severity"] in ("low", "info") for f in adv.values())
    # No structural regression at all. The single-run timing rule may report the recorder's
    # own overhead for 3,000 extra calls (about 4 us each) as a low, unconfirmed slowdown;
    # that rule is capped at low, so the worst gating severity is at most low.
    structural = [
        f
        for f in cmp["findings"]
        if f["direction"] == "regression" and not f.get("advisory") and "time" not in f["kind"]
    ]
    assert structural == []
    assert cmp["summary"]["worst_regression_severity"] in (None, "low")


def test_extraction_never_trips_fail_on(tmp_path):
    for name, src in (("base", EXTRACTION_BASE), ("mod", EXTRACTION_MOD)):
        root = tmp_path / name
        root.mkdir()
        (root / "main.py").write_text(textwrap.dedent(src), encoding="utf-8")
        assert (
            cli_main(["record", "--root", str(root), "--script", "main.py",
                      "--out", str(tmp_path / f"{name}.json"), "--no-git"])
            == 0
        )  # fmt: skip
    code = cli_main(
        ["compare", str(tmp_path / "base.json"), str(tmp_path / "mod.json"),
         "--fail-on", "medium", "--out", str(tmp_path / "c.json")]
    )  # fmt: skip
    assert code == 0
    assert (
        json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))["summary"][
            "advisory_findings"
        ]
        >= 1
    )


RENAME_BASE = """
def process_item(i):
    return i * 2

def run():
    return sum(process_item(i) for i in range(2500))

run()
"""


def test_renamed_function_is_not_new_work(tmp_path):
    cmp = compare_traces(
        record(tmp_path, "base", RENAME_BASE),
        record(tmp_path, "mod", RENAME_BASE.replace("process_item", "handle_item")),
    )
    kinds = {f["kind"] for f in cmp["findings"]}
    assert "possible_rename" in kinds
    assert not advisory(cmp)  # neither the renamed function nor the total call count
    assert cmp["summary"]["total_calls"]["baseline"] == cmp["summary"]["total_calls"]["modified"]


def test_function_replacing_removed_code_is_info(tmp_path):
    base = RENAME_BASE
    mod = RENAME_BASE.replace(
        "def process_item(i):\n    return i * 2",
        "def double(i):\n    return i + i",
    ).replace("process_item(i)", "double(i)")
    # Rename heuristics need equal callers and counts; make the counts differ slightly so
    # the replacement rule (removed functions in the same file) is what explains it.
    mod = mod.replace("range(2500)", "range(2400)")
    cmp = compare_traces(record(tmp_path, "base", base), record(tmp_path, "mod", mod))
    f = advisory(cmp)["excessive_new_function_calls|main.py:double"]
    assert f["severity"] == "info"
    assert f["evidence"]["pattern"] == "replaces_removed_functions"
    assert f["evidence"]["removed_functions_in_same_file"][0]["function"] == "main.py:process_item"


def test_identical_executions_produce_no_advisory_findings(tmp_path):
    work = REPO / "benchmarks" / "workloads" / "large_modified"
    a = record_script(work, "main.py", include_git=False).trace
    b = record_script(work, "main.py", include_git=False).trace
    cmp = compare_traces(a, b)
    assert not advisory(cmp)
    assert cmp["summary"]["advisory_findings"] == 0


def test_zero_baseline_counts(tmp_path):
    work = REPO / "benchmarks" / "workloads"
    b = record_script(work / "large_baseline", "main.py", include_git=False).trace
    m = record_script(work / "large_modified", "main.py", include_git=False).trace
    empty = copy.deepcopy(b)
    empty["aggregates"]["functions"] = {}
    empty["aggregates"]["edges"] = []
    empty["aggregates"]["totals"]["calls"] = 0
    empty["functions"] = []
    cmp = compare_traces(empty, m)  # no division by zero, no total finding
    adv = advisory(cmp)
    assert "total_calls_increased|None" not in adv
    lookup = adv["excessive_new_function_calls|main.py:lookup"]
    assert lookup["evidence"]["relative_change"] is None
    assert lookup["evidence"]["relative_change_text"] == "n/a (baseline is 0)"
    # Both sides empty: nothing at all.
    assert not advisory(compare_traces(empty, copy.deepcopy(empty)))


THREADED = """
import threading

def background(n):
    return sum(range(n))

def lookup(i):
    return i % 7

def main(n):
    t = threading.Thread(target=background, args=(10,))
    t.start(); t.join()
    return sum(lookup(i) for i in range(n))

main({n})
"""


def test_incomplete_recordings_make_advisory_findings_inconclusive(tmp_path):
    base = record(tmp_path, "base", "def main():\n    return 1\nmain()\n")
    mod = record(tmp_path, "mod", THREADED.format(n=3000))
    assert mod["completeness"]["foreign_thread_events"] > 0
    cmp = compare_traces(base, mod)
    total = advisory(cmp)["total_calls_increased|None"]
    assert total["inconclusive"] and "foreign_threads" in total["inconclusive_reasons"]
    # The new main-thread function is not one of the threaded functions: still conclusive.
    assert not advisory(cmp)["excessive_new_function_calls|main.py:lookup"]["inconclusive"]
    # Inconclusive advisories do not count towards the worst advisory severity.
    assert cmp["summary"]["worst_advisory_severity"] == "low"


VARIABLE = """
import sys

def item(i):
    return i

def main(n):
    return sum(item(i) for i in range(n))

main(int(sys.argv[1]))
"""


def test_variable_workloads_across_repeated_runs_are_inconclusive(tmp_path):
    bs = [record(tmp_path, f"b{i}", VARIABLE.replace("item", "old"), ("100",)) for i in range(2)]
    ms = [record(tmp_path, f"m{i}", VARIABLE, (str(n),)) for i, n in enumerate((3000, 3500))]
    runs = RepeatRuns(bs, ms, warmups=0, orders=["AB", "BA"])
    cmp = compare_traces(bs[0], ms[0], repeats=runs)
    adv = advisory(cmp)
    assert adv["total_calls_increased|None"]["inconclusive"]
    assert "varies_between_runs" in adv["total_calls_increased|None"]["inconclusive_reasons"]
    assert (
        "varies_between_runs"
        in adv["excessive_new_function_calls|main.py:item"]["inconclusive_reasons"]
    )
    # A stable workload repeated: conclusive.
    ms2 = [record(tmp_path, f"s{i}", VARIABLE, ("3000",)) for i in range(2)]
    stable = compare_traces(
        bs[0], ms2[0], repeats=RepeatRuns(bs, ms2, warmups=0, orders=["AB", "BA"])
    )
    assert not advisory(stable)["total_calls_increased|None"]["inconclusive"]


# ------------------------------------------------------------ preserved behavior


@pytest.mark.parametrize("scenario", ["orders", "pricing", "inventory"])
def test_original_examples_are_unchanged(scenario):
    art = REPO / "examples" / "artifacts" / scenario
    cmp = compare_traces(
        load_trace(art / "baseline.trace-v1.json"), load_trace(art / "modified.trace-v1.json")
    )
    committed = json.loads((art / "comparison.json").read_text(encoding="utf-8"))
    assert not advisory(cmp)

    def key(c):
        return sorted(
            (f["kind"], f["function"], f["severity"], json.dumps(f["evidence"], sort_keys=True))
            for f in c["findings"]
            if "time" not in f["kind"]
        )

    assert key(cmp) == key(committed)
    assert cmp["summary"]["verdict"] == committed["summary"]["verdict"] == "regression"
    assert cmp["summary"]["worst_regression_severity"] == "high"


def test_thresholds_are_configurable_and_recorded():
    fx = REPO / "tests" / "fixtures" / "validator-refactor"
    b, m = load_trace(fx / "baseline.json"), load_trace(fx / "modified.json")
    strict = compare_traces(
        b, m, Thresholds(new_function_min_calls=2500, total_calls_min_added=7000)
    )
    adv = advisory(strict)
    assert set(adv) == {"excessive_new_function_calls|dfcore/schema.py:_is_count"}
    assert strict["thresholds"]["new_function_min_calls"] == 2500
    assert strict["thresholds"]["total_calls_min_added"] == 7000

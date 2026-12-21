"""Generate the demo artifacts by actually running the examples.

    python scripts/generate_demo_artifacts.py --out out/demo-artifacts   # review first
    python scripts/generate_demo_artifacts.py --replace                  # update examples/artifacts

Every value in the output comes from real executions on the machine running this script.
For each scenario it

1. runs ``python main.py`` for both versions in fresh interpreters and compares their
   stdout byte for byte (only the resulting boolean is stored, never the output);
2. records both versions with ``deltaframe record`` in fresh interpreters;
3. compares the two traces and writes ``comparison.json`` and ``comparison.md``;
4. lists every file with its SHA-256 in ``manifest.json``, which the viewer's build sync
   checks before copying anything into the public demo.

Timings differ from run to run and machine to machine; call counts, call paths and
exceptions are deterministic for these examples. The "curated context" entries are
hand-written explanations of the planted regressions, stored separately from detected facts.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from deltaframe import __version__
from deltaframe.comparison import compare_traces
from deltaframe.reporting import render_comparison_markdown
from deltaframe.schema import load_trace, write_json, write_text

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "examples"
ARTIFACTS = EXAMPLES / "artifacts"
MANIFEST_FORMAT = "deltaframe.demo-manifest"

# The public demo is exactly these scenarios. Order is display order.
SCENARIOS: dict[str, dict[str, str]] = {
    "orders": {
        "title": "Orders: one query per order (SQLite N+1)",
        "focal_function": "db.py:run_query",
        # What one call of the growing caller stands for in this example (it is called once
        # per order). The rate itself is measured; this word is the example's design.
        "caller_unit": "order",
        # Plain words for the beginner headline: run_query issues one SQL statement per call,
        # and the program's output is a report.
        "calls_noun": "database queries",
        "output_noun": "report",
        "curated_context": (
            "The modified report looks up each order's customer with its own query "
            "(report.py:load_customer) instead of loading all customers once. This is the "
            "classic N+1 query pattern, planted deliberately in this example. In arbitrary "
            "projects a call-count increase alone does not prove an N+1."
        ),
    },
    "pricing": {
        "title": "Pricing: dropped cache, rules re-parsed per line",
        "focal_function": "rules.py:parse_rules",
        "curated_context": (
            "The modified pricing.get_rules no longer caches the parsed rule table, so "
            "the rules are parsed again for every order line. Prices are unchanged."
        ),
    },
    "inventory": {
        "title": "Inventory: new escaping exception, same call count",
        "focal_function": "parsing.py:parse_quantity",
        "curated_context": (
            "The modified parser converts quantities with int() and lets ValueError escape "
            "for malformed rows; stock.load_records catches it and skips the row. The "
            "program still completes and total calls stay the same."
        ),
    },
}
FILES = ("baseline.trace-v1.json", "modified.trace-v1.json", "comparison.json", "comparison.md")


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=300, check=False)


def _same_output(scenario: str) -> bool:
    outputs = []
    for side in ("baseline", "modified"):
        proc = _run([sys.executable, "main.py"], EXAMPLES / scenario / side)
        if proc.returncode != 0:
            raise RuntimeError(f"{scenario}/{side}: main.py exited with {proc.returncode}")
        outputs.append(proc.stdout)
    return outputs[0] == outputs[1]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(out_root: Path) -> dict:
    scenarios = []
    for scenario, meta in SCENARIOS.items():
        out = out_root / scenario
        out.mkdir(parents=True)
        same = _same_output(scenario)
        traces = {}
        for side in ("baseline", "modified"):
            path = out / f"{side}.trace-v1.json"
            proc = _run(
                [
                    sys.executable,
                    "-m",
                    "deltaframe",
                    "record",
                    "--root",
                    str(EXAMPLES / scenario / side),
                    "--script",
                    "main.py",
                    "--out",
                    str(path),
                    "--label",
                    side,
                    "--no-git",
                ],
                REPO,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"{scenario}/{side}: record failed\n{proc.stderr.decode()}")
            traces[side] = load_trace(path)
        cmp = compare_traces(traces["baseline"], traces["modified"])
        write_json(cmp, out / "comparison.json")
        write_text(render_comparison_markdown(cmp) + "\n", out / "comparison.md")
        s = cmp["summary"]
        print(
            f"{scenario:<10} verdict={s['verdict']} worst={s['worst_regression_severity']}"
            f" calls {s['total_calls']['baseline']} -> {s['total_calls']['modified']}"
            f" same_output={same}"
        )
        scenarios.append(
            {
                "id": scenario,
                "title": meta["title"],
                "files": {
                    name: {"sha256": _sha256(out / name), "bytes": (out / name).stat().st_size}
                    for name in FILES
                },
                "run_ids": {
                    "baseline": traces["baseline"]["run"]["id"],
                    "modified": traces["modified"]["run"]["id"],
                },
                "same_example_output": same,
                "output_check": "stdout of `python main.py` for both versions, run in fresh "
                "interpreters, compared byte for byte",
                "curated": {
                    "focal_function": meta["focal_function"],
                    "context": meta["curated_context"],
                    **{
                        k: meta[k]
                        for k in ("caller_unit", "calls_noun", "output_noun")
                        if k in meta
                    },
                },
            }
        )
    manifest = {
        "format": MANIFEST_FORMAT,
        "version": 1,
        "generated_at": datetime.now(UTC).date().isoformat(),
        "generator": {"deltaframe": __version__, "script": "scripts/generate_demo_artifacts.py"},
        "environment": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "system": platform.system(),
            "machine": platform.machine(),
        },
        "scenarios": scenarios,
    }
    write_json(manifest, out_root / "manifest.json")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", help="new or empty directory to write the artifacts into")
    group.add_argument(
        "--replace",
        action="store_true",
        help=f"regenerate {ARTIFACTS.relative_to(REPO)} (written to a temporary directory "
        "first, then swapped in only if every scenario succeeded)",
    )
    args = ap.parse_args()
    if args.out:
        out_root = Path(args.out)
        if out_root.exists() and any(out_root.iterdir()):
            ap.error(f"{out_root} is not empty; choose a new directory")
        out_root.mkdir(parents=True, exist_ok=True)
        generate(out_root)
        print(f"wrote {out_root}")
        return 0
    with tempfile.TemporaryDirectory(dir=EXAMPLES, prefix=".artifacts-") as tmp:
        staged = Path(tmp) / "artifacts"
        staged.mkdir()
        generate(staged)
        backup = Path(tmp) / "previous"
        if ARTIFACTS.exists():
            ARTIFACTS.rename(backup)
        try:
            staged.rename(ARTIFACTS)
        except OSError:
            if backup.exists():
                backup.rename(ARTIFACTS)
            raise
        shutil.rmtree(backup, ignore_errors=True)
    print(f"replaced {ARTIFACTS.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

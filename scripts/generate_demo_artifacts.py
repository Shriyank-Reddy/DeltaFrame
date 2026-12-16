"""Regenerate the demo artifacts in examples/artifacts/ by actually running the examples.

    python scripts/generate_demo_artifacts.py

Every value in the output comes from real executions on the machine running this script.
Timings will differ from run to run and machine to machine; call counts, call paths and
exceptions are deterministic for these examples.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from deltaframe.comparison import compare_traces
from deltaframe.reporting import render_comparison_markdown
from deltaframe.schema import load_trace, write_json

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "examples"
SCENARIOS = ("orders", "pricing", "inventory")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(EXAMPLES / "artifacts"))
    args = ap.parse_args()
    out_root = Path(args.out)
    for scenario in SCENARIOS:
        out = out_root / scenario
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        traces = {}
        for side in ("baseline", "modified"):
            # One fresh process per recording, exactly like the CLI, so neither side
            # benefits from modules the other already imported.
            path = out / f"{side}.trace-v1.json"
            proc = subprocess.run(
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
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                print(f"{scenario}/{side}: record failed\n{proc.stderr}", file=sys.stderr)
                return 1
            traces[side] = load_trace(path)
        cmp = compare_traces(traces["baseline"], traces["modified"])
        write_json(cmp, out / "comparison.json")
        (out / "comparison.md").write_text(render_comparison_markdown(cmp) + "\n", "utf-8")
        s = cmp["summary"]
        print(
            f"{scenario:<10} worst={s['worst_regression_severity']}"
            f" calls {s['total_calls']['baseline']} -> {s['total_calls']['modified']}"
            f" findings={sum(s['findings_by_severity'].values())}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Probe used by make_refactor_repo.py: validate and compare the legacy example traces.

It exercises the copied DeltaFrame core (`dfcore`) the same way at every revision, so a
comparison of two revisions shows how the refactored validation and comparison code behaves.
"""

import json
from pathlib import Path

from dfcore.comparison import compare_traces
from dfcore.schema import validate_trace

ART = Path(__file__).with_name("artifacts")


def load(scenario, side):
    trace = json.loads((ART / scenario / f"{side}.trace-v1.json").read_text(encoding="utf-8"))
    validate_trace(trace)
    return trace


def main():
    for scenario in ("orders", "pricing", "inventory"):
        result = compare_traces(load(scenario, "baseline"), load(scenario, "modified"))
        print(scenario, result["summary"]["worst_regression_severity"])


if __name__ == "__main__":
    main()

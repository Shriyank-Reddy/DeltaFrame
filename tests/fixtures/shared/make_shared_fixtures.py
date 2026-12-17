"""Write the shared trace fixtures used by both the Python and the TypeScript test suites.

    python tests/fixtures/shared/make_shared_fixtures.py

`valid-small.json` is a real recording of `program/main.py`. Each invalid file is that trace
with one deliberate defect; `cases.json` lists every file with the expected verdict and a
phrase the Python validator's message must contain. The viewer must reject the same files.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from deltaframe.runner import record_script
from deltaframe.schema import validate_trace

HERE = Path(__file__).resolve().parent


def write(name: str, data: object) -> None:
    (HERE / name).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    trace = record_script(HERE / "program", "main.py", include_git=False, label="fixture").trace
    validate_trace(trace)
    write("valid-small.json", trace)
    cases = [{"file": "valid-small.json", "kind": "trace", "valid": True, "python_error": None}]

    def bad(name, error, mutate):
        t = copy.deepcopy(trace)
        mutate(t)
        write(name, t)
        cases.append({"file": name, "kind": "trace", "valid": False, "python_error": error})

    inv = trace["invocations"]
    bad("invalid-format.json", "'format' must be", lambda t: t.update(format="other"))
    bad("invalid-version.json", "unsupported schema_version", lambda t: t.update(schema_version=2))
    bad("invalid-outcome-list.json", "status.outcome", lambda t: t["status"].update(outcome=[]))
    bad("invalid-bool-fn.json", ".fn must reference", lambda t: t["invocations"][0].update(fn=True))
    bad("invalid-parent.json", "earlier invocation", lambda t: t["invocations"][1].update(parent=5))
    bad("invalid-depth.json", "parent depth + 1", lambda t: t["invocations"][1].update(depth=4))
    bad(
        "invalid-negative-duration.json",
        "negative",
        lambda t: t["invocations"][len(inv) - 1].update(duration_ns=-1),
    )
    bad("invalid-missing-totals.json", "aggregates.totals", lambda t: t["aggregates"].pop("totals"))
    bad(
        "invalid-absolute-path.json",
        "path",
        lambda t: t["functions"][0].update(path="/home/user/main.py"),
    )
    bad(
        "invalid-duplicate-function.json",
        "duplicated",
        lambda t: t["functions"].append(dict(t["functions"][0])),
    )
    bad(
        "invalid-recorded-count.json",
        "recorded_invocations",
        lambda t: t["completeness"].update(recorded_invocations=len(inv) + 1),
    )
    bad(
        "invalid-child-outside-parent.json",
        "ends after its parent",
        lambda t: t["invocations"][1].update(duration_ns=t["invocations"][0]["duration_ns"] * 10),
    )
    write("cases.json", {"cases": cases})
    print(f"wrote {len(cases)} fixtures")


if __name__ == "__main__":
    main()

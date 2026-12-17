"""Assert the behavioral contract on freshly produced example comparisons.

    python scripts/check_evidence.py OUT_DIR

OUT_DIR must contain orders-comparison.json, pricing-comparison.json and
inventory-comparison.json (as written by the CI job). Exits 1 with a message per broken
expectation. The expected values are the regressions planted in examples/; they are checked
here, never written into the comparisons.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def finding(cmp: dict, kind: str, function: str) -> dict | None:
    return next(
        (f for f in cmp["findings"] if f["kind"] == kind and f["function"] == function), None
    )


def edge(cmp: dict, caller: str, callee: str) -> tuple[int, int] | None:
    for e in cmp["edges"]:
        if e["caller"] == caller and e["callee"] == callee:
            return e["baseline_calls"], e["modified_calls"]
    return None


def check(out: Path) -> list[str]:
    problems: list[str] = []

    def expect(cond: bool, msg: str) -> None:
        if not cond:
            problems.append(msg)

    load = lambda name: json.loads((out / f"{name}-comparison.json").read_text(encoding="utf-8"))  # noqa: E731

    orders = load("orders")
    f = finding(orders, "call_count_increased", "db.py:run_query")
    expect(f is not None, "orders: no call_count_increased finding for db.py:run_query")
    if f:
        ev = f["evidence"]
        expect((ev["baseline_calls"], ev["modified_calls"]) == (2, 81), f"orders: run_query {ev}")
        expect(ev["additional_calls"] == 79 and ev["ratio"] == 40.5, f"orders: run_query {ev}")
        expect(f["severity"] == "high" and not f["inconclusive"], f"orders: {f['severity']}")
    expect(
        edge(orders, "report.py:load_customer", "db.py:run_query") == (0, 80),
        "orders: caller edge report.py:load_customer -> db.py:run_query is not 0 -> 80",
    )
    expect(orders["summary"]["verdict"] == "regression", "orders: verdict is not regression")

    pricing = load("pricing")
    for fn, calls in (("rules.py:parse_rules", (1, 60)), ("rules.py:parse_rule", (6, 360))):
        f = finding(pricing, "call_count_increased", fn)
        expect(f is not None, f"pricing: no call_count_increased finding for {fn}")
        if f:
            got = (f["evidence"]["baseline_calls"], f["evidence"]["modified_calls"])
            expect(got == calls, f"pricing: {fn} {got} != {calls}")
            expect(f["severity"] == "high", f"pricing: {fn} severity {f['severity']}")

    inventory = load("inventory")
    f = finding(inventory, "exception_introduced", "parsing.py:parse_quantity")
    expect(f is not None, "inventory: no exception_introduced finding for parse_quantity")
    if f:
        ev = f["evidence"]
        expect(
            (ev["exception_type"], ev["baseline_count"], ev["modified_count"])
            == ("ValueError", 0, 6),
            f"inventory: {ev}",
        )
    expect(
        inventory["summary"]["total_calls"] == {"baseline": 47, "modified": 47},
        f"inventory: total calls {inventory['summary']['total_calls']}",
    )
    expect(
        inventory["baseline"]["outcome"] == inventory["modified"]["outcome"] == "completed",
        "inventory: the program no longer completes",
    )
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    problems = check(Path(argv[0]))
    for p in problems:
        print(f"::error::{p}")
    if not problems:
        print(
            "evidence: orders 2->81 (+79, 40.5x, high, caller edge 0->80); pricing 1->60 and "
            "6->360; inventory ValueError 0->6 with 47->47 calls, completed"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

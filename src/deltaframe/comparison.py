"""Deterministic comparison of two validated traces.

Every finding is derived from values present in the two traces and carries those values
as evidence. The rules and severity thresholds are documented in ``docs/comparison.md``
and are intentionally simple enough to verify by hand.

Structural facts (which functions ran, who called whom, how many times, how deep, which
exceptions escaped) are deterministic for deterministic programs and are reported with
full severity. Timing facts come from one instrumented run per side; they are reported
as *unconfirmed* and their severity is capped at ``low``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

COMPARISON_FORMAT = "deltaframe.comparison"
COMPARISON_SCHEMA_VERSION = 1

SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")
_SEV_RANK = {s: i for i, s in enumerate(SEVERITY_ORDER)}

# Timing thresholds: both must be exceeded before a timing change is reported at all.
TIMING_MIN_RELATIVE = 0.5  # +/-50 %
TIMING_MIN_ABSOLUTE_NS = 5_000_000  # 5 ms
# Rename heuristics compare every removed function with every added one; bound the work.
MAX_RENAME_PAIRS = 250_000


@dataclass(frozen=True)
class Thresholds:
    timing_min_relative: float = TIMING_MIN_RELATIVE
    timing_min_absolute_ns: int = TIMING_MIN_ABSOLUTE_NS


def _ratio(base: int, mod: int) -> float | None:
    """Relative change (mod - base) / base, or None when the baseline is zero."""
    if base == 0:
        return None
    return (mod - base) / base


def _pct(r: float | None) -> str:
    return "n/a (baseline is 0)" if r is None else f"{r * 100:+.1f}%"


def _finding_id(kind: str, subject: str) -> str:
    return hashlib.sha256(f"{kind}|{subject}".encode()).hexdigest()[:12]


def _call_increase_severity(base: int, mod: int) -> tuple[str, str]:
    added = mod - base
    ratio = mod / base
    if added >= 10 and ratio >= 5:
        return "high", "added >= 10 calls and modified/baseline >= 5x"
    if added >= 3 and ratio >= 2:
        return "medium", "added >= 3 calls and modified/baseline >= 2x"
    return "low", "call count increased below the medium threshold"


def _depth_severity(base: int, mod: int) -> tuple[str, str]:
    if mod - base >= 10:
        return "medium", "maximum call depth grew by >= 10 frames"
    return "low", "maximum call depth grew by fewer than 10 frames"


def _function_meta(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["id"]: f for f in trace["functions"]}


def _edges(trace: dict[str, Any]) -> dict[tuple[str | None, str], int]:
    return {(e["caller"], e["callee"]): e["calls"] for e in trace["aggregates"]["edges"]}


def _run_summary(trace: dict[str, Any]) -> dict[str, Any]:
    run, status, comp = trace["run"], trace["status"], trace["completeness"]
    totals = trace["aggregates"]["totals"]
    return {
        "run_id": run.get("id"),
        "label": run.get("label"),
        "script": run["script"],
        "python": run["python"]["version"],
        "git": run.get("git"),
        "outcome": status["outcome"],
        "exit_code": status.get("exit_code"),
        "exception_type": status.get("exception_type"),
        "wall_duration_ns": status["wall_duration_ns"],
        "complete": comp["complete"],
        "truncated": comp["truncated"],
        "totals": totals,
    }


def _location(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    if meta is None:
        return None
    return {"path": meta["path"], "line": meta["first_line"], "qualname": meta["qualname"]}


def compare_traces(
    baseline: dict[str, Any],
    modified: dict[str, Any],
    thresholds: Thresholds | None = None,
) -> dict[str, Any]:
    """Compare two *validated* traces and return a comparison document."""
    th = thresholds or Thresholds()
    b_aggs = baseline["aggregates"]["functions"]
    m_aggs = modified["aggregates"]["functions"]
    b_meta, m_meta = _function_meta(baseline), _function_meta(modified)
    b_edges, m_edges = _edges(baseline), _edges(modified)

    findings: list[dict[str, Any]] = []
    caveats: list[str] = []

    def add(
        kind: str,
        subject: str,
        severity: str,
        direction: str,
        title: str,
        evidence: dict[str, Any],
        rule: str,
        *,
        function: str | None = None,
        location: dict[str, Any] | None = None,
        confidence: str = "deterministic",
    ) -> None:
        findings.append(
            {
                "id": _finding_id(kind, subject),
                "kind": kind,
                "severity": severity,
                "direction": direction,
                "confidence": confidence,
                "title": title,
                "function": function,
                "location": location,
                "evidence": evidence,
                "rule": rule,
            }
        )

    # ---- completeness caveats -------------------------------------------------------
    for side, tr in (("baseline", baseline), ("modified", modified)):
        comp = tr["completeness"]
        if comp["truncated"]:
            caveats.append(
                f"{side} trace timeline is truncated ({comp['dropped_invocations']} invocations "
                "dropped); aggregate counts still cover the whole run"
            )
        if comp["stack_mismatches"] or comp["unclosed_invocations"]:
            caveats.append(
                f"{side} trace has unpaired call/return events; parent links may be approximate"
            )
        if comp.get("foreign_thread_events"):
            caveats.append(f"{side} program used threads; only the main thread was recorded")
    if baseline["run"]["python"]["version"] != modified["run"]["python"]["version"]:
        caveats.append(
            "traces were recorded on different Python versions "
            f"({baseline['run']['python']['version']} vs {modified['run']['python']['version']});"
            " timing differences are not comparable"
        )
    if baseline["run"]["script"] != modified["run"]["script"]:
        caveats.append(
            f"different entry scripts ({baseline['run']['script']} vs {modified['run']['script']})"
        )

    # ---- program outcome ------------------------------------------------------------
    b_st, m_st = baseline["status"], modified["status"]
    if b_st["outcome"] != m_st["outcome"] or b_st.get("exit_code") != m_st.get("exit_code"):
        regressed = b_st["outcome"] == "completed" and m_st["outcome"] != "completed"
        fixed = b_st["outcome"] != "completed" and m_st["outcome"] == "completed"
        add(
            "outcome_changed",
            "program",
            "critical" if regressed else ("info" if fixed else "high"),
            "regression" if regressed else ("improvement" if fixed else "neutral"),
            "Program no longer completes successfully"
            if regressed
            else ("Program now completes successfully" if fixed else "Program outcome changed"),
            {
                "baseline": {
                    "outcome": b_st["outcome"],
                    "exit_code": b_st.get("exit_code"),
                    "exception_type": b_st.get("exception_type"),
                },
                "modified": {
                    "outcome": m_st["outcome"],
                    "exit_code": m_st.get("exit_code"),
                    "exception_type": m_st.get("exception_type"),
                },
            },
            "completed -> not completed is critical; not completed -> completed is info; "
            "any other outcome/exit-code change is high",
        )

    # ---- functions ------------------------------------------------------------------
    all_ids = sorted(set(b_aggs) | set(m_aggs))
    added_ids = [f for f in all_ids if f not in b_aggs]
    removed_ids = [f for f in all_ids if f not in m_aggs]
    function_rows: list[dict[str, Any]] = []

    for fid in all_ids:
        b = b_aggs.get(fid)
        m = m_aggs.get(fid)
        row: dict[str, Any] = {
            "function": fid,
            "status": "added" if b is None else ("removed" if m is None else "common"),
            "baseline": None
            if b is None
            else {
                k: b[k]
                for k in ("calls", "resumes", "inclusive_ns", "self_ns", "max_depth", "exceptions")
            },
            "modified": None
            if m is None
            else {
                k: m[k]
                for k in ("calls", "resumes", "inclusive_ns", "self_ns", "max_depth", "exceptions")
            },
            "location": _location(m_meta.get(fid) or b_meta.get(fid)),
        }
        function_rows.append(row)
        loc = row["location"]

        if b is None:
            add(
                "function_added",
                fid,
                "info",
                "neutral",
                f"New function executed: {fid}",
                {"baseline_calls": 0, "modified_calls": m["calls"]},
                "functions executed only in the modified run are reported as info",
                function=fid,
                location=loc,
            )
            continue
        if m is None:
            add(
                "function_removed",
                fid,
                "info",
                "neutral",
                f"Function no longer executed: {fid}",
                {"baseline_calls": b["calls"], "modified_calls": 0},
                "functions executed only in the baseline run are reported as info",
                function=fid,
                location=loc,
            )
            continue

        bc, mc = b["calls"], m["calls"]
        if mc > bc and bc > 0:
            sev, why = _call_increase_severity(bc, mc)
            add(
                "call_count_increased",
                fid,
                sev,
                "regression",
                f"{fid} is called {mc} times instead of {bc}",
                {
                    "baseline_calls": bc,
                    "modified_calls": mc,
                    "additional_calls": mc - bc,
                    "relative_change": _ratio(bc, mc),
                    "relative_change_text": _pct(_ratio(bc, mc)),
                },
                why,
                function=fid,
                location=loc,
            )
        elif mc < bc:
            add(
                "call_count_decreased",
                fid,
                "info",
                "improvement",
                f"{fid} is called {mc} times instead of {bc}",
                {
                    "baseline_calls": bc,
                    "modified_calls": mc,
                    "removed_calls": bc - mc,
                    "relative_change": _ratio(bc, mc),
                    "relative_change_text": _pct(_ratio(bc, mc)),
                },
                "fewer calls are reported as an informational improvement",
                function=fid,
                location=loc,
            )

        bd, md = b["max_depth"], m["max_depth"]
        if md > bd:
            sev, why = _depth_severity(bd, md)
            add(
                "max_depth_increased",
                fid,
                sev,
                "regression",
                f"{fid} reaches call depth {md} instead of {bd}",
                {"baseline_max_depth": bd, "modified_max_depth": md, "delta": md - bd},
                why,
                function=fid,
                location=loc,
            )

        be, me = b.get("exceptions", {}), m.get("exceptions", {})
        for etype in sorted(set(be) | set(me)):
            bn, mn = be.get(etype, 0), me.get(etype, 0)
            if mn > bn:
                new = bn == 0
                add(
                    "exception_introduced" if new else "exception_count_increased",
                    f"{fid}|{etype}",
                    "high" if new else "medium",
                    "regression",
                    f"{etype} now escapes {fid}"
                    if new
                    else f"{etype} escapes {fid} {mn} times instead of {bn}",
                    {"exception_type": etype, "baseline_count": bn, "modified_count": mn},
                    "an exception type escaping a function that never raised it before is high; "
                    "more escapes of an existing type is medium",
                    function=fid,
                    location=loc,
                )
            elif mn < bn:
                add(
                    "exception_resolved" if mn == 0 else "exception_count_decreased",
                    f"{fid}|{etype}",
                    "info",
                    "improvement",
                    f"{etype} no longer escapes {fid}"
                    if mn == 0
                    else f"{etype} escapes {fid} {mn} times instead of {bn}",
                    {"exception_type": etype, "baseline_count": bn, "modified_count": mn},
                    "fewer escaping exceptions are reported as an informational improvement",
                    function=fid,
                    location=loc,
                )

        # Timing: single-run, instrumented measurements. Never above "low".
        bi, mi = b["inclusive_ns"], m["inclusive_ns"]
        diff = mi - bi
        rel = _ratio(bi, mi)
        if abs(diff) >= th.timing_min_absolute_ns and (
            rel is None or abs(rel) >= th.timing_min_relative
        ):
            slower = diff > 0
            add(
                "inclusive_time_increased" if slower else "inclusive_time_decreased",
                fid,
                "low" if slower else "info",
                "regression" if slower else "improvement",
                f"{fid} took {mi / 1e6:.2f} ms instead of {bi / 1e6:.2f} ms (instrumented)",
                {
                    "baseline_inclusive_ns": bi,
                    "modified_inclusive_ns": mi,
                    "delta_ns": diff,
                    "relative_change": rel,
                    "relative_change_text": _pct(rel),
                },
                f"|delta| >= {th.timing_min_absolute_ns / 1e6:g} ms and |relative| >= "
                f"{th.timing_min_relative * 100:g}%; single instrumented run per side, so "
                "severity is capped at low until confirmed by repeated benchmarks",
                function=fid,
                location=loc,
                confidence="unconfirmed",
            )

    # ---- possible renames / moves (heuristic, never asserted) -----------------------
    rename_candidates = []
    pairs = len(removed_ids) * len(added_ids)
    if pairs > MAX_RENAME_PAIRS:
        caveats.append(
            f"rename/move detection skipped: {len(removed_ids)} removed x {len(added_ids)} "
            f"added functions exceeds the {MAX_RENAME_PAIRS}-pair limit"
        )
        removed_for_renames: list[str] = []
    else:
        removed_for_renames = removed_ids
    for r in removed_for_renames:
        r_meta = b_meta[r]
        r_short = r_meta["qualname"].rsplit(".", 1)[-1]
        for a in added_ids:
            a_meta = m_meta[a]
            a_short = a_meta["qualname"].rsplit(".", 1)[-1]
            same_name_moved = r_short == a_short and r_meta["path"] != a_meta["path"]
            same_file_same_calls = (
                r_meta["path"] == a_meta["path"]
                and b_aggs[r]["calls"] == m_aggs[a]["calls"]
                and _callers(b_edges, r) == _callers(m_edges, a)
            )
            if same_name_moved or same_file_same_calls:
                rename_candidates.append(
                    {
                        "removed": r,
                        "added": a,
                        "reason": "same function name in a different file"
                        if same_name_moved
                        else "same file, same call count and same callers",
                    }
                )
    for c in rename_candidates:
        add(
            "possible_rename",
            f"{c['removed']}->{c['added']}",
            "info",
            "neutral",
            f"{c['removed']} may have been renamed or moved to {c['added']}",
            {
                "removed": c["removed"],
                "added": c["added"],
                "reason": c["reason"],
                "baseline_calls": b_aggs[c["removed"]]["calls"],
                "modified_calls": m_aggs[c["added"]]["calls"],
            },
            "heuristic only: identities are path:qualname, so a rename appears as one removed "
            "and one added function",
            function=c["added"],
            location=_location(m_meta.get(c["added"])),
            confidence="heuristic",
        )

    # ---- call graph edges -----------------------------------------------------------
    edge_rows = []
    for key in sorted(set(b_edges) | set(m_edges), key=lambda k: (k[0] or "", k[1])):
        caller, callee = key
        bn, mn = b_edges.get(key, 0), m_edges.get(key, 0)
        edge_rows.append(
            {
                "caller": caller,
                "callee": callee,
                "baseline_calls": bn,
                "modified_calls": mn,
                "status": "added" if bn == 0 else ("removed" if mn == 0 else "common"),
            }
        )
        subject = f"{caller or '<root>'} -> {callee}"
        if bn == 0:
            add(
                "edge_added",
                subject,
                "info",
                "neutral",
                f"New call path: {subject}",
                {"caller": caller, "callee": callee, "baseline_calls": 0, "modified_calls": mn},
                "a caller->callee relationship seen only in the modified run",
                function=callee,
                location=_location(m_meta.get(callee)),
            )
        elif mn == 0:
            add(
                "edge_removed",
                subject,
                "info",
                "neutral",
                f"Call path no longer taken: {subject}",
                {"caller": caller, "callee": callee, "baseline_calls": bn, "modified_calls": 0},
                "a caller->callee relationship seen only in the baseline run",
                function=callee,
                location=_location(b_meta.get(callee)),
            )

    findings.sort(key=lambda f: (_SEV_RANK[f["severity"]], f["kind"], f["id"]))
    counts = {s: 0 for s in SEVERITY_ORDER}
    for f in findings:
        counts[f["severity"]] += 1
    regressions = [f for f in findings if f["direction"] == "regression"]
    worst = min((_SEV_RANK[f["severity"]] for f in regressions), default=None)

    b_tot = baseline["aggregates"]["totals"]
    m_tot = modified["aggregates"]["totals"]
    return {
        "format": COMPARISON_FORMAT,
        "schema_version": COMPARISON_SCHEMA_VERSION,
        "baseline": _run_summary(baseline),
        "modified": _run_summary(modified),
        "summary": {
            "identical_structure": not any(
                f["kind"] not in {"inclusive_time_increased", "inclusive_time_decreased"}
                for f in findings
            ),
            "worst_regression_severity": None if worst is None else SEVERITY_ORDER[worst],
            "findings_by_severity": counts,
            "regressions": len(regressions),
            "improvements": sum(1 for f in findings if f["direction"] == "improvement"),
            "functions_added": len(added_ids),
            "functions_removed": len(removed_ids),
            "functions_with_changed_calls": sum(
                1
                for fid in all_ids
                if fid in b_aggs and fid in m_aggs and b_aggs[fid]["calls"] != m_aggs[fid]["calls"]
            ),
            "edges_added": sum(1 for e in edge_rows if e["status"] == "added"),
            "edges_removed": sum(1 for e in edge_rows if e["status"] == "removed"),
            "total_calls": {"baseline": b_tot["calls"], "modified": m_tot["calls"]},
            "max_depth": {"baseline": b_tot["max_depth"], "modified": m_tot["max_depth"]},
        },
        "thresholds": {
            "timing_min_relative": th.timing_min_relative,
            "timing_min_absolute_ns": th.timing_min_absolute_ns,
        },
        "caveats": caveats,
        "findings": findings,
        "functions": function_rows,
        "edges": edge_rows,
    }


def _callers(edges: dict[tuple[str | None, str], int], callee: str) -> frozenset[str | None]:
    return frozenset(c for (c, e) in edges if e == callee)


def severity_at_least(severity: str | None, threshold: str) -> bool:
    """True when ``severity`` is as severe as or more severe than ``threshold``."""
    if severity is None:
        return False
    return _SEV_RANK[severity] <= _SEV_RANK[threshold]

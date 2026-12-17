"""Deterministic comparison of two validated traces.

Every finding is derived from values present in the two traces and carries those values
as evidence. The rules and severity thresholds are documented in ``docs/comparison.md``
and are intentionally simple enough to verify by hand.

Structural facts (which functions ran, who called whom, how many times, how deep, which
exceptions escaped) are deterministic for deterministic programs and are reported with
full severity. Timing facts come from one instrumented run per side; they are reported
as *unconfirmed* and their severity is capped at ``low``. With repeated runs
(``repeats=``) timing findings use paired medians instead and are reported as
*repeated*, still capped at ``low``; see ``deltaframe.repeats``.

When a trace is unreliable in a specific way (project code also ran on other threads, call
and return events did not pair up, a recorder limit was reached) the findings that depend
on the affected facts are marked ``inconclusive``. They are still reported, but they never
decide ``worst_regression_severity`` and so never trip ``--fail-on`` on their own, and an
unreliable comparison is never summarized as clean. A truncated timeline alone is not an
issue: aggregate counts always cover the whole run.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from deltaframe.limits import MAX_FOREIGN_FUNCTIONS_LISTED
from deltaframe.repeats import RepeatRuns, timing_rows
from deltaframe.repeats import summary as repeat_summary

COMPARISON_FORMAT = "deltaframe.comparison"
COMPARISON_SCHEMA_VERSION = 1

SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")
_SEV_RANK = {s: i for i, s in enumerate(SEVERITY_ORDER)}

# Timing thresholds: both must be exceeded before a timing change is reported at all.
TIMING_MIN_RELATIVE = 0.5  # +/-50 %
TIMING_MIN_ABSOLUTE_NS = 5_000_000  # 5 ms
# Rename heuristics compare every removed function with every added one; bound the work.
MAX_RENAME_PAIRS = 250_000
# Advisory call-volume rules (see docs/comparison.md). Chosen from the measured workloads:
# the three examples add at most 413 calls, so they never trip the absolute minimums; the
# large workload adds a 14,770-call function (+19 %), the validator refactor +6,066 calls
# (+76 %), and identical or repeated runs add 0.
NEW_FUNCTION_MIN_CALLS = 1_000
NEW_FUNCTION_MIN_SHARE = 0.05  # of all calls in the modified run
TOTAL_CALLS_MIN_ADDED = 1_000
TOTAL_CALLS_MIN_RELATIVE = 0.10
# Medium (still advisory) needs 10x the minimum calls and a larger share or growth.
ADVISORY_MEDIUM_FACTOR = 10
NEW_FUNCTION_MEDIUM_SHARE = 0.10
TOTAL_CALLS_MEDIUM_RELATIVE = 0.50
# Removed functions in the same file covering this share of a new function's calls mean it
# most likely replaces them.
REPLACEMENT_MIN_SHARE = 0.5
MAX_CONTRIBUTORS = 5


@dataclass(frozen=True)
class Thresholds:
    timing_min_relative: float = TIMING_MIN_RELATIVE
    timing_min_absolute_ns: int = TIMING_MIN_ABSOLUTE_NS
    new_function_min_calls: int = NEW_FUNCTION_MIN_CALLS
    new_function_min_share: float = NEW_FUNCTION_MIN_SHARE
    total_calls_min_added: int = TOTAL_CALLS_MIN_ADDED
    total_calls_min_relative: float = TOTAL_CALLS_MIN_RELATIVE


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


def _run_summary(trace: dict[str, Any], reliability: dict[str, Any]) -> dict[str, Any]:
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
        "reliability": reliability,
    }


# Which reliability issues can invalidate a finding of each kind.
_FUNCTION_LEVEL = frozenset({"foreign_threads", "function_limit", "unspecified"})
_FLOW_LEVEL = _FUNCTION_LEVEL | {"unpaired_events"}
_AFFECTED_BY: dict[str, frozenset[str]] = {
    "outcome_changed": frozenset(),
    "call_count_increased": _FUNCTION_LEVEL,
    "call_count_decreased": _FUNCTION_LEVEL,
    "function_added": _FUNCTION_LEVEL,
    "function_removed": _FUNCTION_LEVEL,
    "possible_rename": _FUNCTION_LEVEL,
    "excessive_new_function_calls": _FUNCTION_LEVEL,
    "total_calls_increased": _FUNCTION_LEVEL,
    "max_depth_increased": _FLOW_LEVEL,
    "exception_introduced": _FLOW_LEVEL,
    "exception_count_increased": _FLOW_LEVEL,
    "exception_resolved": _FLOW_LEVEL,
    "exception_count_decreased": _FLOW_LEVEL,
    "inclusive_time_increased": _FLOW_LEVEL,
    "inclusive_time_decreased": _FLOW_LEVEL,
    "edge_added": _FLOW_LEVEL | {"edge_limit"},
    "edge_removed": _FLOW_LEVEL | {"edge_limit"},
}


def trace_reliability(trace: dict[str, Any]) -> dict[str, Any]:
    """Describe what a validated trace can and cannot support.

    ``timeline_truncated`` only limits what can be *displayed*; it is not an issue.
    Each issue names the facts it makes unreliable.
    """
    comp = trace["completeness"]
    issues: list[dict[str, Any]] = []
    if comp.get("foreign_thread_events", 0):
        listed = comp.get("foreign_thread_functions")
        known = isinstance(listed, list) and len(listed) < MAX_FOREIGN_FUNCTIONS_LISTED
        issues.append(
            {
                "code": "foreign_threads",
                "detail": f"{comp['foreign_thread_events']} calls of project functions on other "
                "threads were not recorded",
                "affects": "call counts, call paths, depth, exceptions and timing of "
                + ("the listed functions" if known else "any function"),
                "functions": sorted(listed) if known else None,
            }
        )
    if comp["stack_mismatches"] or comp["unclosed_invocations"]:
        issues.append(
            {
                "code": "unpaired_events",
                "detail": f"{comp['stack_mismatches']} unpaired and "
                f"{comp['unclosed_invocations']} unclosed invocations",
                "affects": "call paths, depth, escaping exceptions and timing",
                "functions": None,
            }
        )
    if comp.get("untracked_functions", 0):
        issues.append(
            {
                "code": "function_limit",
                "detail": f"{comp['untracked_functions']} functions beyond the recorder's "
                "function limit were not recorded",
                "affects": "every function-level fact",
                "functions": None,
            }
        )
    if comp.get("dropped_edge_calls", 0):
        issues.append(
            {
                "code": "edge_limit",
                "detail": f"{comp['dropped_edge_calls']} calls are not attributed to a caller",
                "affects": "call paths",
                "functions": None,
            }
        )
    if not comp["complete"] and not issues and not comp["truncated"]:
        issues.append(
            {
                "code": "unspecified",
                "detail": "the trace is marked incomplete for an unspecified reason",
                "affects": "every function-level fact",
                "functions": None,
            }
        )
    return {
        "reliable": not issues,
        "timeline_truncated": comp["truncated"],
        "recorded_invocations": comp["recorded_invocations"],
        "dropped_invocations": comp["dropped_invocations"],
        "issues": issues,
    }


def base_function_id(fid: str) -> str:
    """Function id without the '@n' ordinal used for ambiguous identities."""
    head, sep, tail = fid.rpartition("@")
    return head if sep and tail.isdigit() and ":" in head else fid


def _finding_functions(f: dict[str, Any]) -> set[str]:
    names = {f["function"]} if f.get("function") else set()
    ev = f["evidence"]
    for key in ("caller", "callee", "removed", "added"):
        if isinstance(ev.get(key), str):
            names.add(ev[key])
    return {base_function_id(n) for n in names}


def _inconclusive_reasons(f: dict[str, Any], sides: list[dict[str, Any]]) -> list[str]:
    affected_by = _AFFECTED_BY.get(f["kind"], _FLOW_LEVEL | {"edge_limit"})
    reasons: set[str] = set()
    names = _finding_functions(f)
    for side in sides:
        for issue in side["issues"]:
            code = issue["code"]
            if code not in affected_by:
                continue
            listed = issue.get("functions")
            # Program-level findings (no function) depend on every function's counts.
            if listed is not None and names and not names.intersection(listed):
                continue
            reasons.add(code)
    return sorted(reasons)


def _location(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    if meta is None:
        return None
    return {"path": meta["path"], "line": meta["first_line"], "qualname": meta["qualname"]}


def compare_traces(
    baseline: dict[str, Any],
    modified: dict[str, Any],
    thresholds: Thresholds | None = None,
    repeats: RepeatRuns | None = None,
) -> dict[str, Any]:
    """Compare two *validated* traces and return a comparison document.

    ``repeats`` holds all recordings of each side when the revisions were recorded several
    times; ``baseline`` and ``modified`` must be its first pair.
    """
    th = thresholds or Thresholds()
    if repeats is not None and (
        repeats.baselines[0] is not baseline or repeats.modifieds[0] is not modified
    ):
        raise ValueError("baseline and modified must be the first pair of the repeated runs")
    timing = {r["function"]: r for r in timing_rows(repeats)} if repeats else {}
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
        advisory: bool = False,
    ) -> None:
        finding = {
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
        if advisory:
            # Shown, but never part of the verdict, worst severity or --fail-on.
            finding["advisory"] = True
        findings.append(finding)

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
    b_id, m_id = baseline["run"].get("id"), modified["run"].get("id")
    same_recording = b_id is not None and b_id == m_id
    if same_recording:
        caveats.append(
            "both sides are the same recording (identical run id); this checks the "
            "comparison itself, not two executions"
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
                    "ratio": mc / bc,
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

        if repeats is not None:
            _repeated_timing(add, fid, loc, timing[fid], th)
            continue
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

    # ---- call volume (advisory) -------------------------------------------------------
    _call_volume(
        add, th, baseline, modified, b_aggs, m_aggs, m_edges, m_meta, b_meta,
        added_ids, removed_ids, {c["added"] for c in rename_candidates},
    )  # fmt: skip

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

    # ---- reliability ----------------------------------------------------------------
    b_rel, m_rel = trace_reliability(baseline), trace_reliability(modified)
    for side, rel in (("baseline", b_rel), ("modified", m_rel)):
        for issue in rel["issues"]:
            caveats.append(
                f"{side} trace is unreliable ({issue['code']}): {issue['detail']}; affects "
                f"{issue['affects']}. Findings that depend on it are marked inconclusive"
            )
    rep = repeat_summary(repeats, list(timing.values())) if repeats else None
    if rep is not None:
        var_b, var_m = rep["variability"]["baseline"], rep["variability"]["modified"]
        if not (var_b["stable"] and var_m["stable"]):
            caveats.append(
                f"over {repeats.n} runs per side, {var_b['varying_functions']} baseline and "
                f"{var_m['varying_functions']} modified functions had call counts, call paths "
                "or exceptions that differed between runs of the same revision"
                + (
                    "; the program outcome also varied"
                    if var_b["outcome_varies"] or var_m["outcome_varies"]
                    else ""
                )
                + ". Findings that depend on them are marked inconclusive"
            )
    for f in findings:
        reasons = _inconclusive_reasons(f, [b_rel, m_rel])
        if rep is not None and _varies(f, rep["variability"]):
            reasons.append("varies_between_runs")
        f["inconclusive"] = bool(reasons)
        f["inconclusive_reasons"] = reasons

    findings.sort(key=lambda f: (_SEV_RANK[f["severity"]], f["kind"], f["id"]))
    counts = {s: 0 for s in SEVERITY_ORDER}
    for f in findings:
        counts[f["severity"]] += 1
    advisory = [f for f in findings if f.get("advisory")]
    regressions = [f for f in findings if f["direction"] == "regression" and not f.get("advisory")]
    conclusive = [f for f in regressions if not f["inconclusive"]]
    inconclusive = [f for f in regressions if f["inconclusive"]]
    worst = min((_SEV_RANK[f["severity"]] for f in conclusive), default=None)
    worst_inc = min((_SEV_RANK[f["severity"]] for f in inconclusive), default=None)
    worst_adv = min(
        (_SEV_RANK[f["severity"]] for f in advisory if not f["inconclusive"]), default=None
    )
    unreliable = not (b_rel["reliable"] and m_rel["reliable"])
    if conclusive:
        verdict = "regression"
    elif unreliable or inconclusive:
        verdict = "inconclusive"
    else:
        verdict = "no_regression"

    b_tot = baseline["aggregates"]["totals"]
    m_tot = modified["aggregates"]["totals"]
    return {
        "format": COMPARISON_FORMAT,
        "schema_version": COMPARISON_SCHEMA_VERSION,
        "baseline": _run_summary(baseline, b_rel),
        "modified": _run_summary(modified, m_rel),
        "summary": {
            "verdict": verdict,
            "same_recording": same_recording,
            "identical_structure": not any(
                f["kind"] not in {"inclusive_time_increased", "inclusive_time_decreased"}
                for f in findings
            ),
            "worst_regression_severity": None if worst is None else SEVERITY_ORDER[worst],
            "worst_inconclusive_severity": None if worst_inc is None else SEVERITY_ORDER[worst_inc],
            "inconclusive_findings": sum(1 for f in findings if f["inconclusive"]),
            "advisory_findings": len(advisory),
            "worst_advisory_severity": None if worst_adv is None else SEVERITY_ORDER[worst_adv],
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
            "new_function_min_calls": th.new_function_min_calls,
            "new_function_min_share": th.new_function_min_share,
            "total_calls_min_added": th.total_calls_min_added,
            "total_calls_min_relative": th.total_calls_min_relative,
        },
        "caveats": caveats,
        "findings": findings,
        "functions": function_rows,
        "edges": edge_rows,
        **({"repeat": rep} if rep is not None else {}),
    }


_TIMING_KINDS = frozenset({"inclusive_time_increased", "inclusive_time_decreased"})


def _varies(f: dict[str, Any], var: dict[str, Any]) -> bool:
    """Whether a structural finding depends on facts that differed between repeated runs."""
    if f["kind"] in _TIMING_KINDS:
        return False  # timing findings already require every pair to agree
    sides = (var["baseline"], var["modified"])
    if f["kind"] == "outcome_changed":
        return any(v["outcome_varies"] for v in sides)
    if f["kind"] == "total_calls_increased":
        return any(v["varying_functions"] for v in sides)
    if any(v["functions_truncated"] for v in sides):
        return any(not v["stable"] for v in sides)
    names = _finding_functions(f)
    return any(names.intersection(base_function_id(n) for n in v["functions"]) for v in sides)


def _repeated_timing(add: Any, fid: str, loc: Any, row: dict[str, Any], th: Thresholds) -> None:
    """Timing finding from paired repeated runs: consistent direction in every pair."""
    n = row["runs"]
    bmed, mmed, dmed = (
        row["baseline_median_ns"],
        row["modified_median_ns"],
        row["paired_delta_median_ns"],
    )
    rel = None if bmed == 0 else dmed / bmed
    big = abs(dmed) >= th.timing_min_absolute_ns and (
        rel is None or abs(rel) >= th.timing_min_relative
    )
    slower = row["pairs_slower"] == n
    faster = row["pairs_faster"] == n
    if not big or not (slower or faster) or (dmed > 0) != slower:
        return
    add(
        "inclusive_time_increased" if slower else "inclusive_time_decreased",
        fid,
        "low" if slower else "info",
        "regression" if slower else "improvement",
        f"{fid} took a median {mmed / 1e6:.2f} ms instead of {bmed / 1e6:.2f} ms over {n} paired "
        "runs (instrumented)",
        {
            "baseline_inclusive_ns": bmed,
            "modified_inclusive_ns": mmed,
            "delta_ns": dmed,
            "relative_change": rel,
            "relative_change_text": _pct(rel),
            "runs": n,
            "baseline_iqr_ns": row["baseline_iqr_ns"],
            "modified_iqr_ns": row["modified_iqr_ns"],
            "paired_delta_iqr_ns": row["paired_delta_iqr_ns"],
            "pairs_in_direction": n,
        },
        f"median paired |delta| >= {th.timing_min_absolute_ns / 1e6:g} ms and >= "
        f"{th.timing_min_relative * 100:g}% of the baseline median, in the same direction in "
        f"all {n} pairs; instrumented timings, so severity is capped at low",
        function=fid,
        location=loc,
        confidence="repeated",
    )


def _call_volume(
    add: Any,
    th: Thresholds,
    baseline: dict[str, Any],
    modified: dict[str, Any],
    b_aggs: dict[str, Any],
    m_aggs: dict[str, Any],
    m_edges: dict[tuple[str | None, str], int],
    m_meta: dict[str, dict[str, Any]],
    b_meta: dict[str, dict[str, Any]],
    added_ids: list[str],
    removed_ids: list[str],
    renamed_targets: set[str],
) -> None:
    """Advisory findings about call volume that per-function rules cannot express.

    A brand-new function has no baseline to compare with, so many calls to it (an N+1
    introduced through a new helper) are invisible to call_count_increased. Neither rule can
    tell added per-item work from a helper extracted out of existing code: both look the same
    in call counts. They are therefore advisory, heuristic, and never gate.
    """
    tb = baseline["aggregates"]["totals"]["calls"]
    tm = modified["aggregates"]["totals"]["calls"]
    growth = tm - tb
    callers_of: dict[str, list[tuple[str | None, int]]] = defaultdict(list)
    for (caller, callee), n in m_edges.items():
        callers_of[callee].append((caller, n))

    def caller_rows(fid: str) -> list[dict[str, Any]]:
        rows = []
        for caller, n in sorted(callers_of.get(fid, []), key=lambda x: (-x[1], x[0] or "")):
            c_mod = m_aggs.get(caller, {}).get("calls") if caller else None
            c_base = b_aggs.get(caller, {}).get("calls") if caller else None
            rows.append(
                {
                    "caller": caller,
                    "calls": n,
                    "caller_calls_modified": c_mod,
                    "caller_calls_baseline": c_base,
                    "calls_per_caller_call": None if not c_mod else round(n / c_mod, 3),
                }
            )
        return rows[:MAX_CONTRIBUTORS]

    medium_calls = th.new_function_min_calls * ADVISORY_MEDIUM_FACTOR
    for fid in added_ids:
        calls = m_aggs[fid]["calls"]
        share = calls / tm if tm else 0.0
        if calls < th.new_function_min_calls or share < th.new_function_min_share:
            continue
        if fid in renamed_targets:
            continue  # reported as possible_rename; its calls are not new work
        path = m_meta[fid]["path"]
        replaced = [
            {"function": r, "baseline_calls": b_aggs[r]["calls"]}
            for r in removed_ids
            if b_meta[r]["path"] == path
        ]
        replaced_calls = sum(r["baseline_calls"] for r in replaced)
        replaces = replaced_calls >= REPLACEMENT_MIN_SHARE * calls
        if replaces:
            severity = "info"
        elif calls >= medium_calls and share >= NEW_FUNCTION_MEDIUM_SHARE:
            severity = "medium"
        else:
            severity = "low"
        add(
            "excessive_new_function_calls",
            fid,
            severity,
            "regression",
            f"New function {fid} is called {calls} times",
            {
                "baseline_calls": 0,
                "modified_calls": calls,
                "additional_calls": calls,
                "relative_change": None,
                "relative_change_text": _pct(None),
                "share_of_modified_calls": round(share, 4),
                "share_of_call_growth": None if growth <= 0 else round(calls / growth, 4),
                "callers": caller_rows(fid),
                "removed_functions_in_same_file": replaced[:MAX_CONTRIBUTORS],
                "removed_calls_in_same_file": replaced_calls,
                "pattern": "replaces_removed_functions" if replaces else "new_work_or_extraction",
            },
            f"advisory: a function absent from the baseline with >= {th.new_function_min_calls} "
            f"calls and >= {th.new_function_min_share * 100:g}% of all calls is low; >= "
            f"{medium_calls} calls and >= {NEW_FUNCTION_MEDIUM_SHARE * 100:g}% is medium; info "
            f"when removed functions in the same file had >= "
            f"{REPLACEMENT_MIN_SHARE * 100:g}% as many calls. Added per-item work and an "
            "extracted helper look the same in call counts, so this never gates",
            function=fid,
            location=_location(m_meta.get(fid)),
            confidence="heuristic",
            advisory=True,
        )

    if tb <= 0 or growth < th.total_calls_min_added:
        return
    rel = growth / tb
    if rel < th.total_calls_min_relative:
        return
    deltas = []
    for fid in set(b_aggs) | set(m_aggs):
        d = m_aggs.get(fid, {}).get("calls", 0) - b_aggs.get(fid, {}).get("calls", 0)
        if d > 0:
            deltas.append((d, fid))
    deltas.sort(key=lambda x: (-x[0], x[1]))
    contributors = [
        {
            "function": fid,
            "status": "added" if fid not in b_aggs else "common",
            "baseline_calls": b_aggs.get(fid, {}).get("calls", 0),
            "modified_calls": m_aggs[fid]["calls"],
            "additional_calls": d,
            "share_of_call_growth": round(d / growth, 4),
        }
        for d, fid in deltas[:MAX_CONTRIBUTORS]
    ]
    new_calls = sum(m_aggs[f]["calls"] for f in added_ids)
    medium = (
        growth >= th.total_calls_min_added * ADVISORY_MEDIUM_FACTOR
        and rel >= TOTAL_CALLS_MEDIUM_RELATIVE
    )
    add(
        "total_calls_increased",
        "program",
        "medium" if medium else "low",
        "regression",
        f"The program makes {tm} calls instead of {tb}",
        {
            "baseline_calls": tb,
            "modified_calls": tm,
            "additional_calls": growth,
            "ratio": tm / tb,
            "relative_change": rel,
            "relative_change_text": _pct(rel),
            "calls_in_new_functions": new_calls,
            "calls_added_to_existing_functions": sum(d for d, fid in deltas if fid in b_aggs),
            "top_contributors": contributors,
        },
        f"advisory: >= {th.total_calls_min_added} more recorded calls and >= "
        f"{th.total_calls_min_relative * 100:g}% more than the baseline is low; >= "
        f"{th.total_calls_min_added * ADVISORY_MEDIUM_FACTOR} and >= "
        f"{TOTAL_CALLS_MEDIUM_RELATIVE * 100:g}% is medium. Refactors that split code into "
        "helpers also add calls, so this never gates",
        confidence="heuristic",
        advisory=True,
    )


def _callers(edges: dict[tuple[str | None, str], int], callee: str) -> frozenset[str | None]:
    return frozenset(c for (c, e) in edges if e == callee)


def severity_at_least(severity: str | None, threshold: str) -> bool:
    """True when ``severity`` is as severe as or more severe than ``threshold``."""
    if severity is None:
        return False
    return _SEV_RANK[severity] <= _SEV_RANK[threshold]

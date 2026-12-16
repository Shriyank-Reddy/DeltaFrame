"""Render traces and comparisons as plain text or Markdown."""

from __future__ import annotations

from typing import Any


def _ms(ns: int) -> str:
    return f"{ns / 1e6:.3f} ms"


def _fmt_evidence(ev: dict[str, Any]) -> list[str]:
    lines = []
    for key, value in ev.items():
        if key == "relative_change":
            continue
        label = key.replace("_", " ")
        if key.endswith("_ns") and isinstance(value, int):
            value = _ms(value)
        lines.append(f"{label}: {value}")
    return lines


# ----------------------------------------------------------------------------- inspect
def render_trace_summary(trace: dict[str, Any], top: int = 10) -> str:
    run, status, comp = trace["run"], trace["status"], trace["completeness"]
    aggs = trace["aggregates"]
    tot = aggs["totals"]
    out = [
        f"DeltaFrame trace  (schema v{trace['schema_version']})",
        f"  script        {run['script']}" + (f"  [{run['label']}]" if run.get("label") else ""),
        f"  python        {run['python']['implementation']} {run['python']['version']}",
        f"  recorded at   {run.get('started_at')}",
    ]
    git = run.get("git")
    if git:
        out.append(f"  git           {git['commit'][:12]}{' (dirty)' if git.get('dirty') else ''}")
    outcome = status["outcome"]
    if status.get("exception_type"):
        outcome += f" ({status['exception_type']})"
    out += [
        f"  outcome       {outcome}, exit code {status.get('exit_code')}",
        f"  wall time     {_ms(status['wall_duration_ns'])} (instrumented)",
        f"  completeness  {'complete' if comp['complete'] else 'INCOMPLETE'}"
        f"{', TRUNCATED' if comp['truncated'] else ''}"
        f"  ({comp['recorded_invocations']} invocations recorded,"
        f" {comp['dropped_invocations']} dropped)",
    ]
    for note in comp.get("notes", []):
        out.append(f"    note: {note}")
    out += [
        f"  totals        {tot['calls']} calls, {tot['functions']} functions,"
        f" {tot['edges']} call edges, max depth {tot['max_depth']},"
        f" {tot['exceptions']} escaping exceptions",
        "",
    ]
    rows = sorted(aggs["functions"].items(), key=lambda kv: (-kv[1]["calls"], kv[0]))[:top]
    out.append(f"Top {len(rows)} functions by calls")
    out.append(f"  {'calls':>8}  {'inclusive':>12}  {'self':>12}  function")
    for fid, a in rows:
        out.append(
            f"  {a['calls']:>8}  {_ms(a['inclusive_ns']):>12}  {_ms(a['self_ns']):>12}  {fid}"
        )
    exc_rows = [(fid, a["exceptions"]) for fid, a in aggs["functions"].items() if a["exceptions"]]
    if exc_rows:
        out += ["", "Escaping exceptions (type only; messages are never recorded)"]
        for fid, ex in sorted(exc_rows):
            for et, n in ex.items():
                out.append(f"  {n:>8}  {et:<24} {fid}")
    return "\n".join(out)


def render_call_tree(trace: dict[str, Any], max_nodes: int = 200) -> str:
    """Indented chronological call tree from the recorded invocations."""
    fns = trace["functions"]
    invs = trace["invocations"]
    out = []
    for inv in invs[:max_nodes]:
        f = fns[inv["fn"]]
        mark = {"exception": "  !! exception", "unclosed": "  (unclosed)", "yield": "  (yield)"}
        tag = mark.get(inv["status"], "")
        entry = "" if inv["entry"] == "call" else f" [{inv['entry']}]"
        out.append(f"{'  ' * inv['depth']}{f['id']}{entry}  {_ms(inv['duration_ns'])}{tag}")
    if len(invs) > max_nodes:
        out.append(f"... {len(invs) - max_nodes} more invocations not shown")
    if trace["completeness"]["truncated"]:
        out.append("... timeline truncated at recording time")
    return "\n".join(out)


# ----------------------------------------------------------------------------- compare
_SEV_LABEL = {
    "critical": "CRITICAL",
    "high": "HIGH",
    "medium": "MEDIUM",
    "low": "LOW",
    "info": "INFO",
}


def render_comparison_text(cmp: dict[str, Any], show_info: bool = False, limit: int = 30) -> str:
    s = cmp["summary"]
    b, m = cmp["baseline"], cmp["modified"]
    out = [
        "DeltaFrame comparison",
        f"  baseline  {b['script']}  {b['outcome']}  {s['total_calls']['baseline']} calls"
        f"  max depth {s['max_depth']['baseline']}  {_ms(b['wall_duration_ns'])}",
        f"  modified  {m['script']}  {m['outcome']}  {s['total_calls']['modified']} calls"
        f"  max depth {s['max_depth']['modified']}  {_ms(m['wall_duration_ns'])}",
        f"  functions +{s['functions_added']} / -{s['functions_removed']},"
        f" {s['functions_with_changed_calls']} with changed call counts;"
        f" call edges +{s['edges_added']} / -{s['edges_removed']}",
        "  findings  " + ", ".join(f"{n} {k}" for k, n in s["findings_by_severity"].items() if n)
        if any(s["findings_by_severity"].values())
        else "  findings  none: the recorded behavior is identical",
    ]
    if s["worst_regression_severity"]:
        out.append(f"  worst regression severity: {s['worst_regression_severity']}")
    for c in cmp["caveats"]:
        out.append(f"  caveat: {c}")
    shown = [f for f in cmp["findings"] if show_info or f["severity"] != "info"]
    hidden = len(cmp["findings"]) - len(shown)
    if shown:
        out.append("")
    for f in shown[:limit]:
        conf = "" if f["confidence"] == "deterministic" else f"  [{f['confidence']}]"
        out.append(f"[{_SEV_LABEL[f['severity']]}] {f['title']}{conf}")
        loc = f.get("location")
        if loc:
            out.append(f"    at {loc['path']}:{loc['line']}")
        for line in _fmt_evidence(f["evidence"]):
            out.append(f"    {line}")
        out.append(f"    rule: {f['rule']}")
    if len(shown) > limit:
        out.append(f"... {len(shown) - limit} more findings (see the JSON output)")
    if hidden:
        out.append(f"({hidden} informational findings hidden; use --show-info to list them)")
    return "\n".join(out)


def render_comparison_markdown(cmp: dict[str, Any], limit: int = 25) -> str:
    s = cmp["summary"]
    b, m = cmp["baseline"], cmp["modified"]
    worst = s["worst_regression_severity"]
    head = f"**Worst regression: {worst}**" if worst else "**No behavioral regressions detected**"
    out = [
        "## DeltaFrame runtime comparison",
        "",
        head,
        "",
        "| | baseline | modified |",
        "|---|---|---|",
        f"| outcome | {b['outcome']} | {m['outcome']} |",
        f"| function calls | {s['total_calls']['baseline']} | {s['total_calls']['modified']} |",
        f"| max call depth | {s['max_depth']['baseline']} | {s['max_depth']['modified']} |",
        f"| wall time (instrumented, 1 run) | {_ms(b['wall_duration_ns'])} |"
        f" {_ms(m['wall_duration_ns'])} |",
        "",
    ]
    for c in cmp["caveats"]:
        out.append(f"> caveat: {c}")
    rows = [f for f in cmp["findings"] if f["severity"] != "info"][:limit]
    if rows:
        out += ["", "| severity | finding | evidence |", "|---|---|---|"]
        for f in rows:
            ev = "; ".join(_fmt_evidence(f["evidence"])).replace("|", "\\|")
            title = f["title"].replace("|", "\\|")
            out.append(f"| {f['severity']} | {title} | {ev} |")
    info = sum(1 for f in cmp["findings"] if f["severity"] == "info")
    if info:
        out += ["", f"{info} informational finding(s) (added/removed functions and call paths)."]
    out += [
        "",
        "<sub>Generated by DeltaFrame from two recorded executions. Timing values come from "
        "single instrumented runs and are not benchmarks.</sub>",
    ]
    return "\n".join(out)

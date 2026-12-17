"""Render traces and comparisons as plain text or Markdown.

Names in a trace (paths, qualified names, labels, exception type names) come from the
recorded program or from a file someone handed you. They are always rendered inert:
terminal output escapes control and bidirectional-override characters, and Markdown output
escapes markup, HTML, links and @-mentions.
"""

from __future__ import annotations

import html
import re
from typing import Any

# C0/C1 controls, DEL, and Unicode bidi/invisible formatting characters that can disguise text.
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁠-⁩﻿]")
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|~>])")


def safe_text(value: Any, limit: int = 300) -> str:
    """Printable, single-line, bounded rendering of an untrusted value for a terminal."""
    text = _UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", str(value))
    return text if len(text) <= limit else text[: limit - 3] + "..."


def md_text(value: Any, limit: int = 300) -> str:
    """Inert Markdown rendering: no markup, HTML, autolinks or @-mentions survive."""
    text = html.escape(safe_text(value, limit), quote=False)
    text = _MD_SPECIAL.sub(r"\\\1", text)
    text = text.replace("@", "@⁠")  # word joiner breaks mentions
    text = text.replace("://", ":⁠//").replace("www.", "www⁠.")
    return text


def _ms(ns: int) -> str:
    return f"{ns / 1e6:.3f} ms"


def _share(value: Any) -> str:
    return f"{value * 100:.1f}%" if isinstance(value, (int, float)) else "n/a"


def _fmt_list(key: str, items: list[Any]) -> str:
    """One line for the list-valued evidence of the advisory call-volume findings."""
    parts = []
    for it in items:
        if not isinstance(it, dict):
            parts.append(str(it))
        elif key == "callers":
            rate = it.get("calls_per_caller_call")
            parts.append(
                f"{it.get('caller') or '<root>'} {it.get('calls')} calls"
                + (f" ({rate:g} per call of the caller)" if isinstance(rate, (int, float)) else "")
            )
        elif key == "top_contributors":
            parts.append(
                f"{it.get('function')} +{it.get('additional_calls')} "
                f"({it.get('status')}, {_share(it.get('share_of_call_growth'))} of growth)"
            )
        else:
            parts.append(f"{it.get('function')} {it.get('baseline_calls')} calls")
    return ", ".join(parts) if parts else "none"


def _fmt_evidence(ev: dict[str, Any]) -> list[str]:
    lines = []
    for key, value in ev.items():
        if key == "relative_change":
            continue
        label = key.replace("_", " ")
        if key.endswith("_ns") and isinstance(value, int):
            value = _ms(value)
        elif key == "ratio" and isinstance(value, (int, float)):
            value = f"{value:.4g}x"
        elif key.startswith("share_of_"):
            value = _share(value)
        elif isinstance(value, list) and key in (
            "callers",
            "top_contributors",
            "removed_functions_in_same_file",
        ):
            value = _fmt_list(key, value)
        lines.append(f"{label}: {value}")
    return lines


def _gating_first(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the engine's order, but list advisory findings after the gating ones."""
    return sorted(findings, key=lambda f: bool(f.get("advisory")))


def _advisory_note(s: dict[str, Any]) -> str | None:
    n = s.get("advisory_findings") or 0
    if not n:
        return None
    worst = s.get("worst_advisory_severity")
    return (
        f"{n} advisory finding(s){f', worst {worst}' if worst else ''}: call-volume heuristics "
        "that are shown but never used for the verdict or --fail-on"
    )


# ----------------------------------------------------------------------------- inspect
def render_trace_summary(trace: dict[str, Any], top: int = 10) -> str:
    run, status, comp = trace["run"], trace["status"], trace["completeness"]
    aggs = trace["aggregates"]
    tot = aggs["totals"]
    label = f"  [{safe_text(run['label'])}]" if run.get("label") else ""
    py = run["python"]
    out = [
        f"DeltaFrame trace  (schema v{trace['schema_version']})",
        f"  script        {safe_text(run['script'])}{label}",
        f"  python        {safe_text(py.get('implementation') or 'Python')} "
        f"{safe_text(py['version'])}",
        f"  recorded at   {safe_text(run.get('started_at'))}",
    ]
    git = run.get("git")
    if git:
        state = []
        if git.get("dirty"):
            state.append("tracked changes")
        elif git.get("dirty") is None:
            state.append("tracked state unknown")
        if git.get("untracked_files"):
            state.append("untracked files present")
        suffix = f" ({', '.join(state)})" if state else ""
        out.append(f"  git           {git['commit'][:12]}{suffix}")
    outcome = status["outcome"]
    if status.get("exception_type"):
        outcome += f" ({safe_text(status['exception_type'])})"
    out += [
        f"  outcome       {outcome}, exit code {status.get('exit_code')}",
        f"  wall time     {_ms(status['wall_duration_ns'])} (instrumented)",
        f"  completeness  {'complete' if comp['complete'] else 'INCOMPLETE'}"
        f"{', TRUNCATED timeline' if comp['truncated'] else ''}"
        f"  ({comp['recorded_invocations']} invocations recorded,"
        f" {comp['dropped_invocations']} dropped)",
    ]
    for note in comp.get("notes", []):
        out.append(f"    note: {safe_text(note)}")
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
            f"  {a['calls']:>8}  {_ms(a['inclusive_ns']):>12}  {_ms(a['self_ns']):>12}  "
            f"{safe_text(fid)}"
        )
    exc_rows = [
        (fid, a["exceptions"]) for fid, a in aggs["functions"].items() if a.get("exceptions")
    ]
    if exc_rows:
        out += ["", "Escaping exceptions (type only; messages are never recorded)"]
        for fid, ex in sorted(exc_rows):
            for et, n in ex.items():
                out.append(f"  {n:>8}  {safe_text(et):<24} {safe_text(fid)}")
    return "\n".join(out)


def render_call_tree(trace: dict[str, Any], max_nodes: int = 200) -> str:
    """Indented chronological call tree from the recorded invocations."""
    fns = trace["functions"]
    invs = trace["invocations"]
    out = []
    mark = {
        "exception": "  !! exception",
        "unclosed": "  (unclosed)",
        "yield": "  (yield)",
        "closed": "  (closed)",
    }
    for inv in invs[:max_nodes]:
        f = fns[inv["fn"]]
        tag = mark.get(inv["status"], "")
        entry = "" if inv["entry"] == "call" else f" [{inv['entry']}]"
        out.append(
            f"{'  ' * inv['depth']}{safe_text(f['id'])}{entry}  {_ms(inv['duration_ns'])}{tag}"
        )
    if len(invs) > max_nodes:
        out.append(f"... {len(invs) - max_nodes} more invocations not shown")
    comp = trace["completeness"]
    if comp["truncated"]:
        out.append(
            f"... timeline truncated at recording time: {comp['dropped_invocations']} later "
            "invocations were not stored (aggregate counts still include them)"
        )
    return "\n".join(out)


# ----------------------------------------------------------------------------- compare
_SEV_LABEL = {
    "critical": "CRITICAL",
    "high": "HIGH",
    "medium": "MEDIUM",
    "low": "LOW",
    "info": "INFO",
}

VERDICT_TEXT = {
    "regression": "regression found",
    "inconclusive": "inconclusive: the recordings cannot support a clean result",
    "no_regression": "no structural regressions",
}


def _verdict(s: dict[str, Any]) -> str:
    # Comparisons written before verdicts existed fall back to the worst severity.
    v = s.get("verdict") or ("regression" if s.get("worst_regression_severity") else None)
    return v or "no_regression"


def _side_issues(side: dict[str, Any]) -> list[dict[str, Any]]:
    rel = side.get("reliability") or {}
    return list(rel.get("issues") or [])


def _repeat_lines(rep: dict[str, Any]) -> list[str]:
    """Plain sentences describing repeated runs (no markup; escape before use)."""
    var = rep["variability"]
    stable = var["baseline"]["stable"] and var["modified"]["stable"]
    lines = [
        f"{rep['runs']} paired runs per side in alternating order "
        f"({' '.join(rep['orders'])}), {rep['warmups']} warm-up pair(s) discarded; structure "
        + (
            "identical in every run of each revision"
            if stable
            else f"varied between runs ({var['baseline']['varying_functions']} baseline, "
            f"{var['modified']['varying_functions']} modified functions)"
        )
    ]
    for row in rep["timing"][:3]:
        lines.append(
            f"timing {row['function']}: median {_ms(row['baseline_median_ns'])} -> "
            f"{_ms(row['modified_median_ns'])}, paired delta median "
            f"{row['paired_delta_median_ns'] / 1e6:+.3f} ms "
            f"(IQR {row['paired_delta_iqr_ns'][0] / 1e6:+.3f} to "
            f"{row['paired_delta_iqr_ns'][1] / 1e6:+.3f}), slower in "
            f"{row['pairs_slower']}/{row['runs']} pairs"
        )
    return lines


def render_comparison_text(cmp: dict[str, Any], show_info: bool = False, limit: int = 30) -> str:
    s = cmp["summary"]
    b, m = cmp["baseline"], cmp["modified"]
    verdict = _verdict(s)
    out = [
        "DeltaFrame comparison",
        "  verdict   "
        + (
            "no gating regressions; see the advisory findings"
            if verdict == "no_regression" and _advisory_note(s)
            else VERDICT_TEXT.get(verdict, verdict)
        ),
        f"  baseline  {safe_text(b['script'])}  {b['outcome']}  "
        f"{s['total_calls']['baseline']} calls  max depth {s['max_depth']['baseline']}  "
        f"{_ms(b['wall_duration_ns'])}",
        f"  modified  {safe_text(m['script'])}  {m['outcome']}  "
        f"{s['total_calls']['modified']} calls  max depth {s['max_depth']['modified']}  "
        f"{_ms(m['wall_duration_ns'])}",
        f"  functions +{s['functions_added']} / -{s['functions_removed']},"
        f" {s['functions_with_changed_calls']} with changed call counts;"
        f" call edges +{s['edges_added']} / -{s['edges_removed']}",
        "  findings  " + ", ".join(f"{n} {k}" for k, n in s["findings_by_severity"].items() if n)
        if any(s["findings_by_severity"].values())
        else "  findings  none: the recorded behavior is identical",
    ]
    if s["worst_regression_severity"]:
        out.append(f"  worst regression severity: {s['worst_regression_severity']}")
    if s.get("worst_inconclusive_severity"):
        out.append(
            f"  inconclusive regressions up to {s['worst_inconclusive_severity']} "
            "(not used for --fail-on)"
        )
    note = _advisory_note(s)
    if note:
        out.append(f"  advisory  {note}")
    if cmp.get("repeat"):
        out += [f"  repeat    {safe_text(line, 600)}" for line in _repeat_lines(cmp["repeat"])]
    for c in cmp["caveats"]:
        out.append(f"  caveat: {safe_text(c, 600)}")
    shown = _gating_first([f for f in cmp["findings"] if show_info or f["severity"] != "info"])
    hidden = len(cmp["findings"]) - len(shown)
    if shown:
        out.append("")
    for f in shown[:limit]:
        tags = ["advisory"] if f.get("advisory") else []
        if f["confidence"] != "deterministic":
            tags.append(f["confidence"])
        if f.get("inconclusive"):
            tags.append("inconclusive: " + ", ".join(f.get("inconclusive_reasons", [])))
        tag = f"  [{'; '.join(tags)}]" if tags else ""
        out.append(f"[{_SEV_LABEL[f['severity']]}] {safe_text(f['title'])}{tag}")
        loc = f.get("location")
        if loc:
            out.append(f"    at {safe_text(loc['path'])}:{loc['line']}")
        for line in _fmt_evidence(f["evidence"]):
            out.append(f"    {safe_text(line)}")
        out.append(f"    rule: {f['rule']}")
    if len(shown) > limit:
        out.append(f"... {len(shown) - limit} more findings (see the JSON output)")
    if hidden:
        out.append(f"({hidden} informational findings hidden; use --show-info to list them)")
    return "\n".join(out)


def render_comparison_markdown(cmp: dict[str, Any], limit: int = 25) -> str:
    """Compact Markdown report, safe to post as a PR comment or job summary.

    Contains no target program output, trace file names or absolute paths. Function names
    and paths from the traces are included, escaped; they can still be sensitive.
    """
    s = cmp["summary"]
    b, m = cmp["baseline"], cmp["modified"]
    verdict = _verdict(s)
    worst = s["worst_regression_severity"]
    if verdict == "regression":
        head = f"**Regression found: worst severity {worst}**"
    elif verdict == "inconclusive":
        head = "**Inconclusive: the recordings cannot support a clean result**"
    else:
        head = "**No structural regressions detected**"
    note = _advisory_note(s)
    if note and verdict == "no_regression":
        head = "**No gating regressions detected**"
    out = [
        "## DeltaFrame runtime comparison",
        "",
        head,
        "",
        *([md_text(note) + ".", ""] if note else []),
        "| | baseline | modified |",
        "|---|---|---|",
        f"| outcome | {md_text(b['outcome'])} | {md_text(m['outcome'])} |",
        f"| function calls | {s['total_calls']['baseline']} | {s['total_calls']['modified']} |",
        f"| max call depth | {s['max_depth']['baseline']} | {s['max_depth']['modified']} |",
        f"| wall time (instrumented, {'run 1' if cmp.get('repeat') else '1 run'}) |"
        f" {_ms(b['wall_duration_ns'])} |"
        f" {_ms(m['wall_duration_ns'])} |",
        "",
    ]
    if cmp.get("repeat"):
        out += [f"- {md_text(line, 600)}" for line in _repeat_lines(cmp["repeat"])] + [""]
    for c in cmp["caveats"]:
        out.append(f"> caveat: {md_text(c, 600)}")
        out.append(">")
    if cmp["caveats"]:
        out.pop()
    rows = _gating_first([f for f in cmp["findings"] if f["severity"] != "info"])
    if rows:
        if out[-1] != "":
            out.append("")
        out += [
            "| severity | finding | location | evidence |",
            "|---|---|---|---|",
        ]
        for f in rows[:limit]:
            ev = md_text("; ".join(_fmt_evidence(f["evidence"])), 400)
            title = md_text(f["title"])
            if f["confidence"] != "deterministic":
                title += f" ({md_text(f['confidence'])})"
            if f.get("inconclusive"):
                title += " (inconclusive: " + md_text(", ".join(f["inconclusive_reasons"])) + ")"
            loc = f.get("location")
            where = md_text(f"{loc['path']}:{loc['line']}") if loc else "program"
            sev = f["severity"] + (" (advisory)" if f.get("advisory") else "")
            out.append(f"| {sev} | {title} | {where} | {ev} |")
        if len(rows) > limit:
            out.append(f"\n{len(rows) - limit} more finding(s) in the comparison JSON.")
    info = sum(1 for f in cmp["findings"] if f["severity"] == "info")
    if info:
        out += ["", f"{info} informational finding(s) (added/removed functions and call paths)."]
    out += [
        "",
        (
            "<sub>Generated by DeltaFrame from repeated recorded executions. Timing values are "
            "instrumented medians over paired runs, not benchmarks."
            if cmp.get("repeat")
            else "<sub>Generated by DeltaFrame from two recorded executions. Timing values come "
            "from single instrumented runs and are not benchmarks."
        )
        + " Names come from the recorded code and may be sensitive.</sub>",
    ]
    return "\n".join(out)

"""Versioned JSON trace format: construction, validation and safe loading.

The format is specified in ``docs/trace-format.md``. Validation is hand written so the
core package has no runtime dependencies and error messages can point at exact fields.
"""

from __future__ import annotations

import json
import operator
import os
import re
from collections import Counter, defaultdict
from itertools import accumulate, compress
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from deltaframe.limits import (
    DEFAULT_MAX_TRACE_BYTES,
    MAX_EDGES,
    MAX_FOREIGN_FUNCTIONS_LISTED,
    MAX_FUNCTIONS,
    MAX_INT,
    MAX_INVOCATIONS,
    MAX_JSON_DEPTH,
    MAX_TEXT_LENGTH,
)
from deltaframe.recorder import Recorder

TRACE_FORMAT = "deltaframe.trace"
SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})

OUTCOMES = frozenset({"completed", "exit", "exception", "interrupted"})
INVOCATION_STATUSES = frozenset({"return", "exception", "yield", "closed", "unclosed"})
INVOCATION_ENTRIES = frozenset({"call", "resume", "throw"})

# Hard limits applied when *loading* traces live in deltaframe.limits. They protect the
# comparison engine and any viewer from pathological or hostile files.
MAX_REPORTED_PROBLEMS = 25  # shown in an error message
MAX_COLLECTED_PROBLEMS = 100  # validation stops after this many


class TraceValidationError(ValueError):
    """A trace file is malformed, unsupported or internally inconsistent."""

    def __init__(self, problems: list[str], source: str | None = None):
        self.problems = problems
        self.source = source
        where = f"{source}: " if source else ""
        shown = problems[:MAX_REPORTED_PROBLEMS]
        more = len(problems) - len(shown)
        msg = where + "invalid trace\n  - " + "\n  - ".join(shown)
        if more > 0:
            msg += f"\n  ... and {more} more problem(s)"
        super().__init__(msg)


# ---------------------------------------------------------------------------- building
def _disambiguate_ids(functions: list[tuple[str, str, int]]) -> list[tuple[str, bool]]:
    """Return (function_id, ambiguous) for each (path, qualname, first_line).

    The id is ``path:qualname``. Line numbers are deliberately excluded because unrelated
    edits shift them. When one run executed several distinct code objects with the same
    path and qualname (redefinitions, several lambdas in one scope, conditional defs),
    they are numbered by source order: ``path:qualname@1``, ``@2`` ... and marked ambiguous.
    """
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, (path, qualname, _line) in enumerate(functions):
        groups[(path, qualname)].append(i)
    out: list[tuple[str, bool]] = [("", False)] * len(functions)
    for (path, qualname), members in groups.items():
        base = f"{path}:{qualname}"
        if len(members) == 1:
            out[members[0]] = (base, False)
            continue
        members.sort(key=lambda i: functions[i][2])
        for n, i in enumerate(members, start=1):
            out[i] = (f"{base}@{n}", True)
    return out


def build_trace(
    recorder: Recorder,
    *,
    run: dict[str, Any],
    status: dict[str, Any],
) -> dict[str, Any]:
    """Convert a stopped recorder into a schema-v1 trace dictionary."""
    if recorder.active:
        raise RuntimeError("recorder must be stopped before building a trace")

    raw = [(f.path, f.qualname, f.first_line) for f in recorder.functions]
    ids = _disambiguate_ids(raw)
    # Sort functions by id so output is deterministic regardless of execution order.
    order = sorted(range(len(raw)), key=lambda i: ids[i][0])
    new_index = {old: new for new, old in enumerate(order)}

    functions = []
    for old in order:
        fid, ambiguous = ids[old]
        path, qualname, line = raw[old]
        entry: dict[str, Any] = {"id": fid, "path": path, "qualname": qualname, "first_line": line}
        if ambiguous:
            entry["ambiguous"] = True
        functions.append(entry)

    invocations = []
    for i, rec in enumerate(recorder.invocations):
        fn, parent, depth, start, dur, st, entry = rec
        if dur is None:  # cannot happen after stop(); defensive
            dur, st = 0, "unclosed"
        invocations.append(
            {
                "id": i,
                "fn": new_index[fn],
                "parent": parent,
                "depth": depth,
                "start_ns": start,
                "duration_ns": dur,
                "status": st,
                "entry": entry,
            }
        )

    agg_functions: dict[str, Any] = {}
    for old in order:
        a = recorder.aggregates[old]
        agg_functions[ids[old][0]] = {
            "calls": a.calls,
            "resumes": a.resumes,
            "inclusive_ns": a.inclusive_ns,
            "self_ns": a.self_ns,
            "max_depth": a.max_depth,
            "exceptions": dict(sorted(a.exceptions.items())),
        }
    edges = [
        {
            "caller": None if caller < 0 else ids[caller][0],
            "callee": ids[callee][0],
            "calls": n,
        }
        for (caller, callee), n in recorder.edges.items()
    ]
    edges.sort(key=lambda e: (e["caller"] or "", e["callee"]))

    truncated = recorder.dropped_invocations > 0
    complete = (
        not truncated
        and recorder.stack_mismatches == 0
        and recorder.unclosed_invocations == 0
        and recorder.foreign_thread_events == 0
        and recorder.untracked_functions == 0
        and recorder.dropped_edge_calls == 0
    )
    # Listed as "path:qualname" (without any "@n" ordinal); matched by that base id.
    foreign = sorted({f"{path}:{qualname}" for path, qualname in recorder.foreign_functions})
    notes = []
    if truncated:
        notes.append(
            "invocation timeline truncated at max_invocations; aggregates still cover the full run"
        )
    if recorder.foreign_thread_events:
        notes.append(
            "project functions also ran on other threads and were not recorded there; "
            "only the main thread is recorded"
        )
        if len(foreign) > MAX_FOREIGN_FUNCTIONS_LISTED:
            notes.append(
                f"only the first {MAX_FOREIGN_FUNCTIONS_LISTED} of {len(foreign)} functions "
                "seen on other threads are listed"
            )
    if recorder.untracked_functions:
        notes.append(
            f"function limit ({recorder.max_functions}) reached; "
            f"{recorder.untracked_functions} further functions were not recorded"
        )
    if recorder.dropped_edge_calls:
        notes.append(
            f"call-edge limit ({recorder.max_edges}) reached; "
            f"{recorder.dropped_edge_calls} calls are not attributed to a caller"
        )
    if recorder.stack_mismatches:
        notes.append("call/return events did not pair up; parent links may be approximate")
    if recorder.unclosed_invocations:
        notes.append("some invocations had not returned when recording stopped")

    return {
        "format": TRACE_FORMAT,
        "schema_version": SCHEMA_VERSION,
        "run": run,
        "status": status,
        "completeness": {
            "complete": complete,
            "truncated": truncated,
            "max_invocations": recorder.max_invocations,
            "recorded_invocations": len(invocations),
            "dropped_invocations": recorder.dropped_invocations,
            "stack_mismatches": recorder.stack_mismatches,
            "unclosed_invocations": recorder.unclosed_invocations,
            "foreign_thread_events": recorder.foreign_thread_events,
            "foreign_thread_functions": foreign[:MAX_FOREIGN_FUNCTIONS_LISTED],
            "untracked_functions": recorder.untracked_functions,
            "dropped_edge_calls": recorder.dropped_edge_calls,
            "notes": notes,
        },
        "functions": functions,
        "invocations": invocations,
        "aggregates": {
            "totals": {
                "calls": sum(a["calls"] for a in agg_functions.values()),
                "functions": len(functions),
                "edges": len(edges),
                "max_depth": max((a["max_depth"] for a in agg_functions.values()), default=0),
                "exceptions": sum(sum(a["exceptions"].values()) for a in agg_functions.values()),
            },
            "functions": agg_functions,
            "edges": edges,
        },
    }


# ---------------------------------------------------------------------------- validation
def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_count(v: Any) -> bool:
    return _is_int(v) and 0 <= v <= MAX_INT


def _is_text(v: Any, *, allow_empty: bool = False) -> bool:
    return (
        isinstance(v, str)
        and (allow_empty or bool(v))
        and len(v) <= MAX_TEXT_LENGTH
        and "\x00" not in v
    )


def _opt_text(v: Any) -> bool:
    return v is None or _is_text(v, allow_empty=True)


def _in(v: Any, allowed: frozenset[str]) -> bool:
    """Membership test that never hashes an unvalidated (possibly unhashable) value."""
    return isinstance(v, str) and v in allowed


def _is_safe_relative_path(p: Any) -> bool:
    """A normalized project-relative POSIX path, as the recorder writes it."""
    if not _is_text(p) or "\\" in p:
        return False
    if PurePosixPath(p).is_absolute() or PureWindowsPath(p).is_absolute():
        return False
    if PureWindowsPath(p).drive:
        return False
    parts = p.split("/")
    return all(part not in ("", ".", "..") for part in parts)


_HEX = frozenset("0123456789abcdef")


class _Problems:
    """Collects problems; stops validation once there are too many to be useful."""

    def __init__(self, source: str | None):
        self.items: list[str] = []
        self.source = source

    def __call__(self, msg: str) -> None:
        self.items.append(msg)
        if len(self.items) >= MAX_COLLECTED_PROBLEMS:
            self.items.append("too many problems; validation stopped early")
            raise TraceValidationError(self.items, self.source)

    def raise_if_any(self) -> None:
        if self.items:
            raise TraceValidationError(self.items, self.source)


# Completeness counters whose non-zero value means the trace is not complete.
_INCOMPLETE_COUNTERS = (
    "dropped_invocations",
    "stack_mismatches",
    "unclosed_invocations",
    "foreign_thread_events",
    "untracked_functions",
    "dropped_edge_calls",
)
_REQUIRED_COUNTERS = (
    "max_invocations",
    "recorded_invocations",
    "dropped_invocations",
    "stack_mismatches",
    "unclosed_invocations",
)
_OPTIONAL_COUNTERS = ("foreign_thread_events", "untracked_functions", "dropped_edge_calls")
_AGG_COUNTERS = ("calls", "resumes", "inclusive_ns", "self_ns", "max_depth")
_TOTAL_KEYS = ("calls", "functions", "edges", "max_depth", "exceptions")
MAX_EXCEPTION_TYPES_PER_FUNCTION = 1000
MAX_NOTES = 50


def _validate_run(run: dict[str, Any], add: _Problems) -> None:
    if not _is_safe_relative_path(run.get("script")):
        add("run.script must be a relative path inside the project root")
    py = run.get("python")
    if not isinstance(py, dict) or not _is_text(py.get("version")):
        add("run.python.version must be a string")
    elif "implementation" in py and not _opt_text(py["implementation"]):
        add("run.python.implementation must be a string")
    for key in ("id", "label", "started_at", "root_name"):
        if key in run and not _opt_text(run[key]):
            add(f"run.{key} must be a string or null")
    if "argument_count" in run and not _is_count(run["argument_count"]):
        add("run.argument_count must be a non-negative integer")
    git = run.get("git")
    if git is not None:
        if not isinstance(git, dict):
            add("run.git must be an object or null")
        else:
            commit = git.get("commit")
            if not (isinstance(commit, str) and 7 <= len(commit) <= 64 and set(commit) <= _HEX):
                add("run.git.commit must be a lowercase hexadecimal commit id")
            for key in ("dirty", "untracked_files"):
                if key in git and git[key] is not None and not isinstance(git[key], bool):
                    add(f"run.git.{key} must be a boolean or null")


def _validate_status(status: dict[str, Any], add: _Problems) -> None:
    outcome = status.get("outcome")
    if not _in(outcome, OUTCOMES):
        add(f"status.outcome must be one of {sorted(OUTCOMES)}")
    code = status.get("exit_code")
    if "exit_code" in status and not (code is None or (_is_int(code) and abs(code) <= MAX_INT)):
        add("status.exit_code must be an integer or null")
    if not _opt_text(status.get("exception_type")):
        add("status.exception_type must be a string or null")
    if not _is_count(status.get("wall_duration_ns")):
        add("status.wall_duration_ns must be a non-negative integer")
    if outcome == "completed" and _is_int(code) and code != 0:
        add("status: outcome 'completed' requires exit_code 0")
    if outcome == "exit" and code == 0:
        add("status: outcome 'exit' requires a non-zero exit_code")


def _validate_completeness(comp: dict[str, Any], n_invocations: int, add: _Problems) -> None:
    for key in ("complete", "truncated"):
        if not isinstance(comp.get(key), bool):
            add(f"completeness.{key} must be a boolean")
    for key in _REQUIRED_COUNTERS:
        if not _is_count(comp.get(key)):
            add(f"completeness.{key} must be a non-negative integer")
    for key in _OPTIONAL_COUNTERS:
        if key in comp and not _is_count(comp[key]):
            add(f"completeness.{key} must be a non-negative integer")
    notes = comp.get("notes", [])
    if not isinstance(notes, list) or len(notes) > MAX_NOTES or not all(map(_is_text, notes)):
        add(f"completeness.notes must be a list of at most {MAX_NOTES} strings")
    ftf = comp.get("foreign_thread_functions", [])
    if (
        not isinstance(ftf, list)
        or len(ftf) > MAX_FOREIGN_FUNCTIONS_LISTED
        or not all(map(_is_text, ftf))
    ):
        add("completeness.foreign_thread_functions must be a list of function ids")
    add.raise_if_any()
    if comp["truncated"] != (comp["dropped_invocations"] > 0):
        add("completeness.truncated must be true exactly when dropped_invocations > 0")
    reasons = [k for k in _INCOMPLETE_COUNTERS if comp.get(k, 0) > 0]
    if comp["complete"] and comp["truncated"]:
        add("completeness: a truncated trace cannot be marked complete")
    elif comp["complete"] and reasons:
        add(f"completeness: a trace with non-zero {reasons[0]} cannot be marked complete")
    if comp["recorded_invocations"] != n_invocations:
        add(
            f"completeness.recorded_invocations={comp['recorded_invocations']} but "
            f"{n_invocations} invocations are present"
        )
    if n_invocations > comp["max_invocations"]:
        add("more invocations present than completeness.max_invocations allows")
    if comp["truncated"] and n_invocations != comp["max_invocations"]:
        add("a truncated timeline must hold exactly max_invocations invocations")


def validate_trace(data: Any, source: str | None = None) -> dict[str, Any]:
    """Validate a parsed trace. Returns it unchanged or raises TraceValidationError.

    Every field that DeltaFrame reads is type-checked before it is hashed, compared or
    used in arithmetic. With a complete timeline the aggregates are cross-checked against
    the individual invocations; with a capped timeline only the bounds that the recorded
    prefix can prove are checked. Unknown extra fields are allowed and preserved.
    """
    add = _Problems(source)

    if not isinstance(data, dict):
        raise TraceValidationError(["top-level value must be a JSON object"], source)
    if data.get("format") != TRACE_FORMAT:
        raise TraceValidationError(
            [f"'format' must be {TRACE_FORMAT!r} (is this a DeltaFrame trace?)"], source
        )
    version = data.get("schema_version")
    if not _is_int(version):
        raise TraceValidationError(["'schema_version' must be an integer"], source)
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise TraceValidationError(
            [
                f"unsupported schema_version {version}; this DeltaFrame supports "
                f"{sorted(SUPPORTED_SCHEMA_VERSIONS)}"
            ],
            source,
        )

    for key, typ in (
        ("run", dict),
        ("status", dict),
        ("completeness", dict),
        ("functions", list),
        ("invocations", list),
        ("aggregates", dict),
    ):
        if not isinstance(data.get(key), typ):
            add(f"'{key}' is missing or not a {typ.__name__}")
    add.raise_if_any()

    run, status, comp = data["run"], data["status"], data["completeness"]
    functions, invocations, aggs = data["functions"], data["invocations"], data["aggregates"]

    # Size limits first, before any per-item work.
    if len(functions) > MAX_FUNCTIONS:
        add(f"too many functions ({len(functions)} > {MAX_FUNCTIONS})")
    if len(invocations) > MAX_INVOCATIONS:
        add(f"too many invocations ({len(invocations)} > {MAX_INVOCATIONS})")
    edges = aggs.get("edges")
    if not isinstance(edges, list):
        add("aggregates.edges must be a list")
    elif len(edges) > MAX_EDGES:
        add(f"too many edges ({len(edges)} > {MAX_EDGES})")
    afns = aggs.get("functions")
    if not isinstance(afns, dict):
        add("aggregates.functions must be an object keyed by function id")
    elif len(afns) > MAX_FUNCTIONS:
        add(f"too many aggregate entries ({len(afns)} > {MAX_FUNCTIONS})")
    totals = aggs.get("totals")
    if not isinstance(totals, dict):
        add("aggregates.totals must be an object")
    add.raise_if_any()
    assert isinstance(edges, list) and isinstance(afns, dict) and isinstance(totals, dict)

    _validate_run(run, add)
    _validate_status(status, add)
    _validate_completeness(comp, len(invocations), add)
    add.raise_if_any()

    # functions
    fn_ids: list[str] = []
    seen: set[str] = set()
    for i, f in enumerate(functions):
        if not isinstance(f, dict):
            add(f"functions[{i}] must be an object")
            continue
        fid, path, qn, line = f.get("id"), f.get("path"), f.get("qualname"), f.get("first_line")
        if not _is_text(fid):
            add(f"functions[{i}].id must be a non-empty string")
            continue
        if fid in seen:
            add(f"functions[{i}].id {_short(fid)} is duplicated")
        seen.add(fid)
        fn_ids.append(fid)
        if not _is_safe_relative_path(path):
            add(f"functions[{i}].path must be a normalized project-relative path")
            continue
        if not _is_text(qn):
            add(f"functions[{i}].qualname must be a non-empty string")
            continue
        if not _is_count(line):
            add(f"functions[{i}].first_line must be a non-negative integer")
        ambiguous = f.get("ambiguous", False)
        if not isinstance(ambiguous, bool):
            add(f"functions[{i}].ambiguous must be a boolean")
            continue
        base = f"{path}:{qn}"
        suffix = fid[len(base) :] if fid.startswith(base) else None
        id_ok = (suffix is not None and _is_ordinal_suffix(suffix)) if ambiguous else suffix == ""
        if not id_ok:
            add(
                f"functions[{i}].id must be 'path:qualname'"
                + (" followed by '@n'" if ambiguous else "")
            )
    add.raise_if_any()

    # invocations
    n_fn = len(fn_ids)
    ends: list[int] = []
    starts: list[int] = []
    depths: list[int] = []
    inv_fns: list[int] = []
    call_counts = [0] * n_fn
    resume_counts = [0] * n_fn
    exception_counts = [0] * n_fn
    max_depths = [0] * n_fn
    timeline_edges: Counter[tuple[int, int]] = Counter()  # (parent fn or -1, fn) for calls
    for i, inv in enumerate(invocations):
        if not isinstance(inv, dict):
            add(f"invocations[{i}] must be an object")
            starts.append(0), ends.append(0), depths.append(0), inv_fns.append(-1)
            continue
        iid, fn, parent, depth = inv.get("id"), inv.get("fn"), inv.get("parent"), inv.get("depth")
        start, dur = inv.get("start_ns"), inv.get("duration_ns")
        st, entry = inv.get("status"), inv.get("entry")
        if not _is_int(iid) or iid != i:
            add(f"invocations[{i}].id must equal its index ({i})")
        if not _is_int(fn) or not 0 <= fn < n_fn:
            add(f"invocations[{i}].fn must reference a function index in [0, {n_fn})")
            fn = -1
        if not _is_count(start):
            add(f"invocations[{i}].start_ns must be a non-negative integer")
            start = 0
        if not _is_int(dur):
            add(f"invocations[{i}].duration_ns must be an integer")
            dur = 0
        elif dur < 0:
            add(f"invocations[{i}].duration_ns is negative ({dur})")
            dur = 0
        elif dur > MAX_INT:
            add(f"invocations[{i}].duration_ns is out of range")
            dur = 0
        if not _in(st, INVOCATION_STATUSES):
            add(f"invocations[{i}].status must be one of {sorted(INVOCATION_STATUSES)}")
        if not _in(entry, INVOCATION_ENTRIES):
            add(f"invocations[{i}].entry must be one of {sorted(INVOCATION_ENTRIES)}")
        if not _is_count(depth):
            add(f"invocations[{i}].depth must be a non-negative integer")
            depth = 0
        parent_fn = -1
        if parent is None:
            if depth != 0:
                add(f"invocations[{i}] has no parent but depth {depth}")
        elif not _is_int(parent) or not 0 <= parent < i:
            add(f"invocations[{i}].parent must reference an earlier invocation")
        else:
            parent_fn = inv_fns[parent]
            if depth != depths[parent] + 1:
                add(f"invocations[{i}].depth must be parent depth + 1")
            if start < starts[parent]:
                add(f"invocations[{i}] starts before its parent")
            elif start + dur > ends[parent] and st != "unclosed":
                add(f"invocations[{i}] ends after its parent")
        starts.append(start)
        ends.append(start + dur)
        depths.append(depth)
        inv_fns.append(fn)
        if fn >= 0:
            if entry == "call":
                call_counts[fn] += 1
                timeline_edges[(parent_fn, fn)] += 1
            elif entry in ("resume", "throw"):
                resume_counts[fn] += 1
            if st == "exception":
                exception_counts[fn] += 1
            if depth > max_depths[fn]:
                max_depths[fn] = depth
    add.raise_if_any()

    # aggregates.functions
    id_set = set(fn_ids)
    for fid, a in afns.items():
        if fid not in id_set:
            add(f"aggregates.functions references unknown function {_short(fid)}")
            continue
        if not isinstance(a, dict):
            add(f"aggregates.functions[{_short(fid)}] must be an object")
            continue
        for key in _AGG_COUNTERS:
            if not _is_count(a.get(key)):
                add(f"aggregates.functions[{_short(fid)}].{key} must be a non-negative integer")
        exc = a.get("exceptions", {})
        if (
            not isinstance(exc, dict)
            or len(exc) > MAX_EXCEPTION_TYPES_PER_FUNCTION
            or not all(_is_text(k) and _is_count(v) for k, v in exc.items())
        ):
            add(f"aggregates.functions[{_short(fid)}].exceptions must map type names to counts")
    missing = id_set - set(afns)
    if missing:
        add(f"aggregates.functions is missing {len(missing)} function(s), e.g. {min(missing)!r}")
    add.raise_if_any()

    # aggregates.edges
    edge_map: dict[tuple[str | None, str], int] = {}
    for j, e in enumerate(edges):
        if not isinstance(e, dict):
            add(f"aggregates.edges[{j}] must be an object")
            continue
        caller, callee, n = e.get("caller"), e.get("callee"), e.get("calls")
        ok = True
        if caller is not None and not (isinstance(caller, str) and caller in id_set):
            add(f"aggregates.edges[{j}].caller references unknown function {_short(caller)}")
            ok = False
        if not (isinstance(callee, str) and callee in id_set):
            add(f"aggregates.edges[{j}].callee references unknown function {_short(callee)}")
            ok = False
        if not _is_count(n) or n < 1:
            add(f"aggregates.edges[{j}].calls must be a positive integer")
            ok = False
        if ok:
            if (caller, callee) in edge_map:
                add(f"aggregates.edges[{j}] duplicates an earlier caller/callee pair")
            edge_map[(caller, callee)] = n
    add.raise_if_any()

    # aggregates.totals
    for key in _TOTAL_KEYS:
        if not _is_count(totals.get(key)):
            add(f"aggregates.totals.{key} must be a non-negative integer")
    add.raise_if_any()
    expected_totals = {
        "calls": sum(afns[f]["calls"] for f in fn_ids),
        "functions": n_fn,
        "edges": len(edge_map),
        "max_depth": max((afns[f]["max_depth"] for f in fn_ids), default=0),
        "exceptions": sum(sum(afns[f].get("exceptions", {}).values()) for f in fn_ids),
    }
    for key, want in expected_totals.items():
        if totals[key] != want:
            add(f"aggregates.totals.{key}={totals[key]} but the aggregates give {want}")

    # Edge call totals per callee equal the callee's calls, except for calls the recorder
    # could not attribute to an edge (dropped_edge_calls) once its edge limit was reached.
    dropped_edge_calls = comp.get("dropped_edge_calls", 0)
    edge_totals: Counter[str] = Counter()
    for (_caller, callee), n in edge_map.items():
        edge_totals[callee] += n
    unattributed = 0
    for fid in fn_ids:
        diff = afns[fid]["calls"] - edge_totals.get(fid, 0)
        if diff < 0 or (diff > 0 and not dropped_edge_calls):
            add(f"edge call totals for {_short(fid)} do not match its call count")
        unattributed += max(diff, 0)
    if dropped_edge_calls and unattributed != dropped_edge_calls:
        add(
            f"completeness.dropped_edge_calls={dropped_edge_calls} but {unattributed} calls "
            "are not attributed to an edge"
        )

    # Timeline cross-checks. A complete timeline must reproduce the aggregates exactly; a
    # capped timeline is a prefix of the run, so it can only bound them from below.
    full = not comp["truncated"]
    for i, fid in enumerate(fn_ids):
        a = afns[fid]
        checks = (
            ("calls", call_counts[i], a["calls"], "recorded call invocations"),
            ("resumes", resume_counts[i], a["resumes"], "recorded resume/throw invocations"),
            ("max_depth", max_depths[i], a["max_depth"], "the deepest recorded invocation"),
            (
                "exceptions",
                exception_counts[i],
                sum(a.get("exceptions", {}).values()),
                "recorded invocations that exited with an exception",
            ),
        )
        for key, seen_n, agg_n, what in checks:
            if (full and seen_n != agg_n) or seen_n > agg_n:
                add(
                    f"aggregates.functions[{_short(fid)}].{key}={agg_n} does not match "
                    f"{seen_n} {what}"
                )
    for (pfn, fn), n in timeline_edges.items():
        key = (None if pfn < 0 else fn_ids[pfn], fn_ids[fn])
        if key not in edge_map:
            if dropped_edge_calls:
                continue  # an edge first seen after the recorder's edge limit was reached
            have = 0
        else:
            have = edge_map[key]
        # Once stored, an edge counts every later call, so a full timeline matches exactly.
        if n > have or (full and n != have):
            add(
                f"aggregates edge {_short(key[0] or '<root>')} -> {_short(key[1])} has {have} "
                f"calls but the timeline records {n}"
            )
    if full and not dropped_edge_calls:
        timeline_keys = {(None if p < 0 else fn_ids[p], fn_ids[f]) for (p, f) in timeline_edges}
        for key in edge_map:
            if key not in timeline_keys:
                add(
                    f"aggregates edge {_short(key[0] or '<root>')} -> {_short(key[1])} is "
                    "absent from the complete timeline"
                )
    add.raise_if_any()
    return data


def _is_ordinal_suffix(suffix: str) -> bool:
    """'@1', '@2', ... as written for ambiguous identities."""
    n = suffix[1:]
    return suffix[:1] == "@" and n.isascii() and n.isdigit() and not n.startswith("0")


def _short(text: str, limit: int = 120) -> str:
    """repr() of a value for error messages, bounded in length."""
    r = repr(text)
    return r if len(r) <= limit else r[: limit - 3] + "..."


# ---------------------------------------------------------------------------- I/O
def load_trace(
    path: str | os.PathLike[str], max_bytes: int = DEFAULT_MAX_TRACE_BYTES
) -> dict[str, Any]:
    """Read, size-check, parse and validate a trace file."""
    p = Path(path)
    src = str(p)
    try:
        size = p.stat().st_size
    except FileNotFoundError:
        raise TraceValidationError(["file not found"], src) from None
    except OSError as exc:
        raise TraceValidationError([f"cannot read file: {exc.strerror}"], src) from None
    if size > max_bytes:
        raise TraceValidationError(
            [f"file is {size} bytes, larger than the {max_bytes}-byte limit"], src
        )
    try:
        with p.open("rb") as fh:
            raw = fh.read(max_bytes + 1)
    except OSError as exc:
        raise TraceValidationError([f"cannot read file: {exc.strerror}"], src) from None
    if len(raw) > max_bytes:
        raise TraceValidationError([f"file exceeds the {max_bytes}-byte limit"], src)
    try:
        check_json_depth(raw)  # on the bytes, before decoding and parsing
        data = _strict_loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise TraceValidationError(["file is not UTF-8 text"], src) from None
    except json.JSONDecodeError as exc:
        raise TraceValidationError(
            [f"not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"], src
        ) from None
    except JSONNestingError as exc:
        raise TraceValidationError([str(exc)], src) from None
    except RecursionError:  # defensive: the depth check runs first
        raise TraceValidationError(["JSON nesting is too deep"], src) from None
    except ValueError as exc:  # non-finite or oversized numbers
        raise TraceValidationError([f"not valid JSON: {exc}"], src) from None
    return validate_trace(data, src)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a valid JSON number")


def _finite_float(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ValueError(f"number {text[:40]} is out of range")
    return value


class JSONNestingError(ValueError):
    """The JSON text nests objects/arrays deeper than the allowed depth."""


# The depth check reduces the UTF-8 bytes to a skeleton of quotes and brackets in C-level
# passes (bytes.translate uses a 256-entry table; UTF-8 multi-byte sequences never contain
# ASCII bytes, so working on bytes is exact), then measures nesting outside strings:
# 1. drop escape pairs (backslash + next byte), so every remaining quote opens or closes a
#    string;
# 2. keep only the bytes  " [ ] { } ;
# 3. remove adjacent quote pairs. In the skeleton a string without brackets is exactly "",
#    and removing two adjacent quotes never changes whether any other byte is inside a
#    string, so only strings that contain brackets remain;
# 4. walk the rest lazily with quote parity, counting brackets outside strings only.
# Unterminated strings can only make the result stricter, for text json.loads rejects anyway.
_ESCAPE_PAIR = re.compile(rb"\\.", re.DOTALL)
_NOT_STRUCTURE = bytes(c for c in range(256) if c not in b'"[]{}')
_IS_QUOTE = tuple(1 if c == ord('"') else 0 for c in range(256))
_BRACKET_DELTA = tuple(1 if c in b"[{" else -1 if c in b"]}" else 0 for c in range(256))


def json_depth(data: bytes | str) -> int:
    """Deepest object/array nesting in JSON ``data``, ignoring brackets inside strings.

    Linear time, C-level passes only and no per-element objects kept, so the parser is
    never asked to recurse deeply and the check costs a fraction of parsing.
    """
    if isinstance(data, str):
        data = data.encode("utf-8", "surrogatepass")
    if b"\\" in data:
        data = _ESCAPE_PAIR.sub(b"", data)
    skeleton = data.translate(None, _NOT_STRUCTURE).replace(b'""', b"")
    if b'"' in skeleton:
        inside = accumulate(map(_IS_QUOTE.__getitem__, skeleton), operator.xor)
        skeleton = compress(skeleton, map(operator.not_, inside))
    return max(accumulate(map(_BRACKET_DELTA.__getitem__, skeleton), initial=0))


def check_json_depth(data: bytes | str, max_depth: int = MAX_JSON_DEPTH) -> None:
    depth = json_depth(data)
    if depth > max_depth:
        raise JSONNestingError(
            f"JSON nesting is {depth} levels deep; at most {max_depth} levels are allowed"
        )


def parse_json_text(text: str, max_depth: int = MAX_JSON_DEPTH) -> Any:
    """Strict JSON parsing: rejects NaN/Infinity, numbers that overflow a float and nesting
    deeper than ``max_depth``.

    Integers with more than 4300 digits are rejected by Python itself (ValueError).
    """
    check_json_depth(text, max_depth)
    return _strict_loads(text)


def _strict_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)


def write_json(
    data: Any, path: str | os.PathLike[str], *, overwrite: bool = False, compact: bool = False
) -> Path:
    """Write JSON atomically. Refuses to replace an existing file unless ``overwrite``.

    ``compact`` drops whitespace; traces use it because they can hold many invocations.
    """
    if compact:
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    else:
        text = json.dumps(data, indent=1, ensure_ascii=False, allow_nan=False)
    return write_text(text + "\n", path, overwrite=overwrite)


def write_text(text: str, path: str | os.PathLike[str], *, overwrite: bool = False) -> Path:
    """Write UTF-8 text atomically (temporary file + rename); no overwrite by default."""
    p = Path(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p} already exists (use --force to overwrite)")
    if p.is_dir():
        raise IsADirectoryError(f"{p} is a directory")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return p

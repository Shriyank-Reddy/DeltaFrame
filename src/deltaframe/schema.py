"""Versioned JSON trace format: construction, validation and safe loading.

The format is specified in ``docs/trace-format.md``. Validation is hand written so the
core package has no runtime dependencies and error messages can point at exact fields.
"""

from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from deltaframe.recorder import Recorder

TRACE_FORMAT = "deltaframe.trace"
SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})

OUTCOMES = frozenset({"completed", "exit", "exception", "interrupted"})
INVOCATION_STATUSES = frozenset({"return", "exception", "yield", "closed", "unclosed"})
INVOCATION_ENTRIES = frozenset({"call", "resume", "throw"})

# Hard limits applied when *loading* traces. They protect the comparison engine and any
# viewer from pathological or hostile files. Recording has its own (lower) bound.
DEFAULT_MAX_TRACE_BYTES = 256 * 1024 * 1024
MAX_FUNCTIONS = 200_000
MAX_INVOCATIONS = 5_000_000
MAX_EDGES = 1_000_000
MAX_REPORTED_PROBLEMS = 25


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
    )
    notes = []
    if truncated:
        notes.append(
            "invocation timeline truncated at max_invocations; aggregates still cover the full run"
        )
    if recorder.foreign_thread_events:
        notes.append("events from other threads were ignored; only the main thread is recorded")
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


def _is_safe_relative_path(p: str) -> bool:
    if not p or "\x00" in p:
        return False
    if PurePosixPath(p).is_absolute() or PureWindowsPath(p).is_absolute():
        return False
    if PureWindowsPath(p).drive:
        return False
    return ".." not in PurePosixPath(p.replace("\\", "/")).parts


def validate_trace(data: Any, source: str | None = None) -> dict[str, Any]:
    """Validate a parsed trace. Returns it unchanged or raises TraceValidationError."""
    problems: list[str] = []
    add = problems.append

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
    if problems:
        raise TraceValidationError(problems, source)

    run, status, comp = data["run"], data["status"], data["completeness"]
    functions, invocations, aggs = data["functions"], data["invocations"], data["aggregates"]

    # run
    if not isinstance(run.get("script"), str) or not _is_safe_relative_path(run["script"]):
        add("run.script must be a relative path inside the project root")
    py = run.get("python")
    if not isinstance(py, dict) or not isinstance(py.get("version"), str):
        add("run.python.version must be a string")

    # status
    if status.get("outcome") not in OUTCOMES:
        add(f"status.outcome must be one of {sorted(OUTCOMES)}")
    if "exit_code" in status and not (status["exit_code"] is None or _is_int(status["exit_code"])):
        add("status.exit_code must be an integer or null")
    wall = status.get("wall_duration_ns")
    if not _is_int(wall) or wall < 0:
        add("status.wall_duration_ns must be a non-negative integer")

    # completeness
    for key in ("complete", "truncated"):
        if not isinstance(comp.get(key), bool):
            add(f"completeness.{key} must be a boolean")
    for key in (
        "max_invocations",
        "recorded_invocations",
        "dropped_invocations",
        "stack_mismatches",
        "unclosed_invocations",
    ):
        v = comp.get(key)
        if not _is_int(v) or v < 0:
            add(f"completeness.{key} must be a non-negative integer")
    if problems:
        raise TraceValidationError(problems, source)
    if comp["truncated"] and comp["complete"]:
        add("completeness: a truncated trace cannot be marked complete")
    if comp["truncated"] != (comp["dropped_invocations"] > 0):
        add("completeness.truncated must be true exactly when dropped_invocations > 0")
    if comp["recorded_invocations"] != len(invocations):
        add(
            f"completeness.recorded_invocations={comp['recorded_invocations']} but "
            f"{len(invocations)} invocations are present"
        )
    if len(invocations) > comp["max_invocations"]:
        add("more invocations present than completeness.max_invocations allows")

    # size limits
    if len(functions) > MAX_FUNCTIONS:
        add(f"too many functions ({len(functions)} > {MAX_FUNCTIONS})")
    if len(invocations) > MAX_INVOCATIONS:
        add(f"too many invocations ({len(invocations)} > {MAX_INVOCATIONS})")
    if problems:
        raise TraceValidationError(problems, source)

    # functions
    fn_ids: list[str] = []
    seen: set[str] = set()
    for i, f in enumerate(functions):
        if not isinstance(f, dict):
            add(f"functions[{i}] must be an object")
            continue
        fid, path, qn, line = f.get("id"), f.get("path"), f.get("qualname"), f.get("first_line")
        if not isinstance(fid, str) or not fid:
            add(f"functions[{i}].id must be a non-empty string")
            continue
        if fid in seen:
            add(f"functions[{i}].id {fid!r} is duplicated")
        seen.add(fid)
        fn_ids.append(fid)
        if not isinstance(path, str) or not _is_safe_relative_path(path):
            add(f"functions[{i}].path must be a project-relative path")
        if not isinstance(qn, str) or not qn:
            add(f"functions[{i}].qualname must be a non-empty string")
        if not _is_int(line) or line < 0:
            add(f"functions[{i}].first_line must be a non-negative integer")
    if problems:
        raise TraceValidationError(problems, source)

    # invocations
    n_fn = len(fn_ids)
    ends: list[int] = []
    starts: list[int] = []
    depths: list[int] = []
    call_counts: Counter[int] = Counter()
    for i, inv in enumerate(invocations):
        if len(problems) > MAX_REPORTED_PROBLEMS * 4:
            break
        if not isinstance(inv, dict):
            add(f"invocations[{i}] must be an object")
            starts.append(0), ends.append(0), depths.append(0)
            continue
        iid, fn, parent, depth = inv.get("id"), inv.get("fn"), inv.get("parent"), inv.get("depth")
        start, dur = inv.get("start_ns"), inv.get("duration_ns")
        st, entry = inv.get("status"), inv.get("entry")
        if iid != i:
            add(f"invocations[{i}].id must equal its index ({i})")
        if not _is_int(fn) or not 0 <= fn < n_fn:
            add(f"invocations[{i}].fn must reference a function index in [0, {n_fn})")
        if not _is_int(start) or start < 0:
            add(f"invocations[{i}].start_ns must be a non-negative integer")
            start = 0
        if not _is_int(dur):
            add(f"invocations[{i}].duration_ns must be an integer")
            dur = 0
        elif dur < 0:
            add(f"invocations[{i}].duration_ns is negative ({dur})")
            dur = 0
        if st not in INVOCATION_STATUSES:
            add(f"invocations[{i}].status must be one of {sorted(INVOCATION_STATUSES)}")
        if entry not in INVOCATION_ENTRIES:
            add(f"invocations[{i}].entry must be one of {sorted(INVOCATION_ENTRIES)}")
        if not _is_int(depth) or depth < 0:
            add(f"invocations[{i}].depth must be a non-negative integer")
            depth = 0
        if parent is None:
            if depth != 0:
                add(f"invocations[{i}] has no parent but depth {depth}")
        elif not _is_int(parent) or not 0 <= parent < i:
            add(f"invocations[{i}].parent must reference an earlier invocation")
        else:
            if depth != depths[parent] + 1:
                add(f"invocations[{i}].depth must be parent depth + 1")
            if start < starts[parent]:
                add(f"invocations[{i}] starts before its parent")
            elif start + dur > ends[parent] and st != "unclosed":
                add(f"invocations[{i}] ends after its parent")
        starts.append(start)
        ends.append(start + dur)
        depths.append(depth)
        if entry == "call" and _is_int(fn):
            call_counts[fn] += 1
    if problems:
        raise TraceValidationError(problems, source)

    # aggregates
    afns, edges = aggs.get("functions"), aggs.get("edges")
    if not isinstance(afns, dict):
        add("aggregates.functions must be an object keyed by function id")
        afns = {}
    if not isinstance(edges, list):
        add("aggregates.edges must be a list")
        edges = []
    if len(edges) > MAX_EDGES:
        add(f"too many edges ({len(edges)} > {MAX_EDGES})")
    id_set = set(fn_ids)
    for fid, a in afns.items():
        if fid not in id_set:
            add(f"aggregates.functions references unknown function {fid!r}")
            continue
        if not isinstance(a, dict):
            add(f"aggregates.functions[{fid!r}] must be an object")
            continue
        for key in ("calls", "resumes", "inclusive_ns", "self_ns", "max_depth"):
            v = a.get(key)
            if not _is_int(v) or v < 0:
                add(f"aggregates.functions[{fid!r}].{key} must be a non-negative integer")
        exc = a.get("exceptions", {})
        if not isinstance(exc, dict) or not all(
            isinstance(k, str) and _is_int(v) and v >= 0 for k, v in exc.items()
        ):
            add(f"aggregates.functions[{fid!r}].exceptions must map type names to counts")
    missing = id_set - set(afns)
    if missing:
        add(f"aggregates.functions is missing {len(missing)} function(s), e.g. {min(missing)!r}")
    for j, e in enumerate(edges):
        if not isinstance(e, dict):
            add(f"aggregates.edges[{j}] must be an object")
            continue
        caller, callee, n = e.get("caller"), e.get("callee"), e.get("calls")
        if caller is not None and caller not in id_set:
            add(f"aggregates.edges[{j}].caller references unknown function {caller!r}")
        if callee not in id_set:
            add(f"aggregates.edges[{j}].callee references unknown function {callee!r}")
        if not _is_int(n) or n < 1:
            add(f"aggregates.edges[{j}].calls must be a positive integer")
    if problems:
        raise TraceValidationError(problems, source)

    # Cross-check: with a full timeline, per-function call counts must match exactly.
    if not comp["truncated"]:
        for idx, fid in enumerate(fn_ids):
            if afns[fid]["calls"] != call_counts.get(idx, 0):
                add(
                    f"aggregates.functions[{fid!r}].calls={afns[fid]['calls']} does not match "
                    f"{call_counts.get(idx, 0)} recorded call invocations"
                )
                if len(problems) >= MAX_REPORTED_PROBLEMS:
                    break
    # Edge call totals per callee must equal the callee's calls.
    edge_totals: Counter[str] = Counter()
    for e in edges:
        edge_totals[e["callee"]] += e["calls"]
    for fid in fn_ids:
        if edge_totals.get(fid, 0) != afns[fid]["calls"]:
            add(f"edge call totals for {fid!r} do not match its call count")
            if len(problems) >= MAX_REPORTED_PROBLEMS:
                break
    if problems:
        raise TraceValidationError(problems, source)
    return data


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
        data = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise TraceValidationError(["file is not UTF-8 text"], src) from None
    except json.JSONDecodeError as exc:
        raise TraceValidationError(
            [f"not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"], src
        ) from None
    except RecursionError:
        raise TraceValidationError(["JSON nesting is too deep"], src) from None
    return validate_trace(data, src)


def write_json(
    data: Any, path: str | os.PathLike[str], *, overwrite: bool = False, compact: bool = False
) -> Path:
    """Write JSON atomically. Refuses to replace an existing file unless ``overwrite``.

    ``compact`` drops whitespace; traces use it because they can hold many invocations.
    """
    p = Path(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p} already exists (use --force to overwrite)")
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        if compact:
            json.dump(data, fh, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(data, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, p)
    return p

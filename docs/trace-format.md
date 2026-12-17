# Trace format, schema version 1

A trace is a UTF-8 JSON object written by `deltaframe record`. Traces are written without
whitespace; the examples below are formatted for reading. The authoritative validator is
`deltaframe.schema.validate_trace`.

```json
{
  "format": "deltaframe.trace",
  "schema_version": 1,
  "run": { ... },
  "status": { ... },
  "completeness": { ... },
  "functions": [ ... ],
  "invocations": [ ... ],
  "aggregates": { ... }
}
```

Readers must reject any `format` other than `"deltaframe.trace"` and any `schema_version`
they do not support. Unknown extra fields are ignored, so fields can be added without a
version bump; removing or changing the meaning of a field requires a new version.

## `run`

| field | type | notes |
|---|---|---|
| `id` | string | random UUID4 for this recording |
| `label` | string or null | from `--label` |
| `started_at` | string | ISO-8601 UTC, seconds precision |
| `script` | string | entry script, POSIX path relative to the root (required) |
| `root_name` | string | final component of the root directory only, never the full path |
| `argument_count` | int | number of script arguments; values are not stored |
| `python` | object | `implementation`, `version` (required) |
| `platform` | object | `system`, `machine` |
| `recorder` | object | `name`, `version`, `instrumentation` (`"sys.monitoring"`), `clock` (`"time.perf_counter_ns"`), `scope` |
| `git` | object or null | `commit` (HEAD sha), `dirty` (tracked changes under the root). No remote URLs. Null with `--no-git` or outside a repository |

## `status`

| field | type | notes |
|---|---|---|
| `outcome` | string | `completed` (normal end or exit code 0), `exit` (non-zero `SystemExit`), `exception` (uncaught exception), `interrupted` (KeyboardInterrupt) |
| `exit_code` | int or null | the code `python script.py` would have returned |
| `exception_type` | string or null | qualified type name of an uncaught exception; the message is never stored |
| `wall_duration_ns` | int ≥ 0 | target execution with instrumentation active, including state restoration |

## `completeness`

| field | type | notes |
|---|---|---|
| `complete` | bool | true only if nothing was dropped, all events paired, no threads ignored |
| `truncated` | bool | true exactly when `dropped_invocations > 0`; a truncated trace is never complete |
| `max_invocations` | int | the cap used while recording |
| `recorded_invocations` | int | must equal `len(invocations)` |
| `dropped_invocations` | int | invocations counted in aggregates but not stored individually |
| `stack_mismatches` | int | exit events that did not match the innermost open frame |
| `unclosed_invocations` | int | frames still open when recording stopped (duration ends at stop time) |
| `foreign_thread_events` | int | events from non-main threads, ignored |
| `notes` | string[] | human-readable explanations of the above |

## `functions`

Sorted by `id`. Invocations reference functions by **index** into this array.

| field | type | notes |
|---|---|---|
| `id` | string | `path:qualname`, with `@n` suffix when ambiguous (see architecture ADR-2). Unique |
| `path` | string | POSIX path relative to the root; absolute paths and `..` are rejected |
| `qualname` | string | `co_qualname`, e.g. `Square.area.<locals>.mul`, `<module>`, `<lambda>` |
| `first_line` | int | `co_firstlineno`; informational, not part of identity |
| `ambiguous` | bool (optional) | present and true for suffixed ids |

## `invocations`

One entry per *activation segment*, in start order. For ordinary functions a segment is the
whole call. For generators and coroutines, each `next()`/`send()`/`throw()` starts a new
segment (`entry` = `resume` or `throw`) that ends at the next `yield` or at the final return.

| field | type | notes |
|---|---|---|
| `id` | int | equals the array index |
| `fn` | int | index into `functions` |
| `parent` | int or null | id of the enclosing recorded invocation; must be smaller than `id` |
| `depth` | int | 0 for top-level; otherwise exactly `parent.depth + 1` |
| `start_ns` | int ≥ 0 | offset from recording start |
| `duration_ns` | int ≥ 0 | must end no later than the parent (unless `unclosed`) |
| `status` | string | `return`, `exception`, `yield`, `closed` (a generator/coroutine finished by `close()` / `GeneratorExit`; not counted as an exception), `unclosed` |
| `entry` | string | `call`, `resume`, `throw` |

## `aggregates`

Always computed over the *whole* run, including dropped invocations.

```json
"aggregates": {
  "totals": {"calls": 173, "functions": 11, "edges": 11, "max_depth": 4, "exceptions": 0},
  "functions": {
    "db.py:run_query": {"calls": 81, "resumes": 0, "inclusive_ns": 1234567,
                        "self_ns": 1234567, "max_depth": 4, "exceptions": {}}
  },
  "edges": [{"caller": "report.py:load_customer", "callee": "db.py:run_query", "calls": 80}]
}
```

- `calls` counts `entry == "call"` only; generator resumptions are in `resumes`.
- `inclusive_ns` counts only outermost activations (recursion is not double counted).
- `self_ns` is duration minus recorded direct children; time in unrecorded code (stdlib,
  C functions) is included.
- `exceptions` maps exception type names to the number of times one *escaped* this function
  (`PY_UNWIND`). An exception raised and caught inside the same function is not counted.
- `edges[].caller` is null for top-level calls.

## Validation rules (summary)

Rejected: wrong `format`; unsupported or non-integer `schema_version`; missing sections;
wrong types (booleans are not accepted as integers); negative durations or counters;
invocation ids that are not their index; dangling function or parent references; parents
that do not precede children; depth that is not parent depth + 1; children starting before
or ending after their parent; duplicate function ids; absolute, drive-qualified or `..`
paths; truncation that is hidden or claimed complete; aggregate call counts that disagree
with a complete timeline; edge totals that disagree with call counts; more than 200,000
functions, 5,000,000 invocations or 1,000,000 edges; files over 256 MiB (configurable with
`--max-trace-mb`); invalid UTF-8; invalid or excessively nested JSON.

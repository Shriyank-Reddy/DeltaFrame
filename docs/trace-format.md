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
| `git` | object or null | `commit` (HEAD sha), `dirty` (tracked files under the root differ from the commit; untracked files do not count), `untracked_files` (optional, since 0.1: non-ignored untracked files exist under the root; names are never stored). `dirty`/`untracked_files` are null when git could not tell (unknown, not clean). No remote URLs or branch names. `git` itself is null with `--no-git`, outside a repository or when git is unavailable |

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
| `complete` | bool | true only when every counter below that describes missing or unpaired data is zero |
| `truncated` | bool | true exactly when `dropped_invocations > 0`; a truncated trace is never complete |
| `max_invocations` | int | the cap used while recording |
| `recorded_invocations` | int | must equal `len(invocations)` |
| `dropped_invocations` | int | invocations counted in aggregates but not stored individually |
| `stack_mismatches` | int | exit events that did not match the innermost open frame |
| `unclosed_invocations` | int | frames still open when recording stopped (duration ends at stop time) |
| `foreign_thread_events` | int | calls/resumes of *project* functions on threads other than the recording thread; not recorded. Library code on other threads is not counted (traces written before this change counted every event, so they over-report) |
| `foreign_thread_functions` | string[] (optional) | `path:qualname` of project functions seen on other threads (at most 1,000) |
| `untracked_functions` | int (optional) | distinct functions not recorded because the 200,000-function limit was reached |
| `dropped_edge_calls` | int (optional) | calls not attributed to a caller→callee edge because the 1,000,000-edge limit was reached |
| `notes` | string[] | human-readable explanations of the above (at most 50) |

Optional fields are additive within schema v1: readers treat a missing counter as 0 and a
missing `foreign_thread_functions` as "unknown which functions". A capped timeline
(`truncated`) limits only what can be displayed; aggregates still cover the whole run.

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

Every field DeltaFrame reads is type-checked before it is hashed, compared or used in
arithmetic, so a hostile file produces a bounded list of field-specific problems (exit code
2), never a traceback. Rejected:

- **Envelope:** wrong `format`; unsupported or non-integer `schema_version`; missing
  sections; files over 256 MiB (`--max-trace-mb`); invalid UTF-8; invalid JSON or JSON
  nested more than 64 levels deep (traces use 5; checked before parsing, the same on
  every Python version); `NaN`, `Infinity`, floats that overflow and integers over 4,300 digits.
- **Types:** booleans posing as integers; lists or objects where an enum string is
  expected; integers outside 0..2^63−1; text over 4,096 characters or containing NUL.
- **Identity:** duplicate function ids; ids that are not `path:qualname` (or
  `path:qualname@n` when `ambiguous`); paths that are absolute, drive-qualified, use `\`,
  or contain empty, `.` or `..` segments.
- **Structure:** invocation ids that are not their index; dangling function or parent
  references; parents that do not precede children; depth that is not parent depth + 1;
  children starting before or ending after their parent; duplicate caller/callee pairs.
- **Consistency:** `complete` contradicting a non-zero counter; hidden or mislabeled
  truncation; a truncated timeline that does not hold exactly `max_invocations` entries;
  `aggregates.totals` that disagree with the per-function aggregates; edge totals that
  disagree with call counts (beyond `dropped_edge_calls`).
- **Timeline cross-checks:** with a complete timeline, per-function `calls` (entry `call`),
  `resumes` (entries `resume` and `throw`), `max_depth`, escaping-exception counts and every
  caller→callee count must equal what the invocations show. With a capped timeline only
  what the recorded prefix proves is checked: the prefix can never show more than the
  aggregates.
- **Limits:** more than 200,000 functions, 5,000,000 invocations or 1,000,000 edges.
  Validation stops after 100 problems; error messages show the first 25.

Unknown extra fields are allowed and preserved.

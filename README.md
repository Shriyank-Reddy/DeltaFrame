# DeltaFrame

Open-source runtime behavior comparison and regression detection for developers.

A code diff shows which lines changed. DeltaFrame records what a Python program actually
*did* when it ran (which functions were called, by whom, how often, how deep, which
exceptions escaped) and compares two recorded runs, so you can review a change against
measured behavior instead of guessing from the diff.

> **Status: pre-alpha (0.1.0.dev0).** The recording engine, trace format, comparison engine
> and CLI work and are tested. A minimal web viewer exists. There is no PR integration and
> no PyPI release yet.
> See [Project status](#project-status).

## Example

The repository has a small order-report application in two versions
([`examples/orders`](examples/orders)). Both print exactly the same report. The modified
version looks up each order's customer individually (an "N+1 query" pattern) against a real
in-memory SQLite database.

```console
$ deltaframe record --root examples/orders/baseline --script main.py --out baseline.json
$ deltaframe record --root examples/orders/modified --script main.py --out modified.json
$ deltaframe compare baseline.json modified.json
DeltaFrame comparison
  baseline  main.py  completed  16 calls  max depth 4  ...
  modified  main.py  completed  173 calls  max depth 4  ...
  functions +1 / -2, 1 with changed call counts; call edges +2 / -3
  findings  1 high, 8 info
  worst regression severity: high

[HIGH] db.py:run_query is called 81 times instead of 2
    at db.py:44
    baseline calls: 2
    modified calls: 81
    additional calls: 79
    relative change text: +3950.0%
    rule: added >= 10 calls and modified/baseline >= 5x
(8 informational findings hidden; use --show-info to list them)
```

That output was produced by running the two programs; nothing in it is hand-written.
The generated traces and comparisons for all three example scenarios are committed under
[`examples/artifacts/`](examples/artifacts) and can be regenerated with
`python scripts/generate_demo_artifacts.py`. Timings are elided above (`...`) because they
change on every run; call counts and call paths do not.

## Install (from source)

Requires **Python 3.12+** (DeltaFrame uses `sys.monitoring`, PEP 669). No runtime
dependencies.

```bash
git clone https://github.com/Shriyank-Reddy/DeltaFrame.git
cd DeltaFrame
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
```

## Usage

```bash
# Record: run SCRIPT (inside ROOT) as __main__; arguments after -- go to the script
deltaframe record --root path/to/project --script main.py --out run.json [-- args...]

# Compare two traces; optional JSON / Markdown outputs; fail CI on serious regressions
deltaframe compare baseline.json modified.json --out comparison.json \
    --markdown comparison.md --fail-on high

# Summarize and validate a trace; --tree prints the chronological call tree
deltaframe inspect run.json --tree
deltaframe validate run.json other.json
```

`python -m deltaframe ...` works the same way. Output files are never overwritten unless
you pass `--force`.

| exit code | meaning |
|---|---|
| 0 | success |
| 1 | internal error |
| 2 | usage error or invalid input (bad arguments, invalid/unsupported trace) |
| 3 | `record`: the target program did not complete successfully (the trace is still written) |
| 4 | `compare`: a conclusive regression at or above `--fail-on` severity was found |
| 5 | `compare`: `--fail-on-inconclusive` was given and an unreliable recording makes the result inconclusive |

## What is recorded

For every call to a Python function **defined under `--root`** on the main thread:
function identity (`path:qualname`, path relative to the root), invocation id, parent
invocation, depth, start offset and duration from `time.perf_counter_ns`, and how the
frame exited (return, exception, yield). Per-function aggregates (calls, generator resumes,
inclusive and self time, max depth, escaping exception *types*) and caller→callee edge
counts are always complete, even if the per-invocation timeline hits its size cap.

What is **not** recorded: argument values, local variables, return values, exception
messages, environment variables, source code, absolute paths, script arguments. Standard
library and installed packages are excluded from recording. Details:
[docs/security.md](docs/security.md).

## What the comparison reports

Deterministic, evidence-backed findings: added/removed functions and call paths, call-count
increases and decreases, call-depth growth, newly escaping exceptions, program outcome
changes, and (qualified) timing changes. Every finding includes the baseline and modified
values it was derived from and the rule that fired. Severity rules are fixed and documented
in [docs/comparison.md](docs/comparison.md).

Timing deserves a warning. Durations come from one *instrumented* run per side. The
recorder adds overhead (see below), and small programs are dominated by import and warm-up
costs: an early version of the artifact generator recorded both versions in one process, and
the second one looked faster simply because `sqlite3` was already imported. Timing findings
are therefore marked `unconfirmed` and never rated
above `low`. Structural findings (call counts, paths, exceptions) are the reliable signal.

## Overhead (measured)

Measured with `python benchmarks/run_benchmarks.py --runs 7` on one Windows 11 machine,
CPython 3.14.7 ([full results](benchmarks/results/2026-12-16-windows-py3.14.7.json),
[methodology](docs/benchmarks.md)):

| workload | recorded calls | plain | instrumented execution | ratio |
|---|---:|---:|---:|---:|
| orders example (modified) | 173 | 5.0 ms | 10.4 ms | 2.1x |
| pricing example (modified) | 605 | 4.3 ms | 10.3 ms | 2.4x |
| recursive fib (worst case: tiny functions) | 13,513 | 3.1 ms | 55.8 ms | 18.2x |

Roughly 4 µs per recorded call on this machine, plus ~5 ms fixed setup. Treat DeltaFrame as
a behavior recorder, not a profiler for absolute performance numbers.

## Project status

**Implemented**

- `sys.monitoring` recorder with scope filtering, recursion, generators, exception exits,
  bounded timeline with explicit truncation, and guaranteed hook/interpreter-state restoration
- Versioned JSON trace format (v1) with strict validation and size limits
- Deterministic comparison engine with documented severity rules
- CLI: `record`, `compare`, `inspect`, `validate`; Markdown report for PR comments
- Three example scenarios with intentionally introduced regressions
- Test suite (unit, integration, privacy/security) and a benchmark harness
- GitHub Actions workflow (lint, tests, package build, example comparison, web build)
- Minimal web viewer ([`web/`](web)): overview, interactive call-graph comparison
  (React Flow), findings with evidence, local file import

**Not implemented yet (roadmap)**

- Web viewer timeline/playback, raw-trace loading, Playwright tests, public deployment
- Repeated-run timing statistics to confirm or reject timing changes
- Comparing two Git revisions in one command; GitHub PR integration
- Thread, asyncio and multiprocessing support
- Other languages

## Documentation

- [Architecture and design decisions](docs/architecture.md)
- [Trace format specification](docs/trace-format.md)
- [Comparison rules](docs/comparison.md)
- [Security and privacy model](docs/security.md)
- [Benchmarks](docs/benchmarks.md)
- [Known limitations](docs/limitations.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## Safety note

`deltaframe record` runs the script you point it at, in-process, with your permissions,
exactly like `python script.py`. It is not a sandbox. Only record code you trust.

## License

MIT, see [LICENSE](LICENSE).

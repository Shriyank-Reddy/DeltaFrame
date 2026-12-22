# DeltaFrame

**See what your Python program does differently after a code change.**

A code diff shows which lines changed. DeltaFrame records what a Python program actually
*did* when it ran (which functions were called, by whom, how often, how deep, which
exceptions escaped) and compares two recorded runs, so you can review a change against
measured behavior instead of guessing from the diff.

> **Status: pre-alpha (0.1.0).** The recorder, comparison engine, CLI, web viewer and GitHub
> Action work and are tested. There is no PyPI package or Marketplace action:
> [install it from source](#install-from-source). See [Project status](#project-status).

**[Open the live viewer](https://deltaframe-demo.web.app)** to try three recorded examples,
compare two Python files as text, or open your own recordings. Files stay in the browser.
To record your own code, [install the CLI from source](#install-from-source).

![The DeltaFrame viewer showing the orders example: run_query called 81 times instead of 2](docs/images/viewer-overview.png)

<sub>The viewer on the committed orders example recordings (a real screenshot of the
production build, taken by the Playwright suite).</sub>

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
  verdict   regression found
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
    ratio: 40.5x
    relative change text: +3950.0%
    rule: added >= 10 calls and modified/baseline >= 5x
(8 informational findings hidden; use --show-info to list them)
```

That output was produced by running the two programs; nothing in it is hand-written.
The generated traces and comparisons for all three example scenarios are committed under
[`examples/artifacts/`](examples/artifacts) and can be regenerated with
`python scripts/generate_demo_artifacts.py`. Timings are elided above (`...`) because they
change on every run, and a run can add a low-confidence timing note to the informational
count. Call counts and call paths do not change.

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

# Record two Git commits in temporary worktrees and compare them in one step
deltaframe compare-revisions HEAD~1 HEAD --script main.py --out out/comparison.json \
    --markdown out/report.md --save-traces out/traces --fail-on high [--repeat 3 --warmup 1]

# Summarize and validate a trace; --tree prints the chronological call tree
deltaframe inspect run.json --tree
deltaframe validate run.json other.json
```

`python -m deltaframe ...` works the same way. Output files are never overwritten unless
you pass `--force`. `compare-revisions` never touches your checkout and does not include
uncommitted changes; see [docs/revisions.md](docs/revisions.md).

| exit code | meaning |
|---|---|
| 0 | success |
| 1 | internal error |
| 2 | usage error or invalid input (bad arguments, invalid/unsupported trace, bad revision) |
| 3 | the target program did not complete (`record` still writes the trace); `compare-revisions`: a recording failed or timed out |
| 4 | a conclusive regression at or above `--fail-on` severity was found |
| 5 | `--fail-on-inconclusive` was given and an unreliable recording makes the result inconclusive |

For `compare-revisions`, 4 takes precedence over 5, and 5 over 3.

## Web viewer

```bash
cd web
npm ci
npm run dev        # http://localhost:5173, then choose "Try an example"
```

The viewer starts on a welcome page with a committed example. It accepts two kinds of file:

- **Two `.py` files**: a line-by-line text comparison. The files are not run.
- **DeltaFrame recordings** (`.json`): the runtime comparison. You can open a comparison, one trace, two traces, or a comparison with both traces in any order (matched by run id).

Both are read in the browser tab: they are not uploaded, stored or put in the URL. Files over
50 MiB, or over 200 MiB together, are rejected before they are read.

If the host enables Google sign-in, you can save short comparison summaries (call totals,
date and example name) on the current device. See the live viewer's
[privacy notice](https://deltaframe-demo.web.app/privacy.html) for details.

A runtime comparison offers:

- **Overview**: the most important finding in one headline and one sentence, with a
  button that jumps to where it happened; the evidence and the rule that fired are under
  Details.
- **Timeline**: both recordings as call stacks on a shared time ruler, replayed at a
  labelled speed, with zoom, pan, search, stepping through occurrences and a text version.
- **Call graph**: the neighborhood of the selected function, with call counts on both
  sides.
- **Findings**: searchable and filterable.

It also has an inspector, an in-memory history, JSON and Markdown downloads, and share
links for demo state only.

![Timeline replay of both orders recordings, zoomed to the 81 run_query calls](docs/images/viewer-timeline.png)

## In CI

`action.yml` is a composite GitHub Action: it compares the pull request's base and head
commits, writes the report to the job summary, fails on `fail-on`, and can optionally update
one PR comment (off by default). See [docs/github-action.md](docs/github-action.md) for the
workflow, its permissions and its security model.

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

Timing deserves a warning. Durations are *instrumented*: the recorder adds overhead (see
below), and small programs are dominated by import and warm-up costs. Single-run timing
findings are marked `unconfirmed`; with `compare-revisions --repeat N` they use paired
medians and must agree in every pair (`repeated`). Either way they are never rated above
`low`. Structural findings (call counts, paths, exceptions) are the reliable signal. What
this means on a real change: [docs/usefulness.md](docs/usefulness.md).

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

- `sys.monitoring` recorder with scope filtering (virtual environments and installed
  packages excluded), recursion, generators, exception exits, bounded timeline with explicit
  truncation, and guaranteed hook/interpreter-state restoration
- Versioned JSON trace format (v1) with strict validation and size limits
- Deterministic comparison engine with documented severity rules, reliability tracking and
  inconclusive findings
- CLI: `record`, `compare`, `compare-revisions` (disposable worktrees, timeouts, repeated
  paired runs), `inspect`, `validate`; Markdown reports safe for PR comments
- Web viewer: overview, timeline replay, call graph, findings, inspector, local import;
  Playwright end-to-end tests and a measured large-recording run
- Composite GitHub Action with job summary and opt-in PR comment; CI on Linux and Windows,
  Python 3.12–3.14
- Three example scenarios with intentionally introduced regressions, checked in CI

**Not implemented (roadmap)**

- PyPI package (the name `deltaframe` belongs to an unrelated project there, so do not
  `pip install deltaframe`), Marketplace listing
- Threads beyond the main thread, asyncio task attribution, multiprocessing
- Gating on call volume: many calls to new functions are reported as advisory findings
  only, until validated on real projects ([docs/usefulness.md](docs/usefulness.md#4-gap-found-now-reported-as-advisory-many-calls-in-new-functions))
- Other languages

## Documentation

- [Architecture and design decisions](docs/architecture.md)
- [Trace format specification](docs/trace-format.md)
- [Comparison rules](docs/comparison.md) · [Comparing Git revisions](docs/revisions.md)
- [GitHub Action](docs/github-action.md) · [Usefulness validation](docs/usefulness.md)
- [Security and privacy model](docs/security.md) · [Report a security issue](SECURITY.md)
- [Benchmarks](docs/benchmarks.md)
- [Known limitations](docs/limitations.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## Safety note

`deltaframe record` runs the script you point it at, in-process, with your permissions,
exactly like `python script.py`. `compare-revisions` and the GitHub Action run the project's
code at both commits. None of this is a sandbox. Only record code you trust.

## How it was built

Built by Shriyank Reddy with AI assistance (Claude Code and Codex); commits made with Claude
carry a co-author line. Design decisions and their reasons are in
[docs/architecture.md](docs/architecture.md).

## License

MIT, see [LICENSE](LICENSE).

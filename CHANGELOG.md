# Changelog

All notable changes are documented here. The project follows semantic versioning
from 0.1.0 on.

## [Unreleased]

### Added
- Viewer: a welcome page that says what DeltaFrame does, opens an example, compares two
  `.py` files as text, and opens recordings by drag and drop.
- Viewer: page description and link-preview text.
- Viewer: optional Google sign-in on the hosted demo, with short comparison summaries saved in
  the browser only.
- Viewer: a privacy page covering the hosting provider, sign-in, open files and saved history.
- Viewer: a Terms of Use page and a private route for security reports.

### Changed
- Viewer: redesigned overview with an activity chart and headline metrics.
- Viewer: the welcome page says that `.py` files are compared as text and are not run.
- Viewer: the recording guide warns that `deltaframe` on PyPI is an unrelated project.

### Security
- Viewer: file sizes, the total and the number of files are checked before any file is read, both
  when importing and when attaching recordings to a comparison.
- Hosted demo: a content security policy limits scripts and connections to the site and the
  Google sign-in endpoints. The browser tests run under the same headers.

### Fixed
- Viewer: a clear message when Google sign-in is not set up for the site.
- Viewer: keyboard focus moves to the result when a comparison opens from the welcome page.
- README: the example output matches what the CLI prints.

## [0.1.0] - 2026-12-19

### Added
- `sys.monitoring`-based recorder for Python 3.12+: project-scoped function calls, parent
  links, depth, monotonic timings, generator resumes, exception exits (type only), bounded
  invocation timeline with explicit truncation, complete aggregates, guaranteed restoration
  of hooks and interpreter state.
- Trace format v1 with strict validation and size limits (`docs/trace-format.md`).
- Deterministic comparison engine with documented severity rules (`docs/comparison.md`).
- CLI: `record`, `compare` (JSON/Markdown output, `--fail-on`), `inspect` (`--tree`),
  `validate`.
- Example scenarios: SQLite N+1 queries (`orders`), dropped cache / repeated parsing
  (`pricing`), newly introduced exception (`inventory`), with generated artifacts.
- Benchmark harness and first measured results.
- Test suite: recorder, schema validation, comparison, CLI integration, privacy.
- GitHub Actions CI.
- Reliability model: findings carry `inconclusive` and reasons when a recording is truncated,
  incomplete or failed; the verdict is regression, inconclusive or no regression;
  `--fail-on-inconclusive` (exit 5).
- `compare-revisions`: record two Git commits in disposable detached worktrees (hooks and
  fsmonitor disabled, fresh interpreter per run, per-run timeout that kills the process
  tree, cleanup in every case), `--dry-run`, `--save-traces`.
- `--repeat N` / `--warmup W`: alternating paired runs, structural stability checks
  (`varies_between_runs`), paired timing with median, IQR and per-pair direction
  (`repeated` confidence).
- Web viewer rebuilt on real recordings: validated import of comparisons and traces (in any
  order, matched by run id, nothing uploaded), overview with evidence and rules, timeline
  replay with zoom, search and a text alternative, call graph, findings, inspector, history,
  JSON/Markdown downloads, demo share links, keyboard navigation and responsive layouts.
- Beginner-first overview: one plain headline with the counts from the finding, one
  sentence naming the changed caller, and one "See where it happened" button that opens the
  timeline at the first changed call. Evidence, rules and output checks sit under Details;
  the inspector starts closed; downloads and history are under More.
- Playwright end-to-end tests (also under the `/DeltaFrame/` base path) and a measured
  large-recording run (`docs/benchmarks.md`).
- Composite GitHub Action (`action.yml`) with job summary, outputs and an opt-in PR comment
  that is updated in place (`docs/github-action.md`); `python -m deltaframe.ci`.
- CI: exact evidence assertions on recordings from the installed wheel, an action job
  against a two-commit repository, Chromium end-to-end tests with screenshots.
- Manual, inert GitHub Pages workflow for the static demo.
- Usefulness validation on planted regressions and on a real refactor
  (`docs/usefulness.md`).
- Advisory call-volume findings `excessive_new_function_calls` and `total_calls_increased`
  with callers, contributors and shares of growth; never part of the verdict or
  `--fail-on`; thresholds via `--new-function-min-calls` and `--total-calls-min-added`.

### Changed
- Git metadata is captured before the target runs, so files the run writes (such as
  `__pycache__`) are no longer reported as untracked files of the recorded commit.
- Trace loading enforces an explicit JSON nesting limit (64 levels) before parsing, the same
  on every Python version and in the viewer.
- Markdown reports escape all recorded names and cap their size, so they are safe to post
  as PR comments.
- Virtual environments and conda environments inside the project root are excluded from
  recording.

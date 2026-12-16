# Changelog

All notable changes are documented here. The project follows semantic versioning once
it reaches 0.1.0.

## [Unreleased]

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

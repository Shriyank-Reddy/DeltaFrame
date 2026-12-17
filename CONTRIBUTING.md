# Contributing

Thanks for your interest. DeltaFrame is early, so issues describing real use cases
(what you tried to compare, what you expected, what you got) are as valuable as code.

## Development setup

```bash
git clone https://github.com/Shriyank-Reddy/DeltaFrame.git
cd DeltaFrame
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
```

Python 3.12 or newer is required.

## Checks to run before opening a pull request

```bash
ruff check .
ruff format --check .
pytest
python scripts/generate_demo_artifacts.py --out out/artifacts   # end-to-end smoke test
```

## Ground rules

- **No fabricated data.** Example output, docs and tests must come from real executions.
  If you change the recorder or comparison, regenerate `examples/artifacts/` with
  `python scripts/generate_demo_artifacts.py` and commit the result.
- **No new runtime dependencies** without discussing the reason in an issue first.
- **Privacy is a feature.** Never add recording of argument values, locals, return values,
  exception messages, environment variables or absolute paths. If a feature seems to need
  one, open an issue.
- **Tests must test behavior.** Add a test that fails without your change. Do not weaken an
  existing assertion to make a change pass.
- **Schema changes**: adding optional fields is fine in v1; removing or changing the meaning
  of a field needs a schema version bump, a validator update and a note in
  `docs/trace-format.md`.
- Keep the README honest: list a feature as implemented only once it works and is tested.

## Layout

```
src/deltaframe/   recorder, runner, schema, comparison, reporting, cli
tests/            unit/, integration/ (runs the CLI on the examples), security/
examples/         baseline/modified pairs with intentionally introduced regressions
benchmarks/       benchmark harness, workloads and committed results
docs/             architecture, trace format, comparison rules, security, limitations
```

# DeltaFrame

**Catch changes in how your Python code runs, even when the output stays the same.**

DeltaFrame records two runs of a Python program and compares which functions ran, how often
they ran, and which exceptions escaped. Use it to spot extra work or changed behavior that a
test checking only the final output might miss.

[**Try the live demo**](https://deltaframe-demo.web.app/) · [Run the example locally](#quickstart) · [Use it in GitHub Actions](#use-it-in-ci)

## Same report. 2 → 81 database queries.

Both versions of the [Orders example](examples/orders) print the same report. The updated
version looks up customers one order at a time. DeltaFrame flags the extra work and points to
the function responsible, `db.py:run_query`.

1. Open the [viewer](https://deltaframe-demo.web.app/) and choose **Try an example**.
2. In **Orders**, click **Replay finding** to jump to the changed calls in the timeline.
3. In **Overview**, look for the before-and-after counts under **Evidence**. Open the comparison details to see the rule.

![DeltaFrame's Orders example showing that the same report took 81 database queries instead of 2](docs/images/viewer-overview.png)

## Quickstart

You need **Python 3.12 or newer** and Git. The CLI has no runtime dependencies. Install it from
source. The PyPI package named `deltaframe` belongs to another project.

~~~bash
git clone https://github.com/Shriyank-Reddy/DeltaFrame.git
cd DeltaFrame
python -m venv .venv
~~~

Activate the environment with `source .venv/bin/activate` on macOS or Linux, or
`.venv\Scripts\Activate.ps1` in Windows PowerShell. Then install and run the bundled example:

~~~bash
python -m pip install .
deltaframe record --root examples/orders/baseline --script main.py --out baseline.json
deltaframe record --root examples/orders/modified --script main.py --out modified.json
deltaframe compare baseline.json modified.json --out orders-comparison.json
~~~

Look for the **high-severity** finding that `db.py:run_query` went from **2 to 81 calls**.
To explore it visually, open all three JSON files together in the viewer. Pre-recorded
traces for Orders, Pricing, and Inventory are also in [`examples/artifacts/`](examples/artifacts/).

**Only record Python code you trust.** The CLI and GitHub Action execute the selected script
with their current permissions. The browser viewer displays the files you open.

## Compare your own code

From a Git repository, run this to compare the latest commit with its parent. The script
must exist at both commits. DeltaFrame runs each revision in a temporary checkout and
leaves your working copy alone.

~~~bash
deltaframe compare-revisions HEAD~1 HEAD --script main.py --out comparison.json
~~~

| I want to… | Use |
| --- | --- |
| Record a script, including uncommitted changes | `deltaframe record --root . --script main.py --out run.json` |
| Compare two saved recordings | `deltaframe compare before.json after.json` |
| See a recording's call tree | `deltaframe inspect run.json --tree` |
| Check whether a recording is valid | `deltaframe validate run.json` |

See [Comparing Git revisions](docs/revisions.md) for timeouts, repeated runs, and exit codes.
Use `--force` if you intentionally want to overwrite an existing output file.

## What the viewer can open

| Open | What you get |
| --- | --- |
| Two `.py` files | A line-by-line text comparison without running either file |
| A comparison JSON | A summary of the observed changes and the evidence behind them |
| A trace JSON, two traces, or a comparison with its traces | A closer look at the recorded calls, including the timeline and call graph when the required recordings are available |

Files you open stay in the browser tab. The viewer checks size limits before reading them.
Optional Google sign-in, where available, lets you save brief summaries in that browser.
See the [viewer privacy notice](https://deltaframe-demo.web.app/privacy.html).

To run the viewer locally, open `web/` in a terminal, run `npm ci`, then run `npm run dev`.

## Use it in CI

The [GitHub Action](docs/github-action.md) records both revisions and writes a Markdown report
to the Actions job summary. Add `--fail-on high` to a CLI comparison to return exit code 4
when a conclusive regression reaches that severity. PR comments are optional and off by default.

## What to trust in a report

- **Call counts, call paths, and exception types** are the main evidence. Findings show the
  before-and-after values and the rule that produced them. Large call volumes in newly added
  functions are advisory.
- **Timing** includes recorder overhead, so treat it as a clue. Timing findings are capped at
  low severity. Repeated paired runs are available for comparisons between commits.
- **Coverage** is limited to Python functions under the project root on the main thread.
  Recordings include relative paths and function names. Argument values, locals, return
  values, exception messages, environment variables, and source code are excluded.

## Learn more

- [Architecture](docs/architecture.md) · [Trace format](docs/trace-format.md) · [Comparison rules](docs/comparison.md)
- [Security and privacy](docs/security.md) · [Report a security issue](SECURITY.md) · [Known limitations](docs/limitations.md)
- [Benchmarks](docs/benchmarks.md) · [Validation on real changes](docs/usefulness.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

DeltaFrame is pre-alpha (`v0.1.0`). Built by Shriyank Reddy with AI assistance from Claude Code and Codex.

# GitHub Action

The repository root contains a composite action (`action.yml`) that runs
`deltaframe compare-revisions` on a pull request, writes the Markdown report to the job
summary, and fails the job on a conclusive regression at or above `fail-on`.

It has not been published to the GitHub Marketplace and there is no release tag yet. Until
then, reference a specific commit of this repository (replace `<commit-sha>` below) or copy
the action into your own repository.

```yaml
# .github/workflows/deltaframe.yml
name: Runtime behavior
on:
  pull_request:

permissions:
  contents: read

jobs:
  deltaframe:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0          # both commits must be available
      - uses: Shriyank-Reddy/DeltaFrame@<commit-sha>
        with:
          script: main.py         # relative to root
          root: .
          fail-on: high
          # repeat: "3"           # paired timing statistics
          # warmup: "1"
```

If the script needs third-party packages, install them before the action for the **same**
`python-version` (for example `actions/setup-python` with that version, then
`pip install -r requirements.txt`): the action's own `setup-python` step selects the same
interpreter, and both commits are recorded with it.

## Inputs

| input | default | meaning |
|---|---|---|
| `script` | (required) | entry script, relative to `root` |
| `root` | `.` | project directory inside the repository |
| `working-directory` | `.` | a directory inside the repository |
| `base` | PR base commit, else `HEAD~1` | baseline revision |
| `head` | `HEAD` | modified revision |
| `fail-on` | `high` | `critical`, `high`, `medium`, `low` or `none` |
| `fail-on-inconclusive` | `false` | also fail when the result is inconclusive |
| `repeat`, `warmup` | `1`, `0` | repeated runs (see [comparison.md](comparison.md#repeated-runs)) |
| `timeout` | `600` | seconds per recording |
| `python-version` | `3.12` | interpreter for the recordings |
| `comment` | `false` | create or update one PR comment with the report |

Outputs: `verdict`, `worst-severity`, `exit-code`, `comparison` and `report` (file paths).
The recordings are kept in `$RUNNER_TEMP/deltaframe/traces`; upload them with
`actions/upload-artifact` to open them in the viewer.

## Security model

- **Use `pull_request`, never `pull_request_target`.** The action executes the project's code
  at both commits. On `pull_request`, code from a fork runs with a read-only token and no
  secrets.
- Inputs reach the shell only through environment variables. Nothing from the event payload
  or the inputs is interpolated into a script.
- The workflow needs only `contents: read`. The optional comment needs
  `pull-requests: write`. Add it only if you set `comment: true`:

  ```yaml
  permissions:
    contents: read
    pull-requests: write
  ```

  With a fork's read-only token the comment cannot be posted; the step logs a warning and the
  job result is unchanged. The comment is found by a hidden marker and updated in place, so
  repeated pushes do not add comments.
- The report contains function names, file paths and counts from the recorded code, escaped
  for Markdown. It contains no program output, arguments, values or environment variables.
  Function and file names can still be sensitive in a private repository whose PR comments
  are visible to more people.

## How it is tested

- `tests/unit/test_workflows.py` checks that no `run:` block in the action or the workflows
  contains an expression, that `pull_request_target` is never used, that workflows default to
  read-only permissions, that the comment is opt-in, and runs the action's comparison script
  with `bash` against a temporary repository.
- `tests/unit/test_ci.py` exercises the summary, outputs and comment code against a local mock
  of the GitHub API (pagination, create, update, 403, truncation). No real API is called.
- The `action` job in CI runs the action twice against a two-commit repository built from
  `examples/orders`: once gated (must fail with exit code 4) and once with `fail-on: none`.

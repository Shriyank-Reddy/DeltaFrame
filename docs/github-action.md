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
| `base` | the base side of `head` (see below) | baseline revision |
| `head` | the checked-out commit | modified revision |
| `fail-on` | `high` | `critical`, `high`, `medium`, `low` or `none` |
| `fail-on-inconclusive` | `false` | also fail when the result is inconclusive |
| `repeat`, `warmup` | `1`, `0` | repeated runs (see [comparison.md](comparison.md#repeated-runs)) |
| `timeout` | `600` | seconds per recording |
| `python-version` | `3.12` | interpreter for the recordings |
| `comment` | `false` | create or update one PR comment with the report |

Outputs: `verdict`, `worst-severity`, `exit-code`, `comparison` and `report` (file paths),
and the commits that were recorded: `base-sha`, `head-sha`, `pr-head-sha` and `head-kind`.
The recordings are kept in `$RUNNER_TEMP/deltaframe/traces`; upload them with
`actions/upload-artifact` to open them in the viewer.

## Which commits are compared

On `pull_request`, `actions/checkout` checks out a commit GitHub creates by merging the PR
head into the base branch, not the PR head itself. The action resolves both sides to commit
SHAs before recording, logs them, writes them to the job summary and to its outputs:

| `head` | `head-kind` | default baseline | what the comparison shows |
|---|---|---|---|
| default, on `pull_request` | `pr-merge` | the merge commit's first parent (the base branch tip it was built on) | what merging the PR would change on the base branch (the intended default) |
| `${{ github.event.pull_request.head.sha }}` | `pr-head` | the merge base of the PR head and the base branch | the PR's own commits, as in the PR's diff view |
| anything else (`push`, a SHA, a branch) | `commit` | the PR base commit on pull requests, otherwise the parent of `head` | that commit against its baseline |

An explicit `base` always wins. Both commits must be in the checkout: use `fetch-depth: 0`
(the merge-base case needs the history). If the PR head is not the merge commit's second
parent (for example a custom `ref` in `actions/checkout`), `head-kind` is `commit`.

## Security model

- **Use `pull_request`, never `pull_request_target`.** The action executes the project's code
  at both commits. On `pull_request`, code from a fork runs with a read-only token and no
  secrets.
- Inputs reach the shell only through environment variables. Nothing from the event payload
  or the inputs is interpolated into a script.
- The project's code runs without the runner's command files (`GITHUB_ENV`, `GITHUB_PATH`,
  `GITHUB_OUTPUT`, `GITHUB_STATE`, `GITHUB_STEP_SUMMARY`) or runtime tokens in its
  environment, so it cannot change later steps' environment or outputs through them. This is
  not a sandbox: it still runs as the job's user, on the job's filesystem.
- The workflow needs only `contents: read`. Consider `persist-credentials: false` on
  `actions/checkout`, so the checkout token is not left in `.git/config` for the project's
  code to read.
- The comment is off by default. There are two ways to turn it on:

  **Recommended: a separate job.** The job that runs the project's code keeps read-only
  permissions and uploads the report; a second job, which never checks out or runs that code,
  holds `pull-requests: write` and posts it with the `comment` sub-action. DeltaFrame is
  installed there from the action's own ref, and the PR number comes from that job's own
  event payload.

  ```yaml
  jobs:
    deltaframe:
      runs-on: ubuntu-latest
      permissions:
        contents: read
      steps:
        - uses: actions/checkout@v7
          with:
            fetch-depth: 0
            persist-credentials: false
        - uses: Shriyank-Reddy/DeltaFrame@<commit-sha>
          with:
            script: main.py
        - if: always()
          uses: actions/upload-artifact@v7
          with:
            name: deltaframe-report
            path: ${{ runner.temp }}/deltaframe/report.md
    comment:
      needs: deltaframe
      if: always() && github.event_name == 'pull_request'
      runs-on: ubuntu-latest
      permissions:
        pull-requests: write
      steps:
        - uses: actions/download-artifact@v7
          with:
            name: deltaframe-report
        - uses: Shriyank-Reddy/DeltaFrame/comment@<commit-sha>
          with:
            report: report.md
  ```

  The report text is that first job's output: it is capped at 60,000 characters and posted
  only to this pull request, but whoever controls the PR's code could change it.

  **Simpler: `comment: true` in the same job.** The comment step then runs in the job that
  ran the project's code, after it, with a write token. Use it only when the code being
  compared is trusted (for example no fork PRs), and grant the permission for that job:

  ```yaml
  permissions:
    contents: read
    pull-requests: write
  ```

  Either way, with a fork's read-only token the comment cannot be posted; the step logs a
  warning and the job result is unchanged. The comment is found by a hidden marker and updated
  in place, so repeated pushes do not add comments.
- The report contains function names, file paths and counts from the recorded code, escaped
  for Markdown. It contains no program output, arguments, values or environment variables.
  Function and file names can still be sensitive in a private repository whose PR comments
  are visible to more people.

## How it is tested

- `tests/unit/test_workflows.py` checks that no `run:` block in the action or the workflows
  contains an expression, that `pull_request_target` is never used, that workflows default to
  read-only permissions, that the comment is opt-in and that the `comment` sub-action never
  checks out or runs project code. It runs the action's comparison script with Git Bash (or
  `bash` on Linux and macOS) against temporary repositories: a plain two-commit history, a
  GitHub-style PR merge commit (`pr-merge`, baseline = first parent), the PR head (`pr-head`,
  baseline = merge base), a missing head, and a target that checks it cannot see the runner's
  command files.
- `tests/unit/test_ci.py` exercises the summary, outputs and comment code against a local mock
  of the GitHub API (pagination, create, update, 403, truncation). No real API is called.
- The `action` job in CI runs the action twice against a two-commit repository built from
  `examples/orders`: once gated (must fail with exit code 4) and once with `fail-on: none`.

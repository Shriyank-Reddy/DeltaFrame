# Comparing two Git revisions

```bash
deltaframe compare-revisions HEAD~1 HEAD --script main.py \
    --out out/comparison.json --markdown out/report.md \
    --save-traces out/traces --fail-on high
```

`compare-revisions` records the same script at two commits and compares the recordings, in
one command. It is equivalent to checking out each revision, running `deltaframe record`
there, and running `deltaframe compare`, without touching your checkout.

## What happens

1. Both revisions are resolved to commit ids (`git rev-parse --verify REV^{commit}`).
   Revisions that look like options, contain control characters or do not name a commit are
   refused with exit code 2. The script must exist at both commits.
2. A temporary directory is created and each commit is checked out into it with
   `git worktree add --detach`. Repository hooks are disabled for these checkouts (an empty
   `core.hooksPath`) and `core.fsmonitor` is off.
3. Each revision is recorded by a **fresh interpreter**:
   `python -P -m deltaframe record --root <worktree>/<root> --script <script> ...`, with the
   worktree's root as the working directory. `-P` keeps a folder named `deltaframe` in the
   project from replacing the installed tool. The target's output goes to a log file; its
   last lines are shown when a recording fails.
4. The traces are validated and compared with the same rules as `deltaframe compare`.
5. The worktrees are removed (`git worktree remove --force`, then `git worktree prune`) and
   the temporary directory is deleted: after success, errors, timeouts and Ctrl+C.

Your branch, index, working tree, stash and untracked files are not touched.
**Uncommitted changes are not part of either revision**; the command says so when your
working tree has any. To compare uncommitted work, commit it first (for example on a
scratch branch) or use `record` and `compare` directly.

## Options

| option | meaning |
|---|---|
| `--script PATH` | entry script, relative to `--root` (required) |
| `--root DIR` | project directory inside the repository (default: the repository top) |
| `--repo DIR` | any directory inside the repository (default: the current directory) |
| `--out`, `--markdown` | write the comparison JSON / Markdown report |
| `--save-traces DIR` | keep both recordings as `DIR/baseline.json` and `DIR/modified.json` |
| `--fail-on SEV`, `--fail-on-inconclusive` | CI gates, as for `compare` |
| `--timeout SECONDS` | per recording (default 600); the process tree is stopped when it expires |
| `--python PATH` | interpreter for the recordings; DeltaFrame must be installed in it |
| `--max-invocations N` | as for `record` |
| `--dry-run` | resolve and check everything, print the plan, run nothing |
| `--force` | overwrite existing output files |
| `-- ARGS...` | arguments passed to the script at both revisions |

## Exit codes and precedence

| situation | exit |
|---|---|
| not a repository, bad revision, script missing at a revision, output exists | 2 |
| a recording timed out, crashed, or produced no trace | 3 |
| both recordings exist: conclusive regression at or above `--fail-on` | 4 |
| else, `--fail-on-inconclusive` and the comparison is inconclusive | 5 |
| else, the script did not complete at either revision | 3 |
| otherwise | 0 |

When the script fails only at the modified revision, the comparison contains a critical
`outcome_changed` finding, so `--fail-on high` returns 4.

## Limits

- This runs the project's code at both commits with your permissions. It is not a sandbox.
- Recordings run one after the other, baseline first. With `--repeat` (see
  [comparison.md](comparison.md#repeated-runs)) the order alternates.
- Untracked files that the script needs at run time (data files, local configuration) are
  not present in the worktrees, because only committed content is checked out.
- Git LFS and other repository filters run as configured in your Git settings.
- Branch names are printed to the terminal but never written to traces or reports; traces
  record the commit id only.

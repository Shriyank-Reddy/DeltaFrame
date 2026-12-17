# Known limitations

Current limitations of the 0.1 development version, roughly in order of impact.

1. **Python 3.12+ only.** The recorder depends on `sys.monitoring` (see architecture ADR-1).
2. **Main thread only.** Calls of project functions on other threads are not recorded;
   they are counted in `completeness.foreign_thread_events` and the functions are listed,
   the trace is marked incomplete, and findings about those functions are marked
   inconclusive. Library code on other threads does not affect the trace.
   `multiprocessing` children and subprocesses are not recorded at all.
3. **asyncio is approximate.** Coroutine segments are recorded like generator segments, but
   their parent is whatever recorded frame is on the main thread's stack when the event loop
   resumes them (usually none), so async call trees are flattened.
4. **C functions and builtins are not recorded.** Their time is included in the calling
   project function's self time. Exceptions raised inside C code are attributed to the
   first Python frame they escape.
5. **Timing is instrumented.** About 4 µs per recorded call plus ~5 ms setup on the
   benchmark machine. Single-run timing findings are marked `unconfirmed`; `--repeat` gives
   paired statistics (`repeated`), but both are capped at `low`, and a change that adds many
   calls is overstated (see [usefulness.md](usefulness.md#3-a-real-refactor-deltaframes-own-validator-rewrite)).
6. **Rename/move detection is heuristic.** A renamed function appears as one removed and one
   added function plus a `possible_rename` candidate.
7. **Ambiguous identities** (`@n` suffixes for lambdas or redefinitions in one scope) are
   numbered among executed code objects only and can shift between runs.
8. **Programs that bypass normal exit** (`os._exit`, fatal signals, hard crashes) end the
   process before a trace can be written.
9. **The target runs in-process.** A target that mutates interpreter-global state beyond what
   is restored (`sys.argv`, `sys.path`, working directory, project modules, monitoring
   hooks), such as installing its own import hooks or changing `sys.stdout`, may affect
   later recordings in the same process. The CLI records one script per process, so this
   only matters for API use.
10. **Trace size.** Invocation records are JSON objects (~110 bytes each). A columnar
    encoding would be about 3× smaller; this is a candidate for schema v2.
11. **Exceptions are tracked as "escaped this function"**, not as raise sites. An exception
    raised and caught inside one function is invisible.
12. **Environment detection.** Files inside the root are excluded when they live in the running
    interpreter's library or site-packages directories, or under a directory holding a
    `pyvenv.cfg` or `conda-meta` marker (strictly below the root). An installed package
    tree without such markers (for example a `pip install --target vendor/` directory) is
    treated as project code. Files reached through a symlink are identified by their real
    location, so a symlink pointing outside the root is not recorded.
13. **Coexisting with other monitoring tools.** `sys.monitoring` keeps per-location
    "disabled" marks per tool id even after the id is freed. DeltaFrame clears them with
    `restart_events()` only when no other tool is active; otherwise it leaves them and uses
    a different id next time. If every free id has stale marks while another tool is
    active, it must call `restart_events()`, which also re-enables events that other tool
    had disabled (that tool then sees repeat callbacks, not wrong data).
14. **Recorder memory.** The invocation timeline is capped (`--max-invocations`), and
    functions and edges stop being tracked at the loader's limits (200,000 / 1,000,000),
    which marks the trace incomplete. The per-code-object lookup cache is not capped: a
    program that compiles very many distinct code objects from files under the root (for
    example `exec(compile(...))` in a loop) keeps them alive for the duration of the run.
15. **Path case is part of identity.** Identity uses the on-disk case of each file relative
    to the root, so two checkouts whose files differ only in case produce different ids (a
    real difference on Linux).
16. **Many calls in new functions are informational.** A function that did not exist in the
    baseline is reported as `function_added` (info) however often it runs, and total call
    growth is not a finding of its own, so an N+1 introduced through a brand-new function
    does not produce a regression verdict ([usefulness.md](usefulness.md#4-gap-found-many-calls-in-new-functions-are-only-informational)).
17. **`compare-revisions` records commits, not the working tree.** Uncommitted changes are
    not included, and the project must run from a clean checkout (no untracked generated
    files, no installed local packages that differ between commits). Dependencies are
    whatever the chosen interpreter has installed; both commits use the same environment.
18. **The GitHub Action runs the project's code.** It must only be used on `pull_request` or
    `push`, never `pull_request_target`; a PR comment from a fork's read-only token fails
    with a warning.

# Known limitations

Current limitations of the 0.1 development version, roughly in order of impact.

1. **Python 3.12+ only.** The recorder depends on `sys.monitoring` (see architecture ADR-1).
2. **Main thread only.** Events from other threads are ignored and counted in
   `completeness.foreign_thread_events`; such traces are marked incomplete.
   `multiprocessing` children are not recorded at all.
3. **asyncio is approximate.** Coroutine segments are recorded like generator segments, but
   their parent is whatever recorded frame is on the main thread's stack when the event loop
   resumes them (usually none), so async call trees are flattened.
4. **C functions and builtins are not recorded.** Their time is included in the calling
   project function's self time. Exceptions raised inside C code are attributed to the
   first Python frame they escape.
5. **Timing is single-run and instrumented.** About 4 µs per recorded call plus ~5 ms setup on
   the benchmark machine. Timing findings are capped at `low` and marked `unconfirmed`.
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
12. **Path case is part of identity.** Identity uses the on-disk case of each file relative to the root, so two checkouts whose
    files differ only in case produce different ids (a real difference on Linux).

# Security and privacy model

## Recording executes code

`deltaframe record` runs the selected script in the current Python process with the
current user's permissions, the same as `python script.py`. It is **not a sandbox** and
provides no isolation. Only record code you trust. DeltaFrame never builds shell commands:
the only subprocess it starts is `git` (with an argument list and a timeout) to read the
current commit, which `--no-git` disables.

A future hosted demo must only *display* traces. It must never execute user-submitted code.

## What a trace contains

Function identities (project-relative path + qualified name + first line number), the call
tree with timings, exit status per invocation, exception **type** names, per-function
aggregates, the entry script's relative path, the root directory's final name, the number of
script arguments, Python version, OS name and machine architecture, and optionally the git
commit sha and dirty flag.

## What a trace never contains (by default; there is no option to enable it)

- function argument values, local variables or return values
- exception messages or tracebacks (the developer still sees their traceback on stderr)
- environment variables, HTTP headers, credentials
- source code
- script argument values
- absolute paths (including the home directory) or git remote URLs

These guarantees are enforced by tests in `tests/security/test_privacy.py`, which plant
secrets in arguments, locals, return values, environment variables, exception messages,
source code and script arguments, and assert that none appear in the serialized trace.

Function and file *names* are recorded. If your module or function names are themselves
confidential, treat traces as confidential. `.gitignore` excludes `*.trace.json`, `/traces/`
and `/out/` so traces are not committed by accident.

## Loading untrusted traces

Traces may come from other people (for example a CI artifact or a file loaded into a
viewer). `load_trace` treats them as untrusted:

- the file size is checked before reading (default limit 256 MiB, `--max-trace-mb`);
- JSON decoding errors, invalid UTF-8 and excessive nesting are reported, not raised as
  tracebacks;
- the validator caps function, invocation and edge counts, rejects absolute or `..` paths,
  dangling references, inconsistent intervals and counts, and stops after a bounded number
  of reported problems;
- trace content is only ever rendered as text; nothing in a trace is executed or used to
  build file paths.

## Reporting a vulnerability

Until a security contact is published, please open a GitHub issue that says a private
report is needed, without details, and the maintainer will arrange a private channel.

# Security and privacy model

## Recording executes code

`deltaframe record` runs the selected script in the current Python process with the
current user's permissions, the same as `python script.py`. It is **not a sandbox** and
provides no isolation. Only record code you trust. DeltaFrame never builds shell commands:
the only subprocess it starts is `git` (with an argument list and a timeout) to read the
current commit, which `--no-git` disables.

The hosted viewer only *displays* traces and compares source files as text. It is a static site
with no server code, and it must never execute user-submitted code.

## The hosted viewer

- Files are checked against the size limits before they are read, then parsed in the browser
  tab. They are not uploaded, stored or placed in the URL. Browser tests assert this.
- `web/firebase.json` sets a content security policy: scripts, styles and data load from the
  site itself, plus the Google endpoints that optional sign-in needs. The browser tests run
  under the same headers.
- Google sign-in is optional and only names the browser-local list of saved summaries. There is
  no database or file storage. The Firebase browser key identifies the project; it is not a
  secret and grants no access to data.

## What a trace contains

Function identities (project-relative path + qualified name + first line number), the call
tree with timings, exit status per invocation, exception **type** names, per-function
aggregates, the entry script's relative path, the root directory's final name, the number of
script arguments, Python version, OS name and machine architecture, the optional run label
you pass with `--label`, and optionally the git commit sha, a tracked-changes flag and an
untracked-files flag (never file names).

## What a trace never contains (by default; there is no option to enable it)

- function argument values, local variables or return values
- exception messages or tracebacks (the developer still sees their traceback on stderr)
- environment variables, HTTP headers, credentials
- source code
- script argument values
- absolute paths (including the home directory) or git remote URLs

These guarantees are enforced by tests in `tests/security/`, which plant secrets in
arguments, locals, return values, environment variables, exception messages, source code,
script arguments and the target's printed output, and assert that none appear in traces,
comparison JSON or Markdown reports, and that no absolute temporary path leaks into them.

**Target output is separate from trace data.** The recorded program's stdout and stderr go
to your terminal exactly as with `python script.py` (DeltaFrame does not capture them), so
whatever the program prints is your program's business. DeltaFrame never copies target
output into traces, comparisons, Markdown reports or PR summaries.

Function and file *names*, and labels you choose, are recorded. If your module or function
names are themselves confidential, treat traces and reports as confidential. `.gitignore` excludes `*.trace.json`, `/traces/`
and `/out/` so traces are not committed by accident.

## Loading untrusted traces

Traces may come from other people (for example a CI artifact or a file loaded into a
viewer). `load_trace` treats them as untrusted:

- the file size is checked before reading (default limit 256 MiB, `--max-trace-mb`);
- JSON decoding errors, invalid UTF-8 and nesting deeper than 64 levels are reported, not
  raised as tracebacks; nesting is measured on the raw bytes before parsing, in linear
  time, so the parser never recurses deeply;
- the validator caps function, invocation and edge counts, rejects absolute or `..` paths,
  dangling references, inconsistent intervals and counts, and stops after a bounded number
  of reported problems;
- every field is type-checked before use, including lists or objects where a string is
  expected, booleans posing as integers, `NaN`/`Infinity` and oversized numbers;
- trace content is only ever rendered as text; nothing in a trace is executed or used to
  build file paths.

## Rendering untrusted names

Paths, qualified names, labels and exception type names come from the recorded program or
from a file someone else produced. Terminal output escapes control characters, ANSI escape
sequences and Unicode bidirectional overrides. Markdown reports escape Markdown syntax and
HTML, break autolinks (`://`, `www.`) and `@`-mentions, and include no target program
output, trace file names or absolute paths. Function and file names can still be sensitive
(they describe your code), so treat reports like source code when deciding where to post
them.

## Reporting a vulnerability

Until a security contact is published, please open a GitHub issue that says a private
report is needed, without details, and the maintainer will arrange a private channel.

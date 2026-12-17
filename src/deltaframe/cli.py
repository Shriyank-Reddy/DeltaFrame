"""Command-line interface.

Exit codes
  0  success
  1  internal error
  2  usage error or invalid input (bad arguments, invalid/unsupported trace)
  3  the recorded target program did not complete successfully (trace still written)
  4  compare: a conclusive regression at or above --fail-on severity was found
  5  compare: --fail-on-inconclusive was given and the comparison is inconclusive
     (an unreliable recording means DeltaFrame cannot confirm there is no regression)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from deltaframe import __version__
from deltaframe.comparison import SEVERITY_ORDER, Thresholds, compare_traces, severity_at_least
from deltaframe.recorder import DEFAULT_MAX_INVOCATIONS, RecorderError
from deltaframe.reporting import (
    render_call_tree,
    render_comparison_markdown,
    render_comparison_text,
    render_trace_summary,
)
from deltaframe.runner import RecordingSetupError, record_script
from deltaframe.schema import (
    DEFAULT_MAX_TRACE_BYTES,
    TraceValidationError,
    load_trace,
    write_json,
    write_text,
)

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_TARGET_FAILED = 3
EXIT_REGRESSION = 4
EXIT_INCONCLUSIVE = 5


def _err(msg: str) -> None:
    print(f"deltaframe: error: {msg}", file=sys.stderr)


def _positive_int(text: str) -> int:
    try:
        v = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    if v < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return v


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="deltaframe",
        description="Record Python program execution and compare runtime behavior between "
        "two versions.",
        epilog="Recording runs the selected script in this process with your permissions. "
        "It is not a sandbox: only record code you trust.",
    )
    p.add_argument("--version", action="version", version=f"deltaframe {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    r = sub.add_parser(
        "record",
        help="run a script and record its execution trace",
        description="Run SCRIPT (a .py file inside ROOT) as __main__ and record every call to "
        "a Python function defined under ROOT. Arguments after `--` are passed to the script.",
    )
    r.add_argument("--root", required=True, help="project directory; identities are relative to it")
    r.add_argument("--script", required=True, help="entry script, relative to --root")
    r.add_argument("--out", required=True, help="trace file to write (JSON)")
    r.add_argument("--label", help="free-text label stored in the trace, e.g. 'baseline'")
    r.add_argument(
        "--max-invocations",
        type=_positive_int,
        default=DEFAULT_MAX_INVOCATIONS,
        help=f"cap on individually stored invocations (default {DEFAULT_MAX_INVOCATIONS}); "
        "aggregates always cover the full run",
    )
    r.add_argument("--no-git", action="store_true", help="do not record the git commit")
    r.add_argument("--force", action="store_true", help="overwrite --out if it exists")
    r.add_argument("script_args", nargs=argparse.REMAINDER, help="arguments for the script")

    c = sub.add_parser(
        "compare",
        help="compare two traces and report behavioral changes",
        description="Compare BASELINE and MODIFIED traces. Prints a summary and optionally "
        "writes the full comparison as JSON and/or Markdown.",
    )
    c.add_argument("baseline")
    c.add_argument("modified")
    c.add_argument("--out", help="write the comparison JSON here")
    c.add_argument("--markdown", help="write a Markdown report here (e.g. for a PR comment)")
    c.add_argument("--force", action="store_true", help="overwrite output files if they exist")
    c.add_argument(
        "--fail-on",
        choices=SEVERITY_ORDER[:-1],
        help="exit with code 4 if a conclusive regression at or above this severity is found "
        "(findings marked inconclusive never trigger it)",
    )
    c.add_argument(
        "--fail-on-inconclusive",
        action="store_true",
        help="exit with code 5 if the comparison is inconclusive because a recording is "
        "unreliable (for strict CI)",
    )
    c.add_argument("--show-info", action="store_true", help="also print informational findings")
    c.add_argument(
        "--timing-threshold-ms",
        type=float,
        default=5.0,
        help="minimum absolute inclusive-time change to report (default 5 ms)",
    )
    c.add_argument(
        "--timing-threshold-pct",
        type=float,
        default=50.0,
        help="minimum relative inclusive-time change to report (default 50%%)",
    )
    c.add_argument("--json", action="store_true", help="print the comparison JSON to stdout")
    _add_size_limit(c)

    i = sub.add_parser("inspect", help="validate a trace and print a summary")
    i.add_argument("trace")
    i.add_argument("--top", type=_positive_int, default=10, help="functions to list (default 10)")
    i.add_argument("--tree", action="store_true", help="print the chronological call tree")
    i.add_argument("--tree-limit", type=_positive_int, default=200)
    _add_size_limit(i)

    v = sub.add_parser("validate", help="check that a file is a valid DeltaFrame trace")
    v.add_argument("trace", nargs="+")
    _add_size_limit(v)
    return p


def _add_size_limit(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--max-trace-mb",
        type=float,
        default=DEFAULT_MAX_TRACE_BYTES / (1024 * 1024),
        help="refuse trace files larger than this (default %(default)g MiB)",
    )


def _max_bytes(args: argparse.Namespace) -> int:
    return int(args.max_trace_mb * 1024 * 1024)


def cmd_record(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.exists() and not args.force:
        _err(f"{out} already exists (use --force to overwrite)")
        return EXIT_USAGE
    script_args = list(args.script_args)
    if script_args and script_args[0] == "--":
        script_args = script_args[1:]
    try:
        result = record_script(
            args.root,
            args.script,
            script_args,
            max_invocations=args.max_invocations,
            include_git=not args.no_git,
            label=args.label,
        )
    except RecordingSetupError as exc:
        _err(str(exc))
        return EXIT_USAGE
    except RecorderError as exc:
        _err(str(exc))
        return EXIT_INTERNAL
    write_json(result.trace, out, overwrite=True, compact=True)
    comp = result.trace["completeness"]
    tot = result.trace["aggregates"]["totals"]
    print(
        f"deltaframe: recorded {tot['calls']} calls across {tot['functions']} functions -> {out}",
        file=sys.stderr,
    )
    if comp["truncated"]:
        print(
            f"deltaframe: warning: timeline truncated ({comp['dropped_invocations']} invocations "
            "not stored); aggregates are complete",
            file=sys.stderr,
        )
    if result.target_failed:
        detail = result.trace["status"].get("exception_type") or f"exit code {result.exit_code}"
        print(f"deltaframe: target did not complete: {result.outcome} ({detail})", file=sys.stderr)
        return EXIT_TARGET_FAILED
    return EXIT_OK


def cmd_compare(args: argparse.Namespace) -> int:
    for path in (args.out, args.markdown):
        if path and Path(path).exists() and not args.force:
            _err(f"{path} already exists (use --force to overwrite)")
            return EXIT_USAGE
    baseline = load_trace(args.baseline, _max_bytes(args))
    modified = load_trace(args.modified, _max_bytes(args))
    th = Thresholds(
        timing_min_relative=args.timing_threshold_pct / 100.0,
        timing_min_absolute_ns=int(args.timing_threshold_ms * 1_000_000),
    )
    result = compare_traces(baseline, modified, th)
    if args.out:
        write_json(result, args.out, overwrite=args.force)
    if args.markdown:
        write_text(render_comparison_markdown(result) + "\n", args.markdown, overwrite=args.force)
    if args.json:
        json.dump(result, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        print(render_comparison_text(result, show_info=args.show_info))
    return gate_exit_code(result, args.fail_on, args.fail_on_inconclusive)


def gate_exit_code(result: dict, fail_on: str | None, fail_on_inconclusive: bool) -> int:
    """Exit status for a comparison: 4 beats 5 beats 0."""
    summary = result["summary"]
    if fail_on and severity_at_least(summary["worst_regression_severity"], fail_on):
        return EXIT_REGRESSION
    if fail_on_inconclusive and summary.get("verdict") == "inconclusive":
        return EXIT_INCONCLUSIVE
    return EXIT_OK


def cmd_inspect(args: argparse.Namespace) -> int:
    trace = load_trace(args.trace, _max_bytes(args))
    print(render_trace_summary(trace, top=args.top))
    if args.tree:
        print()
        print(render_call_tree(trace, max_nodes=args.tree_limit))
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    status = EXIT_OK
    for path in args.trace:
        try:
            t = load_trace(path, _max_bytes(args))
        except TraceValidationError as exc:
            print(str(exc), file=sys.stderr)
            status = EXIT_USAGE
            continue
        c = t["completeness"]
        state = "complete" if c["complete"] else ("truncated" if c["truncated"] else "incomplete")
        print(f"{path}: valid (schema v{t['schema_version']}, {state})")
    return status


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "record": cmd_record,
        "compare": cmd_compare,
        "inspect": cmd_inspect,
        "validate": cmd_validate,
    }
    try:
        return handlers[args.command](args)
    except TraceValidationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    except FileExistsError as exc:
        _err(str(exc))
        return EXIT_USAGE
    except OSError as exc:  # unwritable output path, directory given as file, ...
        _err(f"cannot write output: {exc.strerror or exc} ({exc.filename})")
        return EXIT_USAGE
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # last-resort guard so users get a clean message
        _err(f"internal error: {type(exc).__name__}: {exc}")
        return EXIT_INTERNAL


if __name__ == "__main__":
    raise SystemExit(main())

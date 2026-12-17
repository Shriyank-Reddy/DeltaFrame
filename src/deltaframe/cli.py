"""Command-line interface.

Exit codes
  0  success
  1  internal error
  2  usage error or invalid input (bad arguments, invalid/unsupported trace)
  3  the recorded target program did not complete successfully (trace still written);
     compare-revisions: a recording failed or timed out, or the script did not complete
     at a revision and no gate below applies
  4  compare: a conclusive regression at or above --fail-on severity was found
  5  compare: --fail-on-inconclusive was given and the comparison is inconclusive
     (an unreliable recording means DeltaFrame cannot confirm there is no regression)

compare-revisions applies the same gates: 4 takes precedence over 5, and 5 over 3.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

from deltaframe import __version__
from deltaframe.comparison import (
    NEW_FUNCTION_MIN_CALLS,
    NEW_FUNCTION_MIN_SHARE,
    SEVERITY_ORDER,
    TOTAL_CALLS_MIN_ADDED,
    TOTAL_CALLS_MIN_RELATIVE,
    Thresholds,
    compare_traces,
    severity_at_least,
)
from deltaframe.recorder import DEFAULT_MAX_INVOCATIONS, RecorderError
from deltaframe.repeats import MAX_REPEATS, RepeatRuns
from deltaframe.reporting import (
    render_call_tree,
    render_comparison_markdown,
    render_comparison_text,
    render_trace_summary,
)
from deltaframe.revisions import (
    DEFAULT_TIMEOUT_S,
    RevisionError,
    RunFailed,
    Workspace,
    describe_plan,
    plan_revisions,
    record_side,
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


def _bounded(low: int, high: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        v = _positive_int(text)
        if not low <= v <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return v

    return parse


_repeat_count = _bounded(1, MAX_REPEATS)
_warmup_count = _bounded(0, 10)
_call_minimum = _bounded(1, 10**12)


def _add_advisory_thresholds(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--new-function-min-calls",
        type=_call_minimum,
        default=NEW_FUNCTION_MIN_CALLS,
        help="advisory: report a new function with at least this many calls "
        f"(default {NEW_FUNCTION_MIN_CALLS}; it must also be >= "
        f"{NEW_FUNCTION_MIN_SHARE * 100:g}%% of all calls)",
    )
    p.add_argument(
        "--total-calls-min-added",
        type=_call_minimum,
        default=TOTAL_CALLS_MIN_ADDED,
        help="advisory: report program-wide call growth of at least this many calls "
        f"(default {TOTAL_CALLS_MIN_ADDED}; it must also be >= "
        f"{TOTAL_CALLS_MIN_RELATIVE * 100:g}%% of the baseline)",
    )


def _advisory_kwargs(args: argparse.Namespace) -> dict[str, int]:
    return {
        "new_function_min_calls": args.new_function_min_calls,
        "total_calls_min_added": args.total_calls_min_added,
    }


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
    _add_advisory_thresholds(c)
    c.add_argument("--json", action="store_true", help="print the comparison JSON to stdout")
    _add_size_limit(c)

    cr = sub.add_parser(
        "compare-revisions",
        help="record a script at two Git revisions and compare them",
        description="Check out BASE and HEAD into temporary detached worktrees, record SCRIPT "
        "at each in a fresh interpreter, and compare the two recordings. Your checkout is not "
        "changed and uncommitted changes are not included. Arguments after `--` are passed to "
        "the script. This runs the project's code at both revisions: only use it on code you "
        "trust.",
    )
    cr.add_argument("base", help="baseline revision (commit, tag, branch, HEAD~1, ...)")
    cr.add_argument("head", help="modified revision")
    cr.add_argument("--script", required=True, help="entry script, relative to --root")
    cr.add_argument(
        "--root", default=".", help="project directory inside the repository (default: its top)"
    )
    cr.add_argument("--repo", default=".", help="a directory inside the repository (default .)")
    cr.add_argument("--out", help="write the comparison JSON here")
    cr.add_argument("--markdown", help="write a Markdown report here")
    cr.add_argument("--save-traces", metavar="DIR", help="keep both recordings in this directory")
    cr.add_argument("--force", action="store_true", help="overwrite output files if they exist")
    cr.add_argument("--fail-on", choices=SEVERITY_ORDER[:-1], help="as for compare (exit 4)")
    cr.add_argument("--fail-on-inconclusive", action="store_true", help="as for compare (exit 5)")
    cr.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"seconds allowed per recording before it is stopped (default {DEFAULT_TIMEOUT_S:g})",
    )
    cr.add_argument(
        "--python",
        help="interpreter for the recordings; DeltaFrame must be installed in it "
        "(default: the one running this command)",
    )
    cr.add_argument(
        "--max-invocations",
        type=_positive_int,
        default=DEFAULT_MAX_INVOCATIONS,
        help="as for record",
    )
    cr.add_argument(
        "--repeat",
        type=_repeat_count,
        default=1,
        help="record each revision N times (2-50) in alternating order; timing findings then "
        "use paired medians and structural facts that vary between runs are inconclusive",
    )
    cr.add_argument(
        "--warmup",
        type=_warmup_count,
        default=0,
        help="discarded warm-up recordings of each revision before the measured ones (0-10)",
    )
    cr.add_argument("--dry-run", action="store_true", help="resolve and check, then print the plan")
    cr.add_argument("--show-info", action="store_true", help="also print informational findings")
    _add_advisory_thresholds(cr)
    cr.add_argument("--json", action="store_true", help="print the comparison JSON to stdout")
    _add_size_limit(cr)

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
        **_advisory_kwargs(args),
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


def _note(msg: str) -> None:
    print(f"deltaframe: {msg}", file=sys.stderr)


def cmd_compare_revisions(args: argparse.Namespace) -> int:
    script_args = list(getattr(args, "script_args", None) or [])
    try:
        plan = plan_revisions(
            args.base,
            args.head,
            script=args.script,
            root=args.root,
            repo=args.repo,
            python=args.python,
            script_args=script_args,
            timeout_s=args.timeout,
            max_invocations=args.max_invocations,
        )
    except RevisionError as exc:
        _err(str(exc))
        return EXIT_USAGE
    if args.dry_run:
        print(describe_plan(plan))
        return EXIT_OK
    save_dir = Path(args.save_traces) if args.save_traces else None
    n = args.repeat
    names = [
        f"{side}.json" if i == 0 else f"{side}-run{i + 1}.json"
        for i in range(n)
        for side in ("baseline", "modified")
    ]
    saved = [save_dir / name for name in names] if save_dir else []
    for path in [args.out, args.markdown, *saved]:
        if path and Path(path).exists() and not args.force:
            _err(f"{path} already exists (use --force to overwrite)")
            return EXIT_USAGE
    for note in plan.notes:
        _note(f"note: {note}")
    for rev in plan.revisions:
        _note(f"{rev.side}: {rev.ref} -> {rev.commit[:12]}")

    base_rev, head_rev = plan.revisions
    orders: list[str] = []
    with Workspace(plan) as ws:
        try:
            ws.add(base_rev)
            ws.add(head_rev)
            step = 0
            for k in range(args.warmup):
                pair = (base_rev, head_rev) if k % 2 == 0 else (head_rev, base_rev)
                for rev in pair:
                    record_side(plan, ws, rev, f"warm-up {k + 1}", step, _note)
                    step += 1
            runs = []  # baseline, modified for run 1, then run 2, ...
            for i in range(n):
                # Alternate A/B and B/A so drift (caches, thermal state) affects both sides.
                ab = i % 2 == 0
                orders.append("AB" if ab else "BA")
                done = {}
                for rev in (base_rev, head_rev) if ab else (head_rev, base_rev):
                    label = f"run {i + 1}/{n}" if n > 1 else "run"
                    done[rev.side] = record_side(plan, ws, rev, label, step, _note)
                    step += 1
                runs += [done["baseline"], done["modified"]]
        except RunFailed as exc:
            _err(str(exc))
            return EXIT_TARGET_FAILED
        except RevisionError as exc:
            _err(str(exc))
            return EXIT_USAGE
        traces = [load_trace(r.trace_path, _max_bytes(args)) for r in runs]
        if save_dir:
            save_dir.mkdir(parents=True, exist_ok=True)
            for run, dest in zip(runs, saved, strict=True):
                shutil.copyfile(run.trace_path, dest)
            _note(f"recordings saved to {save_dir}")
    baseline, modified = traces[0], traces[1]
    repeats = (
        RepeatRuns(traces[0::2], traces[1::2], warmups=args.warmup, orders=orders)
        if n > 1
        else None
    )
    result = compare_traces(baseline, modified, Thresholds(**_advisory_kwargs(args)), repeats)
    if args.out:
        write_json(result, args.out, overwrite=args.force)
    if args.markdown:
        write_text(render_comparison_markdown(result) + "\n", args.markdown, overwrite=args.force)
    if args.json:
        json.dump(result, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        print(render_comparison_text(result, show_info=args.show_info))
    code = gate_exit_code(result, args.fail_on, args.fail_on_inconclusive)
    if code == EXIT_OK and any(r.exit_code == EXIT_TARGET_FAILED for r in runs):
        return EXIT_TARGET_FAILED
    return code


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
    argv = list(sys.argv[1:] if argv is None else argv)
    # compare-revisions takes positionals first, so its script arguments follow `--`.
    script_args: list[str] = []
    first = next((a for a in argv if not a.startswith("-")), None)
    if first == "compare-revisions" and "--" in argv:
        cut = argv.index("--")
        argv, script_args = argv[:cut], argv[cut + 1 :]
    args = parser.parse_args(argv)
    if args.command == "compare-revisions":
        args.script_args = script_args
    handlers = {
        "record": cmd_record,
        "compare": cmd_compare,
        "compare-revisions": cmd_compare_revisions,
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

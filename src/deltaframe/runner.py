"""Execute a trusted Python script under the recorder and produce a trace.

This runs the target *in the current process*, exactly like ``python script.py`` would.
It is not a sandbox: only record code you trust.
"""

from __future__ import annotations

import os
import platform
import runpy
import subprocess
import sys
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from deltaframe import __version__
from deltaframe.recorder import DEFAULT_MAX_INVOCATIONS, Recorder
from deltaframe.schema import build_trace


class RecordingSetupError(ValueError):
    """The recording request itself is invalid (bad root, missing script, ...)."""


@dataclass
class RecordResult:
    trace: dict[str, Any]

    @property
    def outcome(self) -> str:
        return self.trace["status"]["outcome"]

    @property
    def exit_code(self) -> int | None:
        return self.trace["status"]["exit_code"]

    @property
    def target_failed(self) -> bool:
        return self.outcome != "completed"


def _git_metadata(root: Path) -> dict[str, Any] | None:
    """Commit id and working-tree state for ``root``, or None when unknown.

    ``dirty`` keeps its v1 meaning: tracked files under the root differ from the commit.
    ``untracked_files`` (additive) says whether non-ignored untracked files exist under the
    root; their names are never recorded. Either is None when git could not tell. Remote
    URLs, branch names and file names are never recorded.
    """

    def git(*args: str) -> str | None:
        try:
            proc = subprocess.run(
                # No optional index locks (do not disturb the user's repository) and no
                # fsmonitor hook (a repository-configured command).
                ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root)]
                + list(args),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout if proc.returncode == 0 else None

    out = git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    commit = out.strip() if out else ""
    if len(commit) not in (40, 64) or not all(c in "0123456789abcdef" for c in commit):
        return None
    porcelain = git("status", "--porcelain=v1", "--untracked-files=normal", "--", ".")
    if porcelain is None:
        return {"commit": commit, "dirty": None, "untracked_files": None}
    lines = [line for line in porcelain.splitlines() if line]
    return {
        "commit": commit,
        "dirty": any(not line.startswith("??") for line in lines),
        "untracked_files": any(line.startswith("??") for line in lines),
    }


def _resolve_inputs(
    root: str | os.PathLike[str], script: str | os.PathLike[str]
) -> tuple[Path, Path]:
    root_p = Path(root)
    if not root_p.is_dir():
        raise RecordingSetupError(f"root directory not found: {root_p}")
    root_p = root_p.resolve()
    script_p = Path(script)
    if not script_p.is_absolute():
        script_p = root_p / script_p
    script_p = script_p.resolve()
    if not script_p.is_file():
        raise RecordingSetupError(f"script not found: {script_p}")
    if script_p.suffix != ".py":
        raise RecordingSetupError(f"script must be a .py file: {script_p.name}")
    try:
        script_p.relative_to(root_p)
    except ValueError:
        raise RecordingSetupError(
            f"script {script_p} is outside the root {root_p}; recorded identities are "
            "relative to the root, so the script must live inside it"
        ) from None
    return root_p, script_p


def record_script(
    root: str | os.PathLike[str],
    script: str | os.PathLike[str],
    args: list[str] | tuple[str, ...] = (),
    *,
    max_invocations: int = DEFAULT_MAX_INVOCATIONS,
    include_git: bool = True,
    label: str | None = None,
) -> RecordResult:
    """Run ``script`` (inside ``root``) as ``__main__`` while recording, and build a trace.

    The target's failure is captured in the trace rather than raised. All interpreter
    state the run touches (monitoring hooks, ``sys.argv``, ``sys.path``, the working
    directory and modules imported from ``root``) is restored afterwards, including when
    the target fails.
    """
    root_p, script_p = _resolve_inputs(root, script)
    rel_script = script_p.relative_to(root_p).as_posix()

    saved_argv = sys.argv[:]
    saved_path = sys.path[:]
    saved_cwd = os.getcwd()
    saved_modules = set(sys.modules)

    outcome = "completed"
    exit_code: int | None = 0
    exc_type: str | None = None

    # Snapshot the checkout before the target runs and before timing starts: running the
    # target writes __pycache__ directories and possibly other files, which would otherwise
    # be reported as untracked files of the commit being recorded.
    git_metadata = _git_metadata(root_p) if include_git else None

    recorder = Recorder(root_p, max_invocations=max_invocations)
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    wall_start = time.perf_counter_ns()
    try:
        sys.argv = [str(script_p), *args]
        sys.path.insert(0, str(script_p.parent))
        recorder.start()
        try:
            runpy.run_path(str(script_p), run_name="__main__")
        except SystemExit as exc:
            code = exc.code
            if code is None:
                exit_code = 0
            elif isinstance(code, int):
                exit_code = code
            else:
                # Like the interpreter: print the object to stderr and exit with 1.
                print(code, file=sys.stderr)
                exit_code = 1
            outcome = "completed" if exit_code == 0 else "exit"
        except KeyboardInterrupt:
            outcome, exit_code, exc_type = "interrupted", 130, "KeyboardInterrupt"
        except BaseException as exc:  # the target's own failure; reported, not raised
            outcome, exit_code = "exception", 1
            et = type(exc)
            exc_type = (
                et.__qualname__
                if et.__module__ == "builtins"
                else (f"{et.__module__}.{et.__qualname__}")
            )
            # Show the developer their own traceback on stderr. It is never written to
            # the trace, because messages can contain sensitive values.
            traceback.print_exception(exc, file=sys.stderr)
        finally:
            recorder.stop()
    finally:
        recorder.stop()
        wall_ns = time.perf_counter_ns() - wall_start
        sys.argv = saved_argv
        sys.path[:] = saved_path
        if os.getcwd() != saved_cwd:
            os.chdir(saved_cwd)
        _forget_modules_under(root_p, saved_modules)

    run = {
        "id": str(uuid.uuid4()),
        "label": label,
        "started_at": started_at,
        "script": rel_script,
        "root_name": root_p.name,
        "argument_count": len(args),
        "python": {
            "implementation": platform.python_implementation(),
            "version": platform.python_version(),
        },
        "platform": {"system": platform.system(), "machine": platform.machine()},
        "recorder": {
            "name": "deltaframe",
            "version": __version__,
            "instrumentation": "sys.monitoring",
            "clock": "time.perf_counter_ns",
            "scope": "python functions defined under root, excluding installed packages and "
            "environments; main thread only",
        },
        "git": git_metadata,
    }
    status = {
        "outcome": outcome,
        "exit_code": exit_code,
        "exception_type": exc_type,
        "wall_duration_ns": wall_ns,
    }
    return RecordResult(build_trace(recorder, run=run, status=status))


def _forget_modules_under(root: Path, keep: set[str]) -> None:
    """Drop modules first imported from ``root`` so a later recording re-imports them."""
    prefix = os.path.normcase(str(root)).rstrip("\\/") + os.sep
    for name in list(sys.modules):
        if name in keep:
            continue
        mod = sys.modules.get(name)
        file = getattr(mod, "__file__", None)
        if file and os.path.normcase(os.path.abspath(file)).startswith(prefix):
            del sys.modules[name]

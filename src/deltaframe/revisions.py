"""Compare two Git revisions of a trusted project.

Each revision is checked out into its own disposable, detached worktree in a temporary
directory, and the script is recorded there by a fresh interpreter (``python -P -m
deltaframe record``). The user's checkout, index, branches and stash are never touched, and
the worktrees are removed afterwards, including after errors, timeouts and Ctrl+C.

This still executes the project's code at both revisions with the user's permissions. It is
not a sandbox: only compare revisions you trust.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from deltaframe.limits import MAX_TEXT_LENGTH
from deltaframe.recorder import DEFAULT_MAX_INVOCATIONS

SIDES = ("baseline", "modified")
DEFAULT_TIMEOUT_S = 600.0
_GIT_TIMEOUT_S = 120.0
_LOG_TAIL_LINES = 40


class RevisionError(Exception):
    """The request cannot be carried out (not a repository, bad ref, missing script...)."""


class RunFailed(Exception):
    """A recording produced no usable trace (timeout, crash of the recorder, ...)."""


@dataclass
class Revision:
    side: str
    ref: str
    commit: str
    worktree: Path | None = None


@dataclass
class RunRecord:
    side: str
    index: str
    trace_path: Path
    exit_code: int
    seconds: float
    order: int


@dataclass
class RevisionPlan:
    repo: Path
    root: PurePosixPath
    script: PurePosixPath
    revisions: list[Revision]
    python: str
    script_args: list[str]
    timeout_s: float
    max_invocations: int
    dirty_checkout: bool | None
    notes: list[str] = field(default_factory=list)


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    # Never let the user's repository-level git settings run commands during our git calls.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    return env


def git(repo: Path, *args: str, check: bool = True, hooks_dir: Path | None = None) -> str:
    cmd = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false"]
    if hooks_dir is not None:
        # An empty hooks directory: checking out must not run the repository's hooks.
        cmd += ["-c", f"core.hooksPath={hooks_dir}"]
    cmd += ["-C", str(repo), *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_S,
            check=False,
            env=_clean_env(),
        )
    except FileNotFoundError:
        raise RevisionError("git is not installed or not on PATH") from None
    except subprocess.TimeoutExpired:
        raise RevisionError(f"git {args[0]} did not finish within {_GIT_TIMEOUT_S:g} s") from None
    if check and proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()[-1:] or [f"exit code {proc.returncode}"]
        raise RevisionError(f"git {args[0]} failed: {detail[0][:300]}")
    return proc.stdout


def _check_ref_text(ref: str) -> None:
    if not ref or len(ref) > 256:
        raise RevisionError("a revision must be 1 to 256 characters")
    if ref.startswith("-"):
        raise RevisionError(f"revision {ref!r} looks like an option; refusing it")
    if any(ord(c) < 32 or c == "\x7f" for c in ref):
        raise RevisionError("a revision cannot contain control characters")


def resolve_commit(repo: Path, ref: str) -> str:
    _check_ref_text(ref)
    out = git(
        repo,
        "rev-parse",
        "--verify",
        "--quiet",
        "--end-of-options",
        f"{ref}^{{commit}}",
        check=False,
    )
    sha = out.strip()
    if len(sha) not in (40, 64) or not all(c in "0123456789abcdef" for c in sha):
        raise RevisionError(f"{ref!r} is not a commit in this repository")
    return sha


def _relative_posix(text: str, what: str) -> PurePosixPath:
    p = PurePosixPath(text.replace("\\", "/"))
    if p.is_absolute() or (p.parts and ":" in p.parts[0]):
        raise RevisionError(f"{what} must be relative to the repository: {text}")
    if ".." in p.parts:
        raise RevisionError(f"{what} must stay inside the repository: {text}")
    return p


def plan_revisions(
    base: str,
    head: str,
    *,
    script: str,
    root: str = ".",
    repo: str | os.PathLike[str] = ".",
    python: str | None = None,
    script_args: Sequence[str] = (),
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_invocations: int = DEFAULT_MAX_INVOCATIONS,
) -> RevisionPlan:
    """Resolve and check everything that can be checked without running code."""
    repo_p = Path(repo)
    if not repo_p.is_dir():
        raise RevisionError(f"repository directory not found: {repo_p}")
    top = git(repo_p, "rev-parse", "--show-toplevel", check=False).strip()
    if not top:
        raise RevisionError(f"{repo_p.resolve()} is not inside a Git repository")
    top_p = Path(top).resolve()
    root_p = _relative_posix(root, "--root")
    script_p = _relative_posix(script, "--script")
    if script_p.suffix != ".py":
        raise RevisionError(f"--script must be a .py file: {script}")
    if timeout_s <= 0:
        raise RevisionError("--timeout must be positive")

    revisions = []
    for side, ref in zip(SIDES, (base, head), strict=True):
        sha = resolve_commit(top_p, ref)
        in_repo = (root_p / script_p).as_posix()
        if in_repo.startswith("./"):
            in_repo = in_repo[2:]
        kind = git(
            top_p, "cat-file", "-t", "--end-of-options", f"{sha}:{in_repo}", check=False
        ).strip()
        if kind != "blob":
            raise RevisionError(f"{in_repo} does not exist at {ref} ({sha[:12]})")
        revisions.append(Revision(side=side, ref=ref, commit=sha))

    status = git(top_p, "status", "--porcelain=v1", "--untracked-files=no", check=False)
    notes = []
    dirty = bool(status.strip()) if status is not None else None
    if dirty:
        notes.append(
            "your working tree has uncommitted changes; they are not part of either revision"
        )
    if revisions[0].commit == revisions[1].commit:
        notes.append(
            "both revisions are the same commit; differences can only come from nondeterminism"
        )
    return RevisionPlan(
        repo=top_p,
        root=root_p,
        script=script_p,
        revisions=revisions,
        python=python or sys.executable,
        script_args=list(script_args),
        timeout_s=timeout_s,
        max_invocations=max_invocations,
        dirty_checkout=dirty,
        notes=notes,
    )


def record_command(plan: RevisionPlan, worktree: Path, out: Path, label: str) -> list[str]:
    cmd = [
        plan.python,
        "-P",  # do not put the worktree on sys.path ahead of the installed deltaframe
        "-m",
        "deltaframe",
        "record",
        "--root",
        str(worktree / plan.root),
        "--script",
        str(plan.script),
        "--out",
        str(out),
        "--label",
        label,
        "--max-invocations",
        str(plan.max_invocations),
        "--force",
    ]
    if plan.script_args:
        cmd += ["--", *plan.script_args]
    return cmd


def describe_plan(plan: RevisionPlan) -> str:
    lines = ["deltaframe compare-revisions (dry run: nothing was checked out or executed)"]
    lines.append(f"  repository  {plan.repo}")
    for rev in plan.revisions:
        lines.append(f"  {rev.side:<10}  {rev.ref} -> {rev.commit}")
    lines.append(f"  root        {plan.root.as_posix()}")
    lines.append(f"  script      {plan.script.as_posix()} ({len(plan.script_args)} argument(s))")
    lines.append(f"  interpreter {plan.python} (fresh process per recording)")
    lines.append(f"  timeout     {plan.timeout_s:g} s per recording")
    lines.append("  each revision is checked out with `git worktree add --detach` into a temporary")
    lines.append("  directory, recorded there, and removed afterwards; hooks are disabled")
    for note in plan.notes:
        lines.append(f"  note: {note}")
    return "\n".join(lines)


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
            timeout=30,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def run_recording(cmd: list[str], cwd: Path, log_path: Path, timeout_s: float) -> tuple[int, float]:
    """Run one recording; return (exit code, seconds). Raises RunFailed on timeout."""
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    start = time.monotonic()
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs
        )
        try:
            code = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            raise RunFailed(f"timed out after {timeout_s:g} s and was stopped") from None
        except BaseException:
            _kill_tree(proc)
            raise
    return code, time.monotonic() - start


def log_tail(path: Path, lines: int = _LOG_TAIL_LINES) -> str:
    try:
        data = path.read_bytes()[-64_000:]
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])[: MAX_TEXT_LENGTH * 4]


class Workspace:
    """Temporary directory with detached worktrees; always cleaned up on exit."""

    def __init__(self, plan: RevisionPlan, keep: bool = False) -> None:
        self.plan = plan
        self.keep = keep
        self.tmp = Path(tempfile.mkdtemp(prefix="deltaframe-rev-"))
        self.hooks = self.tmp / "no-hooks"
        self.hooks.mkdir()
        self.created: list[Path] = []

    def __enter__(self) -> Workspace:
        return self

    def add(self, rev: Revision) -> Path:
        path = self.tmp / rev.side
        # Register first: a partially created worktree is removed too.
        self.created.append(path)
        git(
            self.plan.repo,
            "worktree",
            "add",
            "--detach",
            "--quiet",
            str(path),
            rev.commit,
            hooks_dir=self.hooks,
        )
        rev.worktree = path
        return path

    def cleanup(self) -> list[str]:
        problems = []
        for path in self.created:
            if path.exists():
                try:
                    git(self.plan.repo, "worktree", "remove", "--force", "--force", str(path))
                except RevisionError as exc:
                    problems.append(str(exc))
        try:
            git(self.plan.repo, "worktree", "prune", check=False)
        except RevisionError as exc:
            problems.append(str(exc))
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self.tmp.exists():
            problems.append(f"could not delete {self.tmp}")
        return problems

    def __exit__(self, *exc: object) -> None:
        if not self.keep:
            for problem in self.cleanup():
                print(f"deltaframe: warning: cleanup: {problem}", file=sys.stderr)


Progress = Callable[[str], None]


def record_side(
    plan: RevisionPlan,
    ws: Workspace,
    rev: Revision,
    index: str,
    order: int,
    progress: Progress,
) -> RunRecord:
    assert rev.worktree is not None
    # File names use the step number; ``index`` is only a label for messages.
    out = ws.tmp / f"{rev.side}-{order}.json"
    log = ws.tmp / f"{rev.side}-{order}.log"
    cmd = record_command(plan, rev.worktree, out, rev.side)
    try:
        code, seconds = run_recording(cmd, rev.worktree / plan.root, log, plan.timeout_s)
    except RunFailed as exc:
        tail = log_tail(log)
        raise RunFailed(
            f"{rev.side} ({rev.ref}) {exc}" + (f"\n--- last output ---\n{tail}" if tail else "")
        ) from None
    if not out.is_file() or code not in (0, 3):
        tail = log_tail(log)
        raise RunFailed(
            f"recording {rev.side} ({rev.ref}) failed with exit code {code}"
            + (f"\n--- last output ---\n{tail}" if tail else "")
        )
    if code == 3:
        progress(f"{rev.side}: the script did not complete; its output:\n{log_tail(log)}")
    progress(f"recorded {rev.side} ({index}) at {rev.commit[:12]} in {seconds:.1f} s")
    return RunRecord(
        side=rev.side, index=index, trace_path=out, exit_code=code, seconds=seconds, order=order
    )

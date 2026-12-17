"""compare-revisions against disposable Git repositories built from the example apps."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = REPO / "examples"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

GIT_ENV = {
    "GIT_AUTHOR_NAME": "DeltaFrame Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "DeltaFrame Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV}
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )
    return proc.stdout


def commit_tree(repo: Path, src: Path, message: str, dest: str = ".") -> None:
    target = repo / dest
    target.mkdir(parents=True, exist_ok=True)
    for f in src.glob("*.py"):
        shutil.copyfile(f, target / f.name)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def make_repo(tmp_path: Path, scenario: str, name: str = "repo", dest: str = ".") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    commit_tree(repo, EXAMPLES / scenario / "baseline", "baseline", dest)
    commit_tree(repo, EXAMPLES / scenario / "modified", "modified", dest)
    return repo


def run(repo: Path, *args: str, timeout: float = 240) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        # -P: like the console script, do not import a `deltaframe` folder from the cwd.
        [sys.executable, "-P", "-m", "deltaframe", "compare-revisions", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def temp_workspaces() -> set[str]:
    return {p.name for p in Path(tempfile.gettempdir()).glob("deltaframe-rev-*")}


def assert_clean(repo: Path, before: set[str]) -> None:
    worktrees = [
        ln
        for ln in git(repo, "worktree", "list", "--porcelain").splitlines()
        if ln.startswith("worktree ")
    ]
    assert len(worktrees) == 1, worktrees
    assert temp_workspaces() - before == set()


def test_orders_regression_between_commits(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    before = temp_workspaces()
    out = tmp_path / "out"
    proc = run(
        repo,
        "HEAD~1",
        "HEAD",
        "--script",
        "main.py",
        "--out",
        str(out / "comparison.json"),
        "--markdown",
        str(out / "report.md"),
        "--save-traces",
        str(out / "traces"),
        "--fail-on",
        "high",
    )
    assert proc.returncode == 4, proc.stderr
    cmp = json.loads((out / "comparison.json").read_text(encoding="utf-8"))
    lead = next(f for f in cmp["findings"] if f["function"] == "db.py:run_query")
    assert lead["kind"] == "call_count_increased"
    assert (lead["evidence"]["baseline_calls"], lead["evidence"]["modified_calls"]) == (2, 81)
    assert lead["severity"] == "high"
    head = git(repo, "rev-parse", "HEAD").strip()
    base = git(repo, "rev-parse", "HEAD~1").strip()
    traces = {
        side: json.loads((out / "traces" / f"{side}.json").read_text(encoding="utf-8"))
        for side in ("baseline", "modified")
    }
    assert traces["baseline"]["run"]["git"] == {
        "commit": base,
        "dirty": False,
        "untracked_files": False,
    }
    assert traces["modified"]["run"]["git"]["commit"] == head
    assert cmp["baseline"]["run_id"] == traces["baseline"]["run"]["id"]
    assert r"run\_query" in (out / "report.md").read_text(encoding="utf-8")
    assert_clean(repo, before)


def test_dirty_checkout_is_untouched_and_excluded(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    main = repo / "main.py"
    main.write_text(
        main.read_text(encoding="utf-8") + "\nraise SystemExit('local edit')\n", encoding="utf-8"
    )
    untracked = repo / "notes.txt"
    untracked.write_text("mine", encoding="utf-8")
    status_before = git(repo, "status", "--porcelain")
    before = temp_workspaces()
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--json")
    assert proc.returncode == 0, proc.stderr
    assert "uncommitted changes" in proc.stderr
    cmp = json.loads(proc.stdout)
    assert cmp["modified"]["outcome"] == "completed"  # the local edit was not used
    assert git(repo, "status", "--porcelain") == status_before
    assert untracked.read_text(encoding="utf-8") == "mine"
    assert git(repo, "branch", "--show-current").strip() == "main"
    assert_clean(repo, before)


def test_unicode_paths_and_subdirectory_root(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "inventory", name="dépôt ü", dest="app ä")
    before = temp_workspaces()
    proc = run(repo, "HEAD~1", "HEAD", "--root", "app ä", "--script", "main.py", "--json")
    assert proc.returncode == 0, proc.stderr
    cmp = json.loads(proc.stdout)
    exc = next(f for f in cmp["findings"] if f["kind"] == "exception_introduced")
    assert exc["function"] == "parsing.py:parse_quantity"
    assert cmp["summary"]["total_calls"] == {"baseline": 47, "modified": 47}
    assert_clean(repo, before)


@pytest.mark.parametrize(
    ("refs", "message"),
    [
        (("nope", "HEAD"), "is not a commit"),
        (("HEAD", "HEAD~5"), "is not a commit"),
        (("HEAD~1", "HEAD:main.py"), "is not a commit"),
    ],
)
def test_bad_refs_are_usage_errors(tmp_path: Path, refs: tuple[str, str], message: str) -> None:
    repo = make_repo(tmp_path, "orders")
    proc = run(repo, refs[0], refs[1], "--script", "main.py")
    assert proc.returncode == 2
    assert message in proc.stderr
    assert_clean(repo, set())


def test_option_like_refs_are_refused(tmp_path: Path) -> None:
    from deltaframe.revisions import RevisionError, plan_revisions

    repo = make_repo(tmp_path, "orders")
    for bad in ("--output=x", "-c", "HEAD\nmain", ""):
        with pytest.raises(RevisionError):
            plan_revisions("HEAD~1", bad, script="main.py", repo=repo)


def test_missing_script_and_not_a_repository(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    proc = run(repo, "HEAD~1", "HEAD", "--script", "missing.py")
    assert proc.returncode == 2
    assert "missing.py does not exist at HEAD~1" in proc.stderr
    plain = tmp_path / "plain"
    plain.mkdir()
    proc = run(plain, "HEAD~1", "HEAD", "--script", "main.py")
    assert proc.returncode == 2
    assert "not inside a Git repository" in proc.stderr


def test_dry_run_runs_nothing(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    before = temp_workspaces()
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--dry-run")
    assert proc.returncode == 0, proc.stderr
    head = git(repo, "rev-parse", "HEAD").strip()
    assert head in proc.stdout
    assert "nothing was checked out or executed" in proc.stdout
    assert_clean(repo, before)


def test_existing_outputs_need_force(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    out = tmp_path / "comparison.json"
    out.write_text("{}", encoding="utf-8")
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--out", str(out))
    assert proc.returncode == 2
    assert out.read_text(encoding="utf-8") == "{}"
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--out", str(out), "--force")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "deltaframe.comparison"


def test_timeout_stops_the_run_and_cleans_up(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    slow = repo / "main.py"
    slow.write_text("import time\n\ndef main():\n    time.sleep(60)\n\nmain()\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "slow")
    before = temp_workspaces()
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--timeout", "3", timeout=120)
    assert proc.returncode == 3, proc.stderr
    assert "timed out after 3 s" in proc.stderr
    assert_clean(repo, before)


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie (killed, not yet reaped by its exited parent) is not running.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def test_timeout_also_stops_processes_the_target_started(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    pid_file = tmp_path / "child.pid"
    (repo / "main.py").write_text(
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(120)\n",
        encoding="utf-8",
    )
    git(repo, "commit", "-q", "-am", "spawns a child and hangs")
    before = temp_workspaces()
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--timeout", "5", timeout=120)
    assert proc.returncode == 3, proc.stderr
    assert "timed out after 5 s" in proc.stderr
    pid = int(pid_file.read_text(encoding="utf-8"))
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.2)
    assert not _alive(pid), f"child process {pid} outlived the timeout"
    assert_clean(repo, before)


def test_target_failure_precedence(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    main = repo / "main.py"
    main.write_text(
        main.read_text(encoding="utf-8").replace("main()", "raise RuntimeError('boom')", 1),
        encoding="utf-8",
    )
    git(repo, "commit", "-q", "-am", "broken")
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--json")
    assert proc.returncode == 3, proc.stderr  # no gate given: the failed run decides
    cmp = json.loads(proc.stdout)
    assert any(
        f["kind"] == "outcome_changed" and f["severity"] == "critical" for f in cmp["findings"]
    )
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--fail-on", "high")
    assert proc.returncode == 4  # a conclusive regression gate takes precedence


def test_hooks_are_not_run_and_worktree_package_does_not_shadow(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    marker = tmp_path / "hook-ran"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n", encoding="utf-8")
    hook.chmod(0o755)
    # A package named like the tool at the top of the repository must not replace it.
    pkg = repo / "deltaframe"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("raise ImportError('shadowed')\n", encoding="utf-8")
    (pkg / "__main__.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "shadow")
    proc = run(repo, "HEAD~2", "HEAD", "--script", "main.py", "--json")
    assert proc.returncode == 0, proc.stderr
    assert not marker.exists()


def test_script_arguments_after_double_dash(tmp_path: Path) -> None:
    repo = tmp_path / "args"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "main.py").write_text(
        "import sys\n\ndef step():\n    pass\n\nfor _ in range(int(sys.argv[1])):\n    step()\n",
        encoding="utf-8",
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", "--json", "--", "7")
    assert proc.returncode == 0, proc.stderr
    cmp = json.loads(proc.stdout)
    assert cmp["summary"]["total_calls"]["modified"] == 7 + 1  # step() x7 plus <module>


def test_repeat_with_warmup_alternates_order(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    before = temp_workspaces()
    out = tmp_path / "out"
    proc = run(
        repo,
        "HEAD~1",
        "HEAD",
        "--script",
        "main.py",
        "--repeat",
        "3",
        "--warmup",
        "1",
        "--out",
        str(out / "comparison.json"),
        "--markdown",
        str(out / "report.md"),
        "--save-traces",
        str(out / "traces"),
        "--fail-on",
        "high",
    )
    assert proc.returncode == 4, proc.stderr
    assert proc.stderr.count("warm-up 1") == 2
    cmp = json.loads((out / "comparison.json").read_text(encoding="utf-8"))
    rep = cmp["repeat"]
    assert rep["runs"] == 3 and rep["warmups"] == 1 and rep["orders"] == ["AB", "BA", "AB"]
    assert rep["variability"]["baseline"]["stable"] and rep["variability"]["modified"]["stable"]
    names = sorted(p.name for p in (out / "traces").iterdir())
    assert names == [
        "baseline-run2.json",
        "baseline-run3.json",
        "baseline.json",
        "modified-run2.json",
        "modified-run3.json",
        "modified.json",
    ]
    first = json.loads((out / "traces" / "baseline.json").read_text(encoding="utf-8"))
    assert cmp["baseline"]["run_id"] == first["run"]["id"]
    assert "3 paired runs per side" in (out / "report.md").read_text(encoding="utf-8")
    assert_clean(repo, before)


def test_repeat_bounds_are_usage_errors(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "orders")
    for flag, value in (("--repeat", "0"), ("--repeat", "51"), ("--warmup", "11")):
        proc = run(repo, "HEAD~1", "HEAD", "--script", "main.py", flag, value)
        assert proc.returncode == 2
        assert "must be between" in proc.stderr

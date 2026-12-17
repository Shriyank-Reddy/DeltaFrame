"""Git provenance: tracked-only dirty flag (v1), separate untracked indicator, unknown != clean."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from deltaframe import runner
from deltaframe.runner import _git_metadata, record_script

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True, text=True,
    )  # fmt: skip


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "app").mkdir(parents=True)
    (r / "app" / "main.py").write_text("def f():\n    return 1\nf()\n", encoding="utf-8")
    (r / "other").mkdir()
    (r / "other" / "x.txt").write_text("x\n", encoding="utf-8")
    (r / ".gitignore").write_text("*.log\n", encoding="utf-8")
    git(r, "init", "-q")
    git(r, "add", ".")
    git(r, "commit", "-q", "-m", "init")
    return r


def test_clean_nested_project(repo):
    meta = _git_metadata(repo / "app")
    assert meta is not None and len(meta["commit"]) in (40, 64)
    assert meta["dirty"] is False and meta["untracked_files"] is False


def test_ignored_files_do_not_count(repo):
    (repo / "app" / "debug.log").write_text("noise\n", encoding="utf-8")
    meta = _git_metadata(repo / "app")
    assert meta["dirty"] is False and meta["untracked_files"] is False


def test_untracked_file_is_flagged_without_its_name(repo):
    (repo / "app" / "secret_plan.py").write_text("x = 1\n", encoding="utf-8")
    meta = _git_metadata(repo / "app")
    assert meta["dirty"] is False  # v1 contract: tracked files only
    assert meta["untracked_files"] is True
    assert "secret_plan" not in json.dumps(meta)


def test_tracked_change_sets_dirty(repo):
    (repo / "app" / "main.py").write_text("def f():\n    return 2\nf()\n", encoding="utf-8")
    assert _git_metadata(repo / "app")["dirty"] is True


def test_changes_outside_the_project_root_are_ignored(repo):
    (repo / "other" / "x.txt").write_text("changed\n", encoding="utf-8")
    (repo / "other" / "new.txt").write_text("new\n", encoding="utf-8")
    meta = _git_metadata(repo / "app")
    assert meta["dirty"] is False and meta["untracked_files"] is False


def test_not_a_repository_is_unknown(tmp_path):
    assert _git_metadata(tmp_path) is None


def test_git_unavailable_is_unknown(repo, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(runner.subprocess, "run", boom)
    assert _git_metadata(repo / "app") is None


def test_status_failure_is_unknown_not_clean(repo, monkeypatch):
    real = subprocess.run

    def flaky(cmd, *a, **k):
        if "status" in cmd:
            raise subprocess.TimeoutExpired(cmd, 5)
        return real(cmd, *a, **k)

    monkeypatch.setattr(runner.subprocess, "run", flaky)
    meta = _git_metadata(repo / "app")
    assert meta["commit"] and meta["dirty"] is None and meta["untracked_files"] is None


def test_no_git_option_records_nothing(repo):
    t = record_script(repo / "app", "main.py", include_git=False).trace
    assert t["run"]["git"] is None
    t = record_script(repo / "app", "main.py", include_git=True).trace
    assert t["run"]["git"]["dirty"] is False


def _project_with_import(repo):
    (repo / "app" / "helper.py").write_text("def g():\n    return 2\n", encoding="utf-8")
    (repo / "app" / "main.py").write_text(
        "import helper\n"
        "from pathlib import Path\n"
        "helper.g()\n"
        "Path(__file__).with_name('output.txt').write_text('made by the target')\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "import")


def test_files_written_by_the_target_do_not_describe_the_checkout(repo, monkeypatch):
    # Regression (CI on every platform): the snapshot was taken after the target ran, so
    # the __pycache__ written by its imports was reported as untracked files of the commit.
    monkeypatch.setattr(runner.sys, "dont_write_bytecode", False)
    _project_with_import(repo)
    t = record_script(repo / "app", "main.py").trace
    assert t["status"]["outcome"] == "completed"
    assert (repo / "app" / "__pycache__").is_dir()  # the target really wrote bytecode
    assert (repo / "app" / "output.txt").is_file()
    assert t["run"]["git"]["dirty"] is False
    assert t["run"]["git"]["untracked_files"] is False


def test_untracked_files_present_before_the_run_are_still_reported(repo, monkeypatch):
    monkeypatch.setattr(runner.sys, "dont_write_bytecode", False)
    _project_with_import(repo)
    (repo / "app" / "notes.txt").write_text("mine\n", encoding="utf-8")
    meta = record_script(repo / "app", "main.py").trace["run"]["git"]
    assert meta["untracked_files"] is True and meta["dirty"] is False


def test_tracked_changes_before_the_run_are_still_dirty(repo):
    (repo / "app" / "main.py").write_text("def f():\n    return 3\nf()\n", encoding="utf-8")
    assert record_script(repo / "app", "main.py").trace["run"]["git"]["dirty"] is True


def test_snapshot_is_taken_before_recording_and_timing(repo, monkeypatch):
    events = []
    real_meta, real_start = runner._git_metadata, runner.Recorder.start
    real_clock = runner.time.perf_counter_ns

    def meta(root):
        events.append("git")
        return real_meta(root)

    def start(self):
        events.append("start")
        return real_start(self)

    def clock():
        events.append("clock")
        return real_clock()

    monkeypatch.setattr(runner, "_git_metadata", meta)
    monkeypatch.setattr(runner.Recorder, "start", start)
    monkeypatch.setattr(runner.time, "perf_counter_ns", clock)
    record_script(repo / "app", "main.py")
    assert events.index("git") < events.index("clock") < events.index("start")

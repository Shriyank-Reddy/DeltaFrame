"""Recorder scope and lifecycle: environments inside the root, symlinks, coexistence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from deltaframe import recorder as recorder_mod
from deltaframe.recorder import Recorder
from deltaframe.runner import record_script
from deltaframe.schema import validate_trace
from tests.conftest import REPO_ROOT, edges, fn_aggs

MON = sys.monitoring


def record(root, script="main.py", **kw):
    result = record_script(root, script, include_git=False, **kw)
    validate_trace(result.trace)
    return result.trace


def _site_packages(env_dir: Path) -> Path:
    if os.name == "nt":
        return env_dir / "Lib" / "site-packages"
    v = sys.version_info
    return env_dir / "lib" / f"python{v.major}.{v.minor}" / "site-packages"


def test_real_project_local_venv_is_excluded_when_it_runs_the_target(project, tmp_path):
    """Record with the interpreter of a virtual environment that lives inside the root."""
    root = project(
        {
            "main.py": """
            import installed_dep

            def main():
                return installed_dep.helper()

            main()
            """,
            "src/app/__init__.py": "",
        }
    )
    env_dir = root / ".venv"
    venv.create(env_dir, with_pip=False)
    site = _site_packages(env_dir)
    assert site.is_dir()
    (site / "installed_dep.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    py = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    out = tmp_path / "t.json"
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")}
    proc = subprocess.run(
        [str(py), "-m", "deltaframe", "record", "--root", str(root), "--script", "main.py",
         "--out", str(out), "--no-git"],
        capture_output=True, text=True, timeout=120, env=env, check=False,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stderr
    trace = json.loads(out.read_text(encoding="utf-8"))
    paths = {f["path"] for f in trace["functions"]}
    assert paths == {"main.py"}, paths


def test_inactive_environment_inside_root_is_excluded_by_its_marker(project):
    root = project(
        {
            "main.py": """
            import sys, pathlib
            sys.path.insert(0, str(pathlib.Path(__file__).parent / "tox_env" / "pkgs"))
            import vendored

            def main():
                return vendored.work()

            main()
            """,
            "tox_env/pyvenv.cfg": "home = /usr/bin\n",
            "tox_env/pkgs/vendored.py": "def work():\n    return 2\n",
        }
    )
    t = record(root)
    assert {f["path"] for f in t["functions"]} == {"main.py"}


def test_similarly_named_project_folders_are_still_recorded(project):
    root = project(
        {
            "main.py": """
            from venv_tools.helpers import a
            from site_packages_report.core import b
            from lib.python3.site_packages_like import c
            a(); b(); c()
            """,
            "venv_tools/__init__.py": "",
            "venv_tools/helpers.py": "def a():\n    return 1\n",
            "site_packages_report/__init__.py": "",
            "site_packages_report/core.py": "def b():\n    return 2\n",
            "lib/__init__.py": "",
            "lib/python3/__init__.py": "",
            "lib/python3/site_packages_like.py": "def c():\n    return 3\n",
        }
    )
    a = fn_aggs(record(root))
    for fid in (
        "venv_tools/helpers.py:a",
        "site_packages_report/core.py:b",
        "lib/python3/site_packages_like.py:c",
    ):
        assert a[fid]["calls"] == 1, fid


def test_interpreter_directories_inside_the_root_are_excluded(project, monkeypatch):
    root = project(
        {
            "main.py": """
            import sys, pathlib
            sys.path.insert(0, str(pathlib.Path(__file__).parent / "python" / "Lib"))
            import bundled_stdlib_module
            bundled_stdlib_module.f()
            """,
            "python/Lib/bundled_stdlib_module.py": "def f():\n    return 1\n",
        }
    )
    fake = os.path.normcase(os.path.realpath(root / "python" / "Lib")) + os.sep
    real_dirs = recorder_mod._interpreter_dirs()
    monkeypatch.setattr(recorder_mod, "_interpreter_dirs", lambda: (*real_dirs, fake))
    assert {f["path"] for f in record(root)["functions"]} == {"main.py"}


def test_interpreter_directories_containing_the_root_do_not_exclude_it(project, monkeypatch):
    root = project({"main.py": "def f():\n    return 1\nf()\n"})
    parent = os.path.normcase(os.path.realpath(root.parent)) + os.sep
    monkeypatch.setattr(recorder_mod, "_interpreter_dirs", lambda: (parent,))
    assert fn_aggs(record(root))["main.py:f"]["calls"] == 1


def _symlink(link: Path, target: Path, is_dir: bool) -> None:
    try:
        link.symlink_to(target, target_is_directory=is_dir)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks not available here: {exc}")


def test_root_given_through_a_symlink_keeps_identities(project, tmp_path):
    real = project({"main.py": "def f():\n    return 1\nf()\n", "pkg/__init__.py": ""})
    alias = tmp_path / "alias"
    _symlink(alias, real, True)
    assert set(fn_aggs(record(alias))) == set(fn_aggs(record(real)))


def test_symlinked_file_pointing_outside_the_root_is_not_recorded(project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ext.py").write_text("def g():\n    return 1\n", encoding="utf-8")
    root = project({"main.py": "import ext\ndef f():\n    return ext.g()\nf()\n"})
    _symlink(root / "ext.py", outside / "ext.py", False)
    a = fn_aggs(record(root))
    assert "main.py:f" in a
    assert not [fid for fid in a if fid.startswith("ext.py")]


def _other_tool(tool_id: int, seen: list[str]):
    def cb(code, offset):
        seen.append(code.co_name)
        return MON.DISABLE

    MON.use_tool_id(tool_id, "other-test-tool")
    MON.register_callback(tool_id, MON.events.PY_START, cb)
    MON.set_events(tool_id, MON.events.PY_START)


def _free_other(tool_id: int) -> None:
    MON.set_events(tool_id, 0)
    MON.register_callback(tool_id, MON.events.PY_START, None)
    MON.free_tool_id(tool_id)


def test_coexists_with_another_tool_without_resetting_its_disabled_events(project):
    root = project(
        {
            "main.py": """
            def work():
                return 1
            for _ in range(3):
                work()
            """
        }
    )
    if MON.get_tool(MON.PROFILER_ID) is not None:
        pytest.skip("profiler tool id already in use in this process")

    def probe():
        return 1

    seen: list[str] = []
    _other_tool(MON.PROFILER_ID, seen)
    try:
        probe()
        probe()
        assert seen.count("probe") == 1  # the other tool disabled this location
        first = record(root)
        second = record(root)  # consecutive runs while the other tool stays active
        assert fn_aggs(first)["main.py:work"]["calls"] == 3
        assert fn_aggs(second)["main.py:work"]["calls"] == 3
        seen.clear()
        probe()
        assert "probe" not in seen, "our cleanup re-enabled the other tool's disabled event"
        assert MON.get_tool(MON.PROFILER_ID) == "other-test-tool"
    finally:
        _free_other(MON.PROFILER_ID)
    # With no other tool active, the next recording cleans up any stale marks.
    assert fn_aggs(record(root))["main.py:work"]["calls"] == 3
    assert not recorder_mod._STALE_TOOL_IDS


def test_consecutive_runs_with_a_wider_root_see_previously_out_of_scope_code(project):
    root = project(
        {
            "app/main.py": """
            import sys, pathlib
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
            from shared.util import helper
            def main():
                return helper()
            main()
            """,
            "shared/__init__.py": "",
            "shared/util.py": "def helper():\n    return 1\n",
        }
    )
    narrow = record(root / "app")
    assert not [f for f in fn_aggs(narrow) if "helper" in f]
    wide = record(root, "app/main.py")
    assert fn_aggs(wide)["shared/util.py:helper"]["calls"] == 1


def test_thread_running_only_library_code_keeps_the_trace_complete(project):
    root = project(
        {
            "main.py": """
            import threading, json
            def main():
                t = threading.Thread(target=json.dumps, args=({"a": 1},))
                t.start(); t.join()
            main()
            """
        }
    )
    t = record(root)
    assert t["completeness"]["foreign_thread_events"] == 0
    assert t["completeness"]["complete"] is True


def test_project_code_on_other_threads_is_listed(project):
    root = project(
        {
            "main.py": """
            import threading
            def background():
                return sum(range(10))
            def main():
                t = threading.Thread(target=background)
                t.start(); t.join()
            main()
            """
        }
    )
    t = record(root)
    comp = t["completeness"]
    assert comp["foreign_thread_events"] >= 1
    assert comp["foreign_thread_functions"] == ["main.py:background"]
    assert comp["complete"] is False
    assert "main.py:background" not in fn_aggs(t)


def test_function_limit_marks_the_trace_incomplete_but_valid(project):
    root = project(
        {
            "main.py": """
            def a(): return 1
            def b(): return 2
            def c(): return 3
            a(); b(); c()
            """
        }
    )
    rec = Recorder(root, max_functions=2)
    with rec:
        exec(compile((root / "main.py").read_text(), str(root / "main.py"), "exec"), {})
    assert rec.untracked_functions >= 1
    assert len(rec.functions) == 2


def test_edge_limit_keeps_counts_and_reports_unattributed_calls(project):
    root = project(
        {
            "main.py": """
            def leaf(): return 1
            def one(): return leaf()
            def two(): return leaf()
            one(); two()
            """
        }
    )
    from deltaframe.schema import build_trace

    rec = Recorder(root, max_edges=2)
    with rec:
        exec(compile((root / "main.py").read_text(), str(root / "main.py"), "exec"), {})
    trace = build_trace(
        rec,
        run={"script": "main.py", "python": {"version": "3"}},
        status={"outcome": "completed", "exit_code": 0, "wall_duration_ns": 1},
    )
    validate_trace(trace)
    comp = trace["completeness"]
    assert comp["dropped_edge_calls"] > 0 and comp["complete"] is False
    assert len(edges(trace)) == 2
    assert fn_aggs(trace)["main.py:leaf"]["calls"] == 2  # counts stay complete

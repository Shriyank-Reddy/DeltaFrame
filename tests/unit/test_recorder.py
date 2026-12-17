from __future__ import annotations

import os
import sys

import pytest

from deltaframe.recorder import Recorder, RecorderError
from deltaframe.runner import RecordingSetupError, record_script
from deltaframe.schema import validate_trace
from tests.conftest import edges, fn_aggs


def record(root, script="main.py", **kw):
    result = record_script(root, script, include_git=False, **kw)
    validate_trace(result.trace)
    return result


def test_simple_and_nested_calls(project):
    root = project(
        {
            "main.py": """
            def leaf():
                return 1

            def middle():
                return leaf() + leaf()

            def top():
                return middle()

            top()
            """
        }
    )
    t = record(root).trace
    a = fn_aggs(t)
    assert a["main.py:top"]["calls"] == 1
    assert a["main.py:middle"]["calls"] == 1
    assert a["main.py:leaf"]["calls"] == 2
    e = edges(t)
    assert e[(None, "main.py:<module>")] == 1
    assert e[("main.py:<module>", "main.py:top")] == 1
    assert e[("main.py:top", "main.py:middle")] == 1
    assert e[("main.py:middle", "main.py:leaf")] == 2
    # Depth: <module>=0, top=1, middle=2, leaf=3
    assert a["main.py:leaf"]["max_depth"] == 3
    assert t["completeness"]["complete"] is True
    assert t["status"] == {**t["status"], "outcome": "completed", "exit_code": 0}


def test_parent_links_and_chronology(project):
    root = project(
        {
            "main.py": """
            def a():
                b()
                c()
            def b(): pass
            def c(): pass
            a()
            """
        }
    )
    t = record(root).trace
    names = [t["functions"][i["fn"]]["qualname"] for i in t["invocations"]]
    assert names == ["<module>", "a", "b", "c"]
    inv = t["invocations"]
    assert inv[0]["parent"] is None
    assert inv[1]["parent"] == 0
    assert inv[2]["parent"] == 1 and inv[3]["parent"] == 1
    # Siblings are chronological and non-overlapping.
    assert inv[2]["start_ns"] + inv[2]["duration_ns"] <= inv[3]["start_ns"]


def test_repeated_invocations_have_distinct_ids(project):
    root = project(
        {
            "main.py": """
            def f(i):
                return i * 2
            for i in range(50):
                f(i)
            """
        }
    )
    t = record(root).trace
    f_invs = [i for i in t["invocations"] if t["functions"][i["fn"]]["qualname"] == "f"]
    assert len(f_invs) == 50
    assert len({i["id"] for i in f_invs}) == 50
    assert fn_aggs(t)["main.py:f"]["calls"] == 50


def test_recursion_counts_depth_and_time_not_double_counted(project):
    root = project(
        {
            "main.py": """
            def fact(n):
                return 1 if n <= 1 else n * fact(n - 1)
            fact(10)
            """
        }
    )
    t = record(root).trace
    a = fn_aggs(t)["main.py:fact"]
    assert a["calls"] == 10
    assert a["max_depth"] == 10  # <module> is depth 0, outermost fact is 1
    assert edges(t)[("main.py:fact", "main.py:fact")] == 9
    outer = next(i for i in t["invocations"] if t["functions"][i["fn"]]["qualname"] == "fact")
    # Inclusive time counts only the outermost activation.
    assert a["inclusive_ns"] == outer["duration_ns"]
    # Self time of all activations sums to no more than the outermost inclusive time.
    assert a["self_ns"] <= a["inclusive_ns"]


def test_nested_functions_and_methods_have_qualified_names(project):
    root = project(
        {
            "pkg/__init__.py": "",
            "pkg/shapes.py": """
            class Square:
                def __init__(self, s):
                    self.s = s
                def area(self):
                    def mul(a, b):
                        return a * b
                    return mul(self.s, self.s)
            """,
            "main.py": """
            from pkg.shapes import Square
            Square(3).area()
            """,
        }
    )
    a = fn_aggs(record(root).trace)
    assert "pkg/shapes.py:Square.__init__" in a
    assert "pkg/shapes.py:Square.area" in a
    assert "pkg/shapes.py:Square.area.<locals>.mul" in a
    assert "pkg/__init__.py:<module>" in a


def test_generators_count_calls_and_resumes_separately(project):
    root = project(
        {
            "main.py": """
            def gen(n):
                for i in range(n):
                    yield i
            list(gen(3))
            """
        }
    )
    t = record(root).trace
    a = fn_aggs(t)["main.py:gen"]
    assert a["calls"] == 1
    assert a["resumes"] == 3
    statuses = [
        i["status"] for i in t["invocations"] if t["functions"][i["fn"]]["qualname"] == "gen"
    ]
    assert statuses == ["yield", "yield", "yield", "return"]


def test_stdlib_and_site_packages_are_excluded(project):
    root = project(
        {
            "main.py": """
            import json, textwrap
            def work():
                return json.dumps({"a": textwrap.dedent("  x")})
            work()
            """
        }
    )
    t = record(root).trace
    assert all(f["path"] == "main.py" for f in t["functions"])


def test_identity_is_independent_of_location_on_disk(project):
    files = {
        "main.py": """
        from lib.util import helper
        def main():
            helper()
        main()
        """,
        "lib/__init__.py": "",
        "lib/util.py": "def helper():\n    return 42\n",
    }
    a = record(project(files, name="checkout_one")).trace
    b = record(project(files, name="somewhere_else")).trace
    assert set(fn_aggs(a)) == set(fn_aggs(b))
    assert edges(a) == edges(b)
    assert "lib/util.py:helper" in fn_aggs(a)


def test_line_shifts_do_not_change_identity(project):
    one = record(project({"main.py": "def f():\n    pass\nf()\n"}, "one")).trace
    two = record(project({"main.py": "\n\n\n# comment\ndef f():\n    pass\nf()\n"}, "two")).trace
    assert set(fn_aggs(one)) == set(fn_aggs(two)) == {"main.py:<module>", "main.py:f"}


def test_ambiguous_identities_are_numbered_and_marked(project):
    root = project(
        {
            "main.py": """
            square = lambda x: x * x
            cube = lambda x: x * x * x
            square(2); cube(2)
            """
        }
    )
    t = record(root).trace
    lambdas = [f for f in t["functions"] if f["qualname"] == "<lambda>"]
    assert [f["id"] for f in lambdas] == ["main.py:<lambda>@1", "main.py:<lambda>@2"]
    assert all(f["ambiguous"] for f in lambdas)


def test_timing_invariants(project):
    root = project(
        {
            "main.py": """
            import time
            def child():
                time.sleep(0.002)
            def parent():
                child(); child()
            parent()
            """
        }
    )
    t = record(root).trace
    invs = t["invocations"]
    for inv in invs:
        assert inv["duration_ns"] >= 0
        if inv["parent"] is not None:
            p = invs[inv["parent"]]
            assert inv["start_ns"] >= p["start_ns"]
            assert inv["start_ns"] + inv["duration_ns"] <= p["start_ns"] + p["duration_ns"]
    a = fn_aggs(t)
    assert a["main.py:child"]["inclusive_ns"] >= 2 * 2_000_000 * 0.9
    assert a["main.py:parent"]["inclusive_ns"] >= a["main.py:child"]["inclusive_ns"]
    assert t["status"]["wall_duration_ns"] >= a["main.py:<module>"]["inclusive_ns"]


def test_failed_execution_is_recorded_with_exception_type_only(project, capsys):
    root = project(
        {
            "main.py": """
            def explode():
                raise RuntimeError("do-not-store-this-message")
            def main():
                explode()
            main()
            """
        }
    )
    r = record(root)
    t = r.trace
    assert r.target_failed
    assert t["status"]["outcome"] == "exception"
    assert t["status"]["exception_type"] == "RuntimeError"
    assert t["status"]["exit_code"] == 1
    a = fn_aggs(t)
    assert a["main.py:explode"]["exceptions"] == {"RuntimeError": 1}
    assert a["main.py:main"]["exceptions"] == {"RuntimeError": 1}
    assert all(i["status"] == "exception" for i in t["invocations"])
    assert "do-not-store-this-message" not in str(t)
    # The developer still sees their traceback.
    assert "do-not-store-this-message" in capsys.readouterr().err


def test_caught_exception_only_marks_the_raising_frame(project):
    root = project(
        {
            "main.py": """
            def bad():
                raise KeyError("k")
            def safe():
                try:
                    bad()
                except KeyError:
                    return None
            safe()
            """
        }
    )
    t = record(root).trace
    a = fn_aggs(t)
    assert a["main.py:bad"]["exceptions"] == {"KeyError": 1}
    assert a["main.py:safe"]["exceptions"] == {}
    assert t["status"]["outcome"] == "completed"


@pytest.mark.parametrize(
    ("code", "outcome", "exit_code"),
    [
        ("import sys; sys.exit(0)", "completed", 0),
        ("import sys; sys.exit(3)", "exit", 3),
        ("import sys; sys.exit('bye')", "exit", 1),
        ("raise SystemExit", "completed", 0),
    ],
)
def test_sys_exit_is_handled(project, code, outcome, exit_code):
    t = record(project({"main.py": code + "\n"})).trace
    assert t["status"]["outcome"] == outcome
    assert t["status"]["exit_code"] == exit_code


def test_hooks_and_interpreter_state_restored_after_failure(project):
    root = project(
        {
            "helper_mod_xyz.py": "VALUE = 1\n",
            "main.py": """
            import os, sys
            import helper_mod_xyz
            sys.argv.append("mutated")
            os.chdir(os.path.dirname(os.path.abspath(__file__)))
            raise ValueError("boom")
            """,
        }
    )
    argv, path, cwd = sys.argv[:], sys.path[:], os.getcwd()
    r = record(root)
    assert r.target_failed
    assert sys.argv == argv
    assert sys.path == path
    assert os.getcwd() == cwd
    assert "helper_mod_xyz" not in sys.modules
    for tool in range(6):
        assert sys.monitoring.get_tool(tool) != "deltaframe"


def test_recordings_in_one_process_do_not_share_project_modules(project):
    a = project(
        {"main.py": "import shared\nshared.f()\n", "shared.py": "def f():\n    pass\n"}, "a"
    )
    b = project(
        {"main.py": "import shared\nshared.g()\n", "shared.py": "def g():\n    pass\n"}, "b"
    )
    ta = record(a).trace
    tb = record(b).trace
    assert "shared.py:f" in fn_aggs(ta)
    assert "shared.py:g" in fn_aggs(tb) and "shared.py:f" not in fn_aggs(tb)


def test_trace_limit_truncates_timeline_but_keeps_aggregates(project):
    root = project(
        {
            "main.py": """
            def f():
                pass
            for _ in range(100):
                f()
            """
        }
    )
    t = record(root, max_invocations=10).trace
    c = t["completeness"]
    assert c["truncated"] is True
    assert c["complete"] is False
    assert c["recorded_invocations"] == 10
    assert c["dropped_invocations"] == 91  # 101 total calls incl. <module>
    assert len(t["invocations"]) == 10
    assert fn_aggs(t)["main.py:f"]["calls"] == 100
    assert any("truncated" in n for n in c["notes"])


def test_zero_invocation_limit(project):
    t = record(project({"main.py": "def f():\n    pass\nf()\n"}), max_invocations=0).trace
    assert t["invocations"] == []
    assert t["completeness"]["truncated"] is True
    assert fn_aggs(t)["main.py:f"]["calls"] == 1


def test_other_threads_are_ignored_and_flagged(project):
    root = project(
        {
            "main.py": """
            import threading
            def work():
                return 1
            t = threading.Thread(target=work)
            t.start(); t.join()
            work()
            """
        }
    )
    t = record(root).trace
    assert fn_aggs(t)["main.py:work"]["calls"] == 1
    assert t["completeness"]["foreign_thread_events"] > 0
    assert t["completeness"]["complete"] is False


def test_script_arguments_are_passed_but_not_stored(project):
    root = project({"main.py": "import sys\nassert sys.argv[1:] == ['--token', 'hunter2']\n"})
    r = record(root, args=["--token", "hunter2"])
    assert r.outcome == "completed"
    assert r.trace["run"]["argument_count"] == 2
    assert "hunter2" not in str(r.trace)


def test_setup_errors(project, tmp_path):
    root = project({"main.py": "pass\n", "notes.txt": "x"})
    with pytest.raises(RecordingSetupError, match="root directory not found"):
        record_script(tmp_path / "missing", "main.py")
    with pytest.raises(RecordingSetupError, match="script not found"):
        record_script(root, "nope.py")
    with pytest.raises(RecordingSetupError, match=r"\.py"):
        record_script(root, "notes.txt")
    outside = tmp_path / "outside.py"
    outside.write_text("pass\n")
    with pytest.raises(RecordingSetupError, match="outside the root"):
        record_script(root, outside)


def test_recorder_refuses_double_start_and_stop_is_idempotent(tmp_path):
    r = Recorder(tmp_path)
    r.start()
    try:
        with pytest.raises(RecorderError):
            r.start()
    finally:
        r.stop()
    r.stop()
    assert not r.active


def test_recorder_reports_when_no_tool_id_is_free(tmp_path):
    taken = []
    try:
        for tool in (sys.monitoring.PROFILER_ID, 3, 4):
            if sys.monitoring.get_tool(tool) is None:
                sys.monitoring.use_tool_id(tool, "test-blocker")
                taken.append(tool)
        with pytest.raises(RecorderError, match="no free sys.monitoring tool id"):
            Recorder(tmp_path).start()
    finally:
        for tool in taken:
            sys.monitoring.free_tool_id(tool)


def test_generator_throw_and_close_are_not_counted_as_exceptions(project):
    root = project(
        {
            "main.py": """
            def gen():
                try:
                    yield 1
                except ValueError:
                    yield 2
                yield 3

            def first_only():
                for x in gen():
                    return x

            g = gen()
            next(g)
            g.throw(ValueError)
            g.close()
            first_only()
            """
        }
    )
    t = record(root).trace
    a = fn_aggs(t)["main.py:gen"]
    assert a["calls"] == 2
    assert a["exceptions"] == {}
    segments = [
        (i["entry"], i["status"])
        for i in t["invocations"]
        if t["functions"][i["fn"]]["qualname"] == "gen"
    ]
    assert segments == [
        ("call", "yield"),
        ("throw", "yield"),  # ValueError thrown in and handled inside the generator
        ("throw", "closed"),  # g.close()
        ("call", "yield"),
        ("throw", "closed"),  # abandoned generator closed after first_only returns
    ]


def test_exception_thrown_into_generator_that_escapes_is_counted(project):
    root = project(
        {
            "main.py": """
            def gen():
                yield 1
            g = gen()
            next(g)
            try:
                g.throw(KeyError("k"))
            except KeyError:
                pass
            """
        }
    )
    a = fn_aggs(record(root).trace)["main.py:gen"]
    assert a["exceptions"] == {"KeyError": 1}

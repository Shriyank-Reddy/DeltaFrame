"""Privacy guarantees: what a trace must never contain."""

from __future__ import annotations

import json
import os

from deltaframe.runner import record_script

SECRET_ARG = "sk-live-ARGUMENT-0123456789"
SECRET_ENV = "env-secret-ABCDEF-987654"
SECRET_LOCAL = "local-variable-secret-55555"
SECRET_RETURN = "return-value-secret-77777"
SECRET_EXC = "exception-message-secret-99999"


def test_trace_contains_no_runtime_values_env_or_absolute_paths(project, monkeypatch):
    monkeypatch.setenv("DELTAFRAME_TEST_API_KEY", SECRET_ENV)
    root = project(
        {
            "main.py": f"""
            import os

            def authenticate(api_key, headers):
                token = "{SECRET_LOCAL}"
                return "{SECRET_RETURN}"

            def failing(value):
                raise PermissionError("{SECRET_EXC}: " + value)

            def main():
                env = os.environ["DELTAFRAME_TEST_API_KEY"]
                authenticate("{SECRET_ARG}", {{"Authorization": "Bearer " + env}})
                try:
                    failing(env)
                except PermissionError:
                    pass

            main()
            """
        },
        name="private_project_dir",
    )
    trace = record_script(root, "main.py", args=[SECRET_ARG], include_git=False).trace
    text = json.dumps(trace)

    for secret in (SECRET_ARG, SECRET_ENV, SECRET_LOCAL, SECRET_RETURN, SECRET_EXC, "Bearer"):
        assert secret not in text, f"trace leaked {secret!r}"

    # The exception *type* is kept, the message is not.
    assert trace["aggregates"]["functions"]["main.py:failing"]["exceptions"] == {
        "PermissionError": 1
    }
    # No absolute paths: neither the project location nor the home directory.
    assert str(root) not in text
    assert str(root).replace("\\", "/") not in text
    assert str(root.parent) not in text
    home = os.path.expanduser("~")
    assert home not in text and home.replace("\\", "/") not in text
    for f in trace["functions"]:
        assert not os.path.isabs(f["path"])
    assert trace["run"]["root_name"] == "private_project_dir"


def test_no_source_code_is_stored(project):
    marker = "UNIQUE_SOURCE_MARKER_314159"
    root = project({"main.py": f"def f():\n    x = '{marker}'\n    return x\nf()\n"})
    text = json.dumps(record_script(root, "main.py", include_git=False).trace)
    assert marker not in text

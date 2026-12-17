"""Reports render untrusted names inertly and never carry target output or private values."""

from __future__ import annotations

import json
import subprocess
import sys

from deltaframe.comparison import compare_traces
from deltaframe.reporting import md_text, render_comparison_markdown, safe_text
from deltaframe.runner import record_script
from tests.conftest import REPO_ROOT

HOSTILE = "<img src=x onerror=alert(1)> [click](https://evil.example) @octocat `x` | **b**"


def test_markdown_escaping_neutralizes_markup_links_and_mentions():
    out = md_text(HOSTILE)
    assert "<img" not in out
    assert "](https://" not in out and "https://" not in out
    assert "@octocat" not in out
    assert "**" not in out and "|" not in out.replace("\\|", "")


def test_terminal_escaping_removes_control_and_bidi_characters():
    out = safe_text("evil\x1b[31mred\x07‮reversed\nnext")
    assert "\x1b" not in out and "\x07" not in out and "‮" not in out and "\n" not in out
    assert "\\u001b" in out


def _hostile_traces(project):
    src = f"""
    def handler():
        return {HOSTILE!r}
    handler()
    """
    b = record_script(project({"main.py": "def handler():\n    return 1\n"}, "b"), "main.py",
                      include_git=False).trace  # fmt: skip
    m = record_script(project({"main.py": src}, "m"), "main.py", include_git=False).trace
    return b, m


def test_markdown_report_of_hostile_names_is_inert(project):
    b, m = _hostile_traces(project)
    # A function id that looks like markup, as a crafted trace could carry.
    m["functions"][0]["qualname"] = "<b>x</b>@team"
    m["functions"][0]["id"] = f"{m['functions'][0]['path']}:<b>x</b>@team"
    old = next(iter(m["aggregates"]["functions"]))
    m["aggregates"]["functions"] = {
        m["functions"][0]["id"] if k == old else k: v
        for k, v in m["aggregates"]["functions"].items()
    }
    for e in m["aggregates"]["edges"]:
        for key in ("caller", "callee"):
            if e[key] == old:
                e[key] = m["functions"][0]["id"]
    md = render_comparison_markdown(compare_traces(b, m))
    assert "<b>" not in md and "@team" not in md


def test_reports_never_contain_target_output_or_runtime_values(project, tmp_path):
    secret = "printed-secret-123456"
    root_b = project({"main.py": "def f():\n    return 1\nf()\n"}, "b")
    body = (
        "import sys\n"
        "def f():\n"
        f"    print({secret!r})\n"
        f"    print({secret!r}, file=sys.stderr)\n"
        f"    return {secret!r}\n"
        "f()\nf()\n"
    )
    root_m = project({"main.py": body}, "m")
    files = {}
    for name, root in (("b", root_b), ("m", root_m)):
        out = tmp_path / f"{name}.json"
        proc = subprocess.run(
            [sys.executable, "-m", "deltaframe", "record", "--root", str(root), "--script",
             "main.py", "--out", str(out), "--no-git"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        assert proc.returncode == 0, proc.stderr
        files[name] = out
    cmp_json, md = tmp_path / "c.json", tmp_path / "c.md"
    proc = subprocess.run(
        [sys.executable, "-m", "deltaframe", "compare", str(files["b"]), str(files["m"]),
         "--out", str(cmp_json), "--markdown", str(md)],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stderr
    for artifact in (files["b"], files["m"], cmp_json, md):
        text = artifact.read_text(encoding="utf-8")
        assert secret not in text, artifact.name
        assert str(tmp_path) not in text and str(tmp_path).replace("\\", "/") not in text
    assert secret not in proc.stdout and secret not in proc.stderr
    assert json.loads(cmp_json.read_text(encoding="utf-8"))["format"] == "deltaframe.comparison"

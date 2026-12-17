"""Static safety checks for the composite action and workflows, and a local run of the
action's comparison script (GitHub Actions itself is not available locally)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ACTION = REPO / "action.yml"
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.yml"))
FILES = [ACTION, *WORKFLOWS]


def run_blocks(path: Path) -> dict[str, str]:
    """Map step name (or line number) -> the text of its `run:` script."""
    lines = path.read_text(encoding="utf-8").splitlines()
    blocks: dict[str, str] = {}
    name = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"\s*- ([\w-]+):(.*)$", line)
        if m:  # a new step (or list item) starts; only `- name:` names it
            name = m.group(2).strip() if m.group(1) == "name" else ""
        m = re.match(r"^(\s*)(?:- )?run: ?(.*)$", line)
        if m:
            indent = len(m.group(1))
            if m.group(2).strip() in ("|", ">"):
                body = []
                i += 1
                while i < len(lines) and (
                    not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent
                ):
                    body.append(lines[i])
                    i += 1
                key = name if name and name not in blocks else f"{name or 'run'} @ line {i}"
                blocks[key] = "\n".join(body)
                continue
            key = name if name and name not in blocks else f"{name or 'run'} @ line {i + 1}"
            blocks[key] = m.group(2)
        i += 1
    return blocks


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_expressions_inside_shell_scripts(path: Path) -> None:
    for name, script in run_blocks(path).items():
        assert "${{" not in script, f"{path.name}: step {name!r} interpolates an expression"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_never_pull_request_target(path: Path) -> None:
    assert "pull_request_target" not in path.read_text(encoding="utf-8").replace(
        "never on `pull_request_target`", ""
    )


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflows_default_to_read_only(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    top = text.split("\njobs:", 1)[0]
    assert re.search(r"^permissions:\n  contents: read$", top, re.M), path.name
    for write in re.findall(r"^\s+(\S+): write$", text, re.M):
        assert path.name == "pages.yml" and write in {"pages", "id-token"}, (path.name, write)


def test_pages_deploy_is_manual_only() -> None:
    text = (REPO / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    on = text.split("\non:", 1)[1].split("\npermissions:", 1)[0]
    assert on.strip() == "workflow_dispatch:"


def test_comment_is_opt_in() -> None:
    text = ACTION.read_text(encoding="utf-8")
    assert re.search(r"  comment:\n    description: .+\n    default: \"false\"", text)
    step = text.split("- name: Pull request comment (opt-in)", 1)[1].split("- name:", 1)[0]
    assert "inputs.comment == 'true'" in step
    assert "github.event_name == 'pull_request'" in step


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(
    not shutil.which("bash") or not shutil.which("git"), reason="needs bash and git"
)
@pytest.mark.parametrize(("fail_on", "expected"), [("high", "4"), ("none", "0"), ("bogus", None)])
def test_action_compare_script(tmp_path: Path, fail_on: str, expected: str | None) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for side in ("baseline", "modified"):
        for f in (REPO / "examples" / "orders" / side).glob("*.py"):
            shutil.copyfile(f, repo / f.name)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", side)
    script = tmp_path / "compare.sh"
    script.write_text(
        run_blocks(ACTION)["Compare revisions"] + "\n", encoding="utf-8", newline="\n"
    )
    output = tmp_path / "github_output"
    output.write_text("", encoding="utf-8")
    scripts_dir = os.pathsep.join([sysconfig.get_path("scripts"), str(Path(sys.executable).parent)])
    env = {
        **os.environ,
        "PATH": scripts_dir + os.pathsep + os.environ.get("PATH", ""),
        "RUNNER_TEMP": tmp_path.as_posix(),
        "GITHUB_OUTPUT": output.as_posix(),
        "DF_SCRIPT": "main.py",
        "DF_ROOT": ".",
        "DF_BASE": "",
        "DF_PR_BASE": "",  # not a pull request: falls back to HEAD~1
        "DF_HEAD": "HEAD",
        "DF_FAIL_ON": fail_on,
        "DF_FAIL_INCONCLUSIVE": "false",
        "DF_REPEAT": "1",
        "DF_WARMUP": "0",
        "DF_TIMEOUT": "120",
    }
    proc = subprocess.run(
        ["bash", script.as_posix()], cwd=repo, env=env, capture_output=True, text=True, timeout=300
    )
    outputs = dict(
        line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines() if line
    )
    if expected is None:
        assert proc.returncode == 2 and "fail-on must be" in proc.stdout
        return
    assert proc.returncode == 0, proc.stderr  # the step records the code; a later step gates
    assert outputs["exit-code"] == expected
    cmp = json.loads(Path(outputs["comparison"]).read_text(encoding="utf-8"))
    assert cmp["summary"]["worst_regression_severity"] == "high"
    assert Path(outputs["report"]).is_file()


def test_evidence_checker_rejects_tampered_values(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import check_evidence
    finally:
        sys.path.pop(0)
    for s in ("orders", "pricing", "inventory"):
        shutil.copyfile(
            REPO / "examples" / "artifacts" / s / "comparison.json",
            tmp_path / f"{s}-comparison.json",
        )
    assert check_evidence.check(tmp_path) == []
    orders = json.loads((tmp_path / "orders-comparison.json").read_text(encoding="utf-8"))
    lead = next(f for f in orders["findings"] if f["function"] == "db.py:run_query")
    lead["evidence"]["modified_calls"] = 80
    (tmp_path / "orders-comparison.json").write_text(json.dumps(orders), encoding="utf-8")
    problems = check_evidence.check(tmp_path)
    assert problems and "run_query" in problems[0]

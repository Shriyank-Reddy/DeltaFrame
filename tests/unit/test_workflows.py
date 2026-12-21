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
COMMENT_ACTION = REPO / "comment" / "action.yml"
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.yml"))
FILES = [ACTION, COMMENT_ACTION, *WORKFLOWS]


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


def test_fail_on_defaults_to_high() -> None:
    text = ACTION.read_text(encoding="utf-8")
    block = re.search(r"^  fail-on:\n((?:    .*\n)+)", text, re.M)
    assert block and re.search(r"^    default: high$", block.group(1), re.M)


def test_comment_is_opt_in() -> None:
    text = ACTION.read_text(encoding="utf-8")
    assert re.search(r"  comment:\n    description: .+\n    default: \"false\"", text)
    step = text.split("- name: Pull request comment (opt-in)", 1)[1].split("- name:", 1)[0]
    assert "inputs.comment == 'true'" in step
    assert "github.event_name == 'pull_request'" in step


def test_comment_action_never_runs_project_code() -> None:
    text = COMMENT_ACTION.read_text(encoding="utf-8")
    assert "actions/checkout" not in text
    assert "deltaframe compare" not in text and "compare-revisions" not in text
    # DeltaFrame comes from the action's own ref, never from the pull request's checkout.
    assert '"$DF_ACTION_PATH/.."' in text
    step = text.split("- name: Post or update the comment", 1)[1]
    assert "github.event_name == 'pull_request'" in step
    assert "GITHUB_TOKEN: ${{ github.token }}" in step


def test_action_hides_runner_files_from_the_target() -> None:
    script = run_blocks(ACTION)["Compare revisions"]
    for name in ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        assert f"-u {name} " in script
    assert "GITHUB_TOKEN" not in script


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _bash_kind(bash: str) -> str | None:
    """`uname -s` as seen by ``bash``, or None if it cannot run."""
    try:
        proc = subprocess.run(
            [bash, "-c", "uname -s"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def _windows_bash_candidates() -> list[str]:
    """Git for Windows' bash, found from git itself, then from PATH and the default install.

    Never the bare name: Windows looks in System32 before PATH, where ``bash.exe`` is the WSL
    launcher (which fails without a distribution and cannot see Windows paths as given).
    """
    found: list[str] = []
    try:
        exec_path = subprocess.run(
            ["git", "--exec-path"], capture_output=True, text=True, timeout=30, check=True
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        exec_path = ""
    if exec_path:
        for parent in Path(exec_path).parents:
            for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
                if (parent / rel).is_file():
                    found.append(str(parent / rel))
    on_path = shutil.which("bash")
    if on_path:
        found.append(on_path)
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            found.append(str(Path(base) / "Git" / "bin" / "bash.exe"))
    system_dirs = [os.path.normcase(os.environ.get("SYSTEMROOT", r"C:\Windows"))]
    return [
        c
        for c in _first_unique(found)
        if Path(c).is_file()
        and not os.path.normcase(c).startswith(tuple(system_dirs))
        and "windowsapps" not in os.path.normcase(c)
    ]


def _first_unique(paths: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for path in paths:
        seen.setdefault(os.path.normcase(path), path)
    return list(seen.values())


def find_bash() -> tuple[str | None, str]:
    """A Bash compatible with the action's scripts, as an absolute path, and why not if none."""
    if os.name != "nt":
        bash = shutil.which("bash")
        return (bash, "") if bash else (None, "bash is not on PATH")
    tried = []
    for candidate in _windows_bash_candidates():
        kind = _bash_kind(candidate)
        tried.append(f"{candidate} -> {kind}")
        if kind and kind.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            return candidate, ""
    return None, "no Git Bash found; tried: " + ("; ".join(tried) or "nothing")


BASH, NO_BASH_REASON = find_bash()


def test_bash_is_available_in_ci() -> None:
    # Skipping the action-script test silently on a CI runner would hide a regression.
    if os.environ.get("CI") and shutil.which("git"):
        assert BASH, NO_BASH_REASON
    if BASH:
        assert Path(BASH).is_absolute()


def _orders_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for side in ("baseline", "modified"):
        for f in (REPO / "examples" / "orders" / side).glob("*.py"):
            shutil.copyfile(f, repo / f.name)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", side)
    return repo


def _run_compare(
    tmp_path: Path, repo: Path, **overrides: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, str], str]:
    assert BASH is not None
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
        "DF_PR_BASE": "",  # not a pull request: falls back to the parent of head
        "DF_PR_HEAD": "",
        "DF_HEAD": "",
        "DF_FAIL_ON": "high",
        "DF_FAIL_INCONCLUSIVE": "false",
        "DF_REPEAT": "1",
        "DF_WARMUP": "0",
        "DF_TIMEOUT": "120",
        **overrides,
    }
    proc = subprocess.run(
        [BASH, script.as_posix()], cwd=repo, env=env, capture_output=True, text=True, timeout=300
    )
    diagnostics = (
        f"bash={BASH}\nexit={proc.returncode}\nstdout:\n{proc.stdout[-4000:]}\n"
        f"stderr:\n{proc.stderr[-4000:]}"
    )
    outputs = dict(
        line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines() if line
    )
    return proc, outputs, diagnostics


needs_git_bash = [
    pytest.mark.skipif(not shutil.which("git"), reason="needs git"),
    pytest.mark.skipif(BASH is None, reason=f"needs bash: {NO_BASH_REASON}"),
]


@needs_git_bash[0]
@needs_git_bash[1]
@pytest.mark.parametrize(("fail_on", "expected"), [("high", "4"), ("none", "0"), ("bogus", None)])
def test_action_compare_script(tmp_path: Path, fail_on: str, expected: str | None) -> None:
    repo = _orders_repo(tmp_path)
    proc, outputs, diagnostics = _run_compare(tmp_path, repo, DF_FAIL_ON=fail_on)
    if expected is None:
        assert proc.returncode == 2 and "fail-on must be" in proc.stdout, diagnostics
        return
    assert proc.returncode == 0, diagnostics  # the step records the code; a later step gates
    assert "exit-code" in outputs, diagnostics
    assert outputs["exit-code"] == expected
    assert outputs["head-kind"] == "commit"
    assert outputs["head-sha"] == _git(repo, "rev-parse", "HEAD")
    assert outputs["base-sha"] == _git(repo, "rev-parse", "HEAD~1")
    cmp = json.loads(Path(outputs["comparison"]).read_text(encoding="utf-8"))
    assert cmp["summary"]["worst_regression_severity"] == "high"
    assert Path(outputs["report"]).is_file()


def _pull_request_repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """main: baseline -> unrelated change; feature: the modified code; HEAD: GitHub-style merge."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for f in (REPO / "examples" / "orders" / "baseline").glob("*.py"):
        shutil.copyfile(f, repo / f.name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "baseline")
    fork_point = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "feature")
    for f in (REPO / "examples" / "orders" / "modified").glob("*.py"):
        shutil.copyfile(f, repo / f.name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "modified")
    pr_head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    (repo / "NOTES.txt").write_text("base branch moved on\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "unrelated base change")
    base_tip = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "--detach")
    _git(repo, "merge", "-q", "--no-ff", "--no-edit", "feature")
    merge = _git(repo, "rev-parse", "HEAD")
    return repo, {
        "fork_point": fork_point,
        "pr_head": pr_head,
        "base_tip": base_tip,
        "merge": merge,
    }


@needs_git_bash[0]
@needs_git_bash[1]
def test_action_on_a_pull_request_merge_commit(tmp_path: Path) -> None:
    repo, sha = _pull_request_repo(tmp_path)
    proc, outputs, diagnostics = _run_compare(
        tmp_path, repo, DF_PR_BASE=sha["base_tip"], DF_PR_HEAD=sha["pr_head"]
    )
    assert proc.returncode == 0, diagnostics
    assert outputs["head-kind"] == "pr-merge", diagnostics
    assert outputs["head-sha"] == sha["merge"]
    assert outputs["pr-head-sha"] == sha["pr_head"]
    # The merge commit's first parent: only the pull request's changes are compared.
    assert outputs["base-sha"] == sha["base_tip"]
    assert outputs["exit-code"] == "4"


@needs_git_bash[0]
@needs_git_bash[1]
def test_action_on_the_pull_request_head(tmp_path: Path) -> None:
    repo, sha = _pull_request_repo(tmp_path)
    proc, outputs, diagnostics = _run_compare(
        tmp_path,
        repo,
        DF_PR_BASE=sha["base_tip"],
        DF_PR_HEAD=sha["pr_head"],
        DF_HEAD=sha["pr_head"],
    )
    assert proc.returncode == 0, diagnostics
    assert outputs["head-kind"] == "pr-head", diagnostics
    assert outputs["head-sha"] == sha["pr_head"]
    # The merge base, not the moved base tip, so base-branch changes are not attributed.
    assert outputs["base-sha"] == sha["fork_point"]
    assert outputs["exit-code"] == "4"


@needs_git_bash[0]
@needs_git_bash[1]
def test_action_rejects_a_missing_head(tmp_path: Path) -> None:
    repo = _orders_repo(tmp_path)
    proc, outputs, diagnostics = _run_compare(tmp_path, repo, DF_HEAD="no-such-ref")
    assert proc.returncode == 2, diagnostics
    assert "is not a commit here" in proc.stdout
    assert "exit-code" not in outputs


@needs_git_bash[0]
@needs_git_bash[1]
def test_target_does_not_inherit_runner_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    marker = tmp_path / "seen.json"
    for n in (1, 2):
        (repo / "main.py").write_text(
            "import json, os\n"
            f"if {n} == 2:\n"
            "    names = ['GITHUB_ENV', 'GITHUB_PATH', 'GITHUB_OUTPUT', 'GITHUB_STEP_SUMMARY']\n"
            "    seen = {k: os.environ.get(k) for k in names}\n"
            "    open(os.environ['DF_TEST_MARKER'], 'w').write(json.dumps(seen))\n",
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"rev {n}")
    github_env = tmp_path / "github_env"
    github_env.write_text("", encoding="utf-8")
    proc, outputs, diagnostics = _run_compare(
        tmp_path,
        repo,
        DF_FAIL_ON="none",
        DF_TEST_MARKER=str(marker),
        GITHUB_ENV=github_env.as_posix(),
        GITHUB_PATH=github_env.as_posix(),
        GITHUB_STEP_SUMMARY=github_env.as_posix(),
    )
    assert proc.returncode == 0, diagnostics
    assert outputs["exit-code"] == "0", diagnostics
    assert json.loads(marker.read_text(encoding="utf-8")) == dict.fromkeys(
        ["GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"]
    )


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

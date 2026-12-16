from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


def write_project(root: Path, files: dict[str, str]) -> Path:
    """Create a small project tree from {relative_path: source}."""
    for rel, src in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(src).lstrip("\n"), encoding="utf-8")
    return root


@pytest.fixture
def project(tmp_path: Path):
    def make(files: dict[str, str], name: str = "proj") -> Path:
        return write_project(tmp_path / name, files)

    return make


@pytest.fixture(autouse=True)
def _monitoring_is_clean():
    """Every test must leave sys.monitoring exactly as it found it."""
    before = [sys.monitoring.get_tool(i) for i in range(6)]
    yield
    after = [sys.monitoring.get_tool(i) for i in range(6)]
    assert before == after, f"sys.monitoring tool ids leaked: {before} -> {after}"


def fn_aggs(trace: dict) -> dict[str, dict]:
    return trace["aggregates"]["functions"]


def edges(trace: dict) -> dict[tuple[str | None, str], int]:
    return {(e["caller"], e["callee"]): e["calls"] for e in trace["aggregates"]["edges"]}

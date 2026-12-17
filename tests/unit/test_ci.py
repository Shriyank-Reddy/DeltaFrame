"""deltaframe.ci against a local mock of the GitHub REST API (no real requests)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from deltaframe import ci

REPO = Path(__file__).resolve().parents[2]


class MockGitHub:
    def __init__(self, comments: list[dict] | None = None, status: int = 200) -> None:
        self.comments = comments or []
        self.status = status
        self.calls: list[tuple[str, str, dict | None, dict]] = []
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def _reply(self, code: int, payload: object) -> None:
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                mock.calls.append((self.command, self.path, body, dict(self.headers)))
                if mock.status != 200:
                    self._reply(mock.status, {"message": "Resource not accessible by integration"})
                    return
                if self.command == "GET":
                    query = parse_qs(urlsplit(self.path).query)
                    page = int(query["page"][0])
                    self._reply(200, mock.comments[(page - 1) * 100 : page * 100])
                elif self.command == "POST":
                    mock.comments.append({"id": 900, "body": body["body"]})
                    self._reply(201, {"id": 900})
                elif self.command == "PATCH":
                    cid = int(self.path.rsplit("/", 1)[1])
                    for c in mock.comments:
                        if c["id"] == cid:
                            c["body"] = body["body"]
                    self._reply(200, {"id": cid})

            do_GET = do_POST = do_PATCH = _handle

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def report(tmp_path: Path) -> Path:
    p = tmp_path / "report.md"
    p.write_text("## DeltaFrame runtime comparison\n\n**Regression found**\n", encoding="utf-8")
    return p


def env_for(tmp_path: Path, url: str, number: object = 7) -> dict[str, str]:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": number}}), encoding="utf-8")
    return {
        "GITHUB_TOKEN": "test-token",
        "GITHUB_REPOSITORY": "octo/demo",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_API_URL": url,
    }


def test_creates_then_updates_one_comment(tmp_path: Path, report: Path) -> None:
    gh = MockGitHub(comments=[{"id": i, "body": f"other {i}"} for i in range(1, 151)])
    try:
        env = env_for(tmp_path, gh.url)
        assert ci.post_comment(str(report), env) == "created"
        # Pagination: both pages were searched before creating.
        assert [c[1] for c in gh.calls[:2]] == [
            "/repos/octo/demo/issues/7/comments?per_page=100&page=1",
            "/repos/octo/demo/issues/7/comments?per_page=100&page=2",
        ]
        post = gh.calls[2]
        assert post[0] == "POST" and post[2]["body"].startswith(ci.MARKER)
        assert post[3]["Authorization"] == "Bearer test-token"
        report.write_text("second version", encoding="utf-8")
        assert ci.post_comment(str(report), env) == "updated"
        assert (
            gh.calls[-1][0] == "PATCH" and gh.calls[-1][1] == "/repos/octo/demo/issues/comments/900"
        )
        ours = [c for c in gh.comments if c["body"].startswith(ci.MARKER)]
        assert len(ours) == 1 and ours[0]["body"].endswith("second version")
    finally:
        gh.close()


def test_forbidden_is_a_warning_not_a_failure(tmp_path: Path, report: Path) -> None:
    gh = MockGitHub(status=403)
    try:
        result = ci.post_comment(str(report), env_for(tmp_path, gh.url))
        assert result.startswith("warning: GitHub API returned 403")
        assert "pull-requests: write" in result
    finally:
        gh.close()


def test_skips_without_token_or_pull_request(tmp_path: Path, report: Path) -> None:
    env = env_for(tmp_path, "http://127.0.0.1:9")
    assert ci.post_comment(str(report), {**env, "GITHUB_TOKEN": ""}) == "skipped: no GITHUB_TOKEN"
    for bad in (None, "7", True, -1):
        assert ci.post_comment(
            str(report), env_for(tmp_path, "http://127.0.0.1:9", bad)
        ).startswith("skipped: not a pull request")


@pytest.mark.parametrize(
    ("url", "repo"),
    [
        ("http://api.example.com", "octo/demo"),
        ("file:///etc/passwd", "octo/demo"),
        ("https://api.github.com", "octo/demo/../../x"),
        ("https://api.github.com", "octo"),
    ],
)
def test_rejects_unsafe_api_url_or_repository(url: str, repo: str) -> None:
    with pytest.raises(ci.CIError):
        ci.GitHub(url, "t", repo)


def test_long_reports_are_truncated(tmp_path: Path) -> None:
    gh = MockGitHub()
    try:
        big = tmp_path / "big.md"
        big.write_text("x" * (ci.MAX_COMMENT_CHARS + 500), encoding="utf-8")
        assert ci.post_comment(str(big), env_for(tmp_path, gh.url)) == "created"
        body = gh.calls[-1][2]["body"]
        assert len(body) < ci.MAX_COMMENT_CHARS + 200 and "truncated" in body
    finally:
        gh.close()


def test_summary_and_outputs(tmp_path: Path, report: Path) -> None:
    summary = tmp_path / "summary.md"
    assert ci.write_summary(str(report), str(summary))
    assert ci.write_summary(str(report), str(summary))
    assert summary.read_text(encoding="utf-8").count("DeltaFrame runtime comparison") == 2
    cmp = json.loads(
        (REPO / "examples/artifacts/orders/comparison.json").read_text(encoding="utf-8")
    )
    values = ci.comparison_outputs(cmp)
    assert values == {
        "verdict": "regression",
        "worst-severity": "high",
        "worst-inconclusive-severity": "none",
        "findings": "1",
    }
    out = tmp_path / "out.txt"
    assert ci.write_outputs(values, str(out))
    assert "verdict=regression\n" in out.read_text(encoding="utf-8")
    with pytest.raises(ci.CIError):
        ci.write_outputs({"verdict": "a\nb=c"}, str(out))


def test_cli_entry_point(tmp_path: Path, report: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = tmp_path / "s.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ci.main(["summary", "--markdown", str(report)]) == 0
    assert summary.exists()
    assert ci.main(["summary", "--markdown", str(tmp_path / "missing.md")]) == 2

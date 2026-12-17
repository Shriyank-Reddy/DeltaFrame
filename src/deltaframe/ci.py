"""Helpers for GitHub Actions: job summary, step outputs and an optional PR comment.

    python -m deltaframe.ci summary --markdown report.md [--comparison comparison.json]
    python -m deltaframe.ci outputs --comparison comparison.json
    python -m deltaframe.ci comment --markdown report.md

``summary`` appends the report to ``$GITHUB_STEP_SUMMARY``. ``outputs`` writes the verdict
and worst severities to ``$GITHUB_OUTPUT``. ``comment`` creates or updates one pull request
comment (found by a hidden marker); the composite action only runs it when the workflow
opts in, and it needs ``pull-requests: write``. A comment that cannot be posted, for
example from a fork's read-only token, is a warning, not a failure.

Only the standard library is used. Values from the environment and the event payload are
validated before use; nothing is passed to a shell.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

MARKER = "<!-- deltaframe:runtime-comparison -->"
MAX_COMMENT_CHARS = 60_000
MAX_PAGES = 10
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_TIMEOUT_S = 20


class CIError(Exception):
    pass


def _read_markdown(path: str) -> str:
    text = Path(path).read_text(encoding="utf-8")
    if len(text) > MAX_COMMENT_CHARS:
        text = text[:MAX_COMMENT_CHARS] + "\n\n(report truncated; see the job artifacts)\n"
    return text


def write_summary(markdown_path: str, summary_path: str | None = None) -> bool:
    target = summary_path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        print("deltaframe.ci: GITHUB_STEP_SUMMARY is not set; nothing written", file=sys.stderr)
        return False
    with open(target, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(_read_markdown(markdown_path).rstrip("\n") + "\n")
    return True


def comparison_outputs(cmp: dict[str, Any]) -> dict[str, str]:
    s = cmp["summary"]
    return {
        "verdict": str(s.get("verdict") or ""),
        "worst-severity": str(s.get("worst_regression_severity") or "none"),
        "worst-inconclusive-severity": str(s.get("worst_inconclusive_severity") or "none"),
        "findings": str(sum(1 for f in cmp["findings"] if f["severity"] != "info")),
    }


def write_outputs(values: dict[str, str], output_path: str | None = None) -> bool:
    target = output_path or os.environ.get("GITHUB_OUTPUT")
    if not target:
        return False
    with open(target, "a", encoding="utf-8", newline="\n") as fh:
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise CIError(f"output {key} must be a single line")
            fh.write(f"{key}={value}\n")
    return True


class GitHub:
    """Minimal REST client for the issue-comment endpoints."""

    def __init__(self, api_url: str, token: str, repo: str) -> None:
        parsed = urllib.parse.urlsplit(api_url)
        local = parsed.hostname in {"127.0.0.1", "localhost"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
            raise CIError("the GitHub API URL must use https")
        if not _REPO_RE.match(repo):
            raise CIError("GITHUB_REPOSITORY must look like owner/name")
        self.api = api_url.rstrip("/")
        self.token = token
        self.repo = repo

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            f"{self.api}{path}",
            data=data,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "deltaframe-ci",
                **({"Content-Type": "application/json"} if data else {}),
            },
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:  # noqa: S310
            raw = resp.read()
        return json.loads(raw) if raw else None

    def find_comment(self, number: int) -> int | None:
        for page in range(1, MAX_PAGES + 1):
            items = self.request(
                "GET", f"/repos/{self.repo}/issues/{number}/comments?per_page=100&page={page}"
            )
            if not isinstance(items, list):
                return None
            for item in items:
                body = item.get("body") if isinstance(item, dict) else None
                if (
                    isinstance(body, str)
                    and body.startswith(MARKER)
                    and isinstance(item.get("id"), int)
                ):
                    return item["id"]
            if len(items) < 100:
                return None
        return None

    def upsert_comment(self, number: int, markdown: str) -> str:
        body = {"body": f"{MARKER}\n{markdown}"}
        existing = self.find_comment(number)
        if existing is None:
            self.request("POST", f"/repos/{self.repo}/issues/{number}/comments", body)
            return "created"
        self.request("PATCH", f"/repos/{self.repo}/issues/comments/{existing}", body)
        return "updated"


def pull_request_number(event_path: str | None) -> int | None:
    if not event_path:
        return None
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pr = event.get("pull_request") if isinstance(event, dict) else None
    number = pr.get("number") if isinstance(pr, dict) else None
    return (
        number if isinstance(number, int) and not isinstance(number, bool) and number > 0 else None
    )


def post_comment(markdown_path: str, env: dict[str, str] | None = None) -> str:
    """Create or update the PR comment. Returns what happened; never raises for API errors."""
    env = dict(os.environ if env is None else env)
    token = env.get("GITHUB_TOKEN", "")
    number = pull_request_number(env.get("GITHUB_EVENT_PATH"))
    if not token:
        return "skipped: no GITHUB_TOKEN"
    if number is None:
        return "skipped: not a pull request event"
    gh = GitHub(
        env.get("GITHUB_API_URL", "https://api.github.com"), token, env.get("GITHUB_REPOSITORY", "")
    )
    try:
        return gh.upsert_comment(number, _read_markdown(markdown_path))
    except urllib.error.HTTPError as exc:
        hint = (
            " (a fork's token is read-only; grant pull-requests: write)"
            if exc.code in (403, 404)
            else ""
        )
        return f"warning: GitHub API returned {exc.code}{hint}"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return f"warning: could not reach the GitHub API: {type(exc).__name__}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m deltaframe.ci")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("summary")
    s.add_argument("--markdown", required=True)
    o = sub.add_parser("outputs")
    o.add_argument("--comparison", required=True)
    c = sub.add_parser("comment")
    c.add_argument("--markdown", required=True)
    args = p.parse_args(argv)
    try:
        if args.command == "summary":
            write_summary(args.markdown)
        elif args.command == "outputs":
            cmp = json.loads(Path(args.comparison).read_text(encoding="utf-8"))
            write_outputs(comparison_outputs(cmp))
        else:
            result = post_comment(args.markdown)
            prefix = "::warning::" if result.startswith("warning") else ""
            print(f"{prefix}deltaframe: PR comment {result}")
    except (OSError, ValueError, KeyError, CIError) as exc:
        print(f"deltaframe.ci: error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

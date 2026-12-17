# Release checklist (owner)

Everything below needs the repository owner: publishing, accounts and anything public.
Nothing here has been done yet. The version is still `0.1.0.dev0`.

## 1. Review and merge

- [ ] Review the open pull requests and the behavior changes listed in the latest
      `docs/handoff/` report.
- [ ] CI is green on Linux and Windows for Python 3.12, 3.13 and 3.14, including the `action`
      and `web` (Chromium end-to-end) jobs.
- [ ] Merge into `main`.

## 2. Decide the open product questions

- [ ] Whether the advisory call-volume findings should ever gate, after running them on
      real projects ([usefulness.md §4](usefulness.md#4-gap-found-now-reported-as-advisory-many-calls-in-new-functions)).
- [ ] Default `fail-on` for the action (`high` today).

## 3. Version 0.1.0

- [ ] Set `version = "0.1.0"` in `pyproject.toml` and `__version__` in
      `src/deltaframe/__init__.py`.
- [ ] Move `[Unreleased]` in `CHANGELOG.md` to `[0.1.0] - <date>`.
- [ ] Build and check locally:

  ```bash
  python -m pip install --upgrade build twine
  python -m build
  python -m twine check dist/*
  python -m venv /tmp/df-check && /tmp/df-check/bin/pip install dist/*.whl
  /tmp/df-check/bin/deltaframe --version
  ```

- [ ] Commit, tag `v0.1.0`, push the tag.

## 4. PyPI (optional)

- [ ] Check that the name `deltaframe` is available on PyPI (it has not been checked or
      reserved).
- [ ] Prefer trusted publishing (a `release.yml` workflow on tag push with
      `id-token: write`, environment `pypi`) over an API token. No such workflow exists yet.
- [ ] After publishing, change "Install (from source)" in the README.

## 5. GitHub Action

- [ ] After the tag, users can reference `Shriyank-Reddy/DeltaFrame@v0.1.0`. Update the
      example in `docs/github-action.md` from `@<commit-sha>`.
- [ ] Optional Marketplace listing: the action's `name` must be unique there.

## 6. Static demo (GitHub Pages)

- [ ] Settings → Pages → Source: "GitHub Actions".
- [ ] Actions → "Deploy the static demo (manual)" → Run workflow.
- [ ] Open `https://<owner>.github.io/DeltaFrame/`, check the three demos, the import and
      that nothing is requested from other origins.
- [ ] Only then add the URL to the README.

## 7. Announce

- [ ] Repository description, topics, and the screenshot in the README.
- [ ] No badges or download counts before they are real.

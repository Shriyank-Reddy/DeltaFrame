# Release checklist (owner)

State of the `0.1.0` release. "Verified" items were run on the `release/v0.1.0` branch;
"Owner" items need the repository owner because they publish something, change an account or
make something public.

**Done:** 0.1.0 was merged into `main` (`102bbbf`) and tagged `v0.1.0` on 2026-12-21.
**Not done:** repository visibility, PyPI. The hosted demo is on Firebase Hosting (section 7). The
viewer's welcome page came after the tag, so a site built from `v0.1.0` does not have it.

## 1. Verified on 2026-12-19 (Windows 11, Python 3.14.7, Edge)

- [x] `pyproject.toml` and `deltaframe.__version__` are both `0.1.0`; the changelog has a
      `[0.1.0]` section.
- [x] sdist and wheel built from a clean clone; `twine check --strict` passed for both. The
      wheel contains only the `deltaframe` package and its metadata.
- [x] Wheel installed with `--no-index` into a new virtual environment (no dependencies
      needed): `deltaframe --version` prints `deltaframe 0.1.0`. The sdist also installs.
- [x] The three examples, recorded and compared with that installed command:

  | Example | Evidence | `compare --fail-on high` | without a gate |
  |---|---|---|---|
  | orders | `run_query` 2 → 81 calls, caller edge `load_customer` 0 → 80 | exit 4 | exit 0 |
  | pricing | `parse_rules` 1 → 60, `parse_rule` 6 → 360 | exit 4 | exit 0 |
  | inventory | `ValueError` escapes 0 → 6, total calls 47 → 47 | exit 4 | exit 0 |

  `scripts/check_evidence.py` passed, both versions of each example print identical output,
  and two recordings of the same version exit 0 with `--fail-on medium`.
- [x] Viewer: the full Playwright suite passes against the production build at `/` and at
      `/DeltaFrame/` (CI now runs both).
- [x] Checked by hand at `/DeltaFrame/`: the three demos, timeline replay, and importing
      recordings made by the installed wheel. All requests stayed under `/DeltaFrame/`.
- [x] Python tests, ruff, oxlint, TypeScript and Vitest pass.
- [x] Beginner-first overview merged in (headline, one sentence, "See where it happened",
      Details collapsed, inspector closed, More menu). After the merge: Playwright passes at
      `/` and `/DeltaFrame/`, the History test passed 30 of 30 repeats, Vitest, TypeScript,
      Python tests and ruff pass, and the button opens the timeline at the first changed call
      at `/DeltaFrame/` with no console errors. Regenerating the demo artifacts changes only
      per-run values (dates, run ids, hashes, sizes), so the curated text still matches.
      oxlint could not run on this machine after the merge (Windows Application Control
      blocked its native binary); the `web` CI job runs it.

Not verified here: Linux and Python 3.12/3.13 for this commit (CI does that on the pull
request), the `comment/` action on real GitHub, and the Pages deployment itself.

## 2. Decisions for 0.1.0

- [x] Call-volume findings (`excessive_new_function_calls`, `total_calls_increased`) stay
      advisory: never part of the verdict or `--fail-on`. Revisit after real projects
      ([usefulness.md §4](usefulness.md#4-gap-found-now-reported-as-advisory-many-calls-in-new-functions)).
- [x] The action's `fail-on` default stays `high` (covered by a test).
- [ ] **PyPI name.** See section 5; only needed for a PyPI release.

## 3. Merge and tag (owner)

- [x] Open a pull request from `release/v0.1.0` and wait for all CI jobs to be green.
- [x] Merge into `main`.
- [x] Tag the merge commit:

  ```bash
  git switch main && git pull
  git tag -a v0.1.0 -m "DeltaFrame 0.1.0"
  git push origin v0.1.0
  ```

- [ ] Replace `@<commit-sha>` in `docs/github-action.md` with `@v0.1.0`. Other people can use
      the action only once the repository is public.

## 4. Publish the static demo from the private repository (owner)

The deployment workflow is manual (`workflow_dispatch`) and has never been run.

**Choose one first:**

| Option | Requirement | Who can see what |
|---|---|---|
| A. Make the repository public | any plan, including GitHub Free | code, history and demo are public |
| B. Keep it private | a paid plan that includes Pages for private repositories, such as GitHub Pro | code is private, **the demo site is still public** |

On GitHub Free the repository
[must be public](https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site).
A site with restricted access needs an organization on
[GitHub Enterprise Cloud](https://docs.github.com/en/pages/getting-started-with-github-pages/changing-the-visibility-of-your-github-pages-site).

**Before option A**, know that the whole Git history becomes public, along with
[past Actions runs and logs](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility),
pull requests and issues. A pattern scan of the history found no keys or tokens. It does
contain the commit authors' email addresses, and an early handoff report in `docs/handoff/`
contains a local user path.

1. [ ] Merge the release into `main` (the workflow must be on the default branch).
2. [ ] Option A only: Settings → General → Danger Zone → "Change repository visibility" →
       "Change visibility" → public, then confirm. Option B only: upgrade the plan.
3. [ ] Settings → Pages → Build and deployment → Source: **GitHub Actions**.
4. [ ] Actions → "Deploy the static demo (manual)" → Run workflow → branch `main`.
5. [ ] Open <https://shriyank-reddy.github.io/DeltaFrame/> and check the three demos, the
       timeline replay, a local import, and (browser developer tools → Network) that
       nothing is requested from another origin.
6. [ ] Only then add the URL to the README.

To undo: Settings → Pages → "Unpublish site". On GitHub Free, making the repository private
again also unpublishes the site.

## 5. PyPI (owner, optional, blocked)

- [ ] **Choose another distribution name.** `deltaframe` is
      [already taken on PyPI](https://pypi.org/project/deltaframe/) by an unrelated pandas
      tool (checked 2026-12-19), so this package cannot be uploaded under its current name.
      Never document `pip install deltaframe`: it installs that other project. Only `name` in
      `pyproject.toml` has to change; the `deltaframe` command and import can stay, but the
      two packages then cannot be installed in the same environment.
- [ ] Rebuild and repeat section 1 after the rename.
- [ ] Prefer trusted publishing (a `release.yml` workflow with `id-token: write` and a `pypi`
      environment) over an API token. No such workflow exists yet.
- [ ] The README uses relative links and images, which do not work on the PyPI page; make
      them absolute first.
- [ ] After publishing, change "Install (from source)" in the README.

## 6. Announce (owner)

- [ ] Repository description and topics.
- [ ] Optional Marketplace listing: the repository must be public and the action's `name`
      unique there.
- [ ] No badges or download counts before they are real.

## 7. Hosted demo on Firebase (owner)

Checked in the consoles on 2026-12-22, before this section was written:

- [x] The project is on the Spark plan and has no linked Cloud Billing account.
- [x] No Firestore (API disabled), Realtime Database or Cloud Storage bucket, so there are no
      access rules to review.
- [ ] **Authentication has never been set up**, so sign-in cannot work yet. In Firebase >
      Authentication choose Get started, then Sign-in method > Google > Enable, and set the
      support email. Enable no other provider.
- [ ] Authentication > Settings > Authorized domains: keep `deltaframe-demo.web.app` and
      `deltaframe-demo.firebaseapp.com` only, and remove `localhost`.
- [ ] Google Cloud > APIs & Services > Credentials > the OAuth web client that Firebase creates:
      add the redirect URI `https://deltaframe-demo.web.app/__/auth/handler`. The viewer uses its
      own hostname as `authDomain`.
- [ ] The browser key allows Firebase's 25 default APIs and has no website restriction.
      Recommended: limit it to the Identity Toolkit and Token Service APIs and to the two
      hostnames above, then test sign-in again.

Deploy from `web/` after `npm ci`, `npm run lint`, `npm test` and `npm run e2e`:

```bash
firebase deploy --only hosting --project deltaframe-demo
```

Then, in a fresh browser profile on the live site: the three examples, Orders replay, Python file
comparison and import while signed out; sign in, save, reload, reopen, clear and sign out; the
privacy page and the response headers.

## 8. Public source snapshot (owner)

The private repository keeps its history. The public one starts from an export without
`docs/handoff/` and this checklist:

```bash
git archive --prefix=DeltaFrame/ -o ../deltaframe-public.zip <commit> -- . \
  ':(exclude)docs/handoff' ':(exclude)docs/release-checklist.md'
```

Links in the README, the action docs and `pyproject.toml` use `Shriyank-Reddy/DeltaFrame`, so the
public repository needs that name or those links need updating.

## Repeating the package check

```bash
git clone --branch v0.1.0 https://github.com/Shriyank-Reddy/DeltaFrame.git check && cd check
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
python -m venv ../df-check
../df-check/bin/pip install --no-index dist/*.whl    # Windows: ..\df-check\Scripts\pip
../df-check/bin/deltaframe --version
```

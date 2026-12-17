# Contributing: tests and CI

Every pull request to `main` (or to the `21-story-*` stack branches), and every push to `main`, runs
[.github/workflows/ci.yml](.github/workflows/ci.yml). This page explains what it
runs, how to run the same checks locally, and what to do when one fails.

CI uses **Node 22** and **Python 3.12**. Run every command below from the
repository root.

## Test tiers

| Tier | What it covers | Needs | Command |
| --- | --- | --- | --- |
| Backend unit and API | Routes, controllers, password hashing, upload handling, with the MySQL driver mocked | Nothing running | `uv run --project backend --no-sync python -m pytest backend/tests -m "not mysql"` |
| YOLO inference | Real CPU inference on HT13 and uploads with the generic `yolo26n.pt`, in the same run as the tier above | `yolo26n.pt` at the repo root | (included above) |
| Trained sign reader | The trained detector and classifier on HT13 and an uploaded tablet | `models/` from `python scripts/fetch_models.py` | (included above; skipped without the models) |
| API contract | `contract/openapi.json` matches the backend, and the frontend only calls endpoints and reads fields that exist in it | Nothing running | Backend: `backend/tests/test_api_contract.py`; frontend: `ApiContract.spec.js` |
| MySQL integration | Registration, login, uniqueness, profile fields and the seed account against a real database | MySQL initialized by `init.sql` | `RUN_MYSQL_TESTS=1 uv run --project backend --no-sync python -m pytest backend/tests -m mysql` |
| Access matrix | Every route in the contract, called as a visitor, a user, the owner, view and edit sharers, a reviewer and an admin, answers the status in `backend/tests/authz_matrix.json`; every write refuses a missing CSRF token | Nothing running | `backend/tests/test_authz_matrix.py`; after an intended change regenerate with `UPDATE_AUTHZ_MATRIX=1` and read the diff |
| Properties | Undo restores a batch, box matching, the search query parser, for many generated inputs (Hypothesis) | Nothing running | `backend/tests/test_properties.py` |
| Concurrency | Two approvals, a release and a save, two overrides or two votes at the same moment end in one legal state | MySQL initialized by `init.sql` | `backend/tests/test_concurrency_mysql.py` (with the MySQL tests) |
| Schema drift | `init.sql` and the migrations applied in order give the same tables, columns, indexes, keys, checks and triggers; the migrations can be run twice | MySQL (root) | `python scripts/schema_drift.py --mysql "docker exec -i ase-mysql mysql -uroot -proot"` |
| Frontend unit | Vue components and views, with `fetch` stubbed | Nothing running | `npm --prefix frontend run test:unit -- --run` |
| Browser end-to-end | Sign up, log out, log in, wrong password, a refused upload, and HT 13 read by the trained reader with boxes, fraction check and history, in Chromium against the real frontend, backend and MySQL | MySQL, `models/` from `fetch_models.py --tag signs-v1`, Chromium | `cd e2e && npx playwright test` |
| Research | `fraction-solver` on synthetic data | Nothing running | `uv run --project fraction-solver --no-sync python -m pytest fraction-solver/tests -ra` |
| Research, corpus | `test_parse.py` on real lineara.eu tablets | The cached corpus (`python -m la.cli fetch`) | (included above; skipped without the corpus) |

The corpus is CC BY-NC-SA and may not be redistributed, so CI never has it: the
corpus tests always show as skipped there. The `backend` job does not download
the trained models either, so their tests are skipped there; only the `e2e` job
downloads them. A green run does not mean these
tests ran; run them locally when you change the reader or the corpus code.

## Setup

```bash
npm ci
npm --prefix frontend ci
uv sync --project backend --locked --dev --extra cpu --python 3.12
uv sync --project fraction-solver --locked --dev --python 3.12
npm --prefix e2e ci
(cd e2e && npx playwright install chromium)
```

`--extra cpu` installs CPU-only PyTorch, as CI does (1.4 GB instead of 5.8 GB).
Leave it out if you train models on a GPU with this environment.

## Reproducing each CI job

**`frontend`**

```bash
npm --prefix frontend run lint:check
npm --prefix frontend run test:unit -- --run
npm --prefix frontend run build
```

`lint:check` reports problems without changing files; `npm run lint` fixes them.

**`backend`**

```bash
uv run --project backend --no-sync python -m pytest backend/tests -m "not mysql" -ra
docker compose up -d --wait mysql
RUN_MYSQL_TESTS=1 uv run --project backend --no-sync python -m pytest backend/tests -m mysql -ra
```

The MySQL tests create test accounts and delete them afterwards. They use the
`.env.example` defaults; if you changed `MYSQL_PORT` or the credentials in `.env`,
add `--env-file .env` after `uv run`.

**`e2e`**

```bash
uv run --project backend python scripts/fetch_models.py --tag signs-v1
docker compose up -d --wait mysql
cd e2e && npx playwright test
```

Playwright starts the backend (port 8000) and the frontend (port 5173) and waits
for both; if they are already running, it reuses them. Before the tests it checks
that MySQL answers and that the trained reader is in `models/`, and stops with the
command to run if not: the tablet journey must never pass on the generic
`yolo26n.pt`. The tablet is HT 13, converted to PNG from
`backend/app/static/ht13.webp` into `e2e/.fixtures/`. It comes from SigLA
(E. Salgarella & S. Castellan) via lineara.eu (M. Navarre) under CC BY-NC-SA 4.0,
which allows redistributing it with this attribution
([ATTRIBUTION.md](backend/app/static/ATTRIBUTION.md)); the CI's screenshots and
videos show it. With `signs-v1` its KU-RO
total does not balance; the test checks that the boxes, the transliteration, a
formula and a verdict are shown, not exact counts, confidences or the verdict.

Each test signs up its own `e2e-…` account with a random password and deletes it
afterwards, even when it fails, along with its sessions and analyses. Accounts
left by an interrupted run are deleted at the start of the next one. No test
reruns: a journey that fails once fails the job.

The frontend is built and served with `vite preview`, as it would be deployed;
the dev server can reload a page mid-test.

To inspect a failure locally, open the HTML report (`cd e2e && npx playwright
show-report`) or a trace (`npx playwright show-trace test-results/<test>/trace.zip`):
each failed test keeps a screenshot, a video and a trace. Add `--headed` or `--ui`
to watch the browser.

In CI, download the `e2e-report` artifact from the run page: it holds the JUnit
report and `test-results/`, and `npx playwright show-trace <test>/trace.zip` opens
a trace. Before the upload,
[redact_diagnostics.py](e2e/redact_diagnostics.py) replaces the test passwords,
session cookies and CSRF tokens in the traces with `[redacted]`. The HTML report
is not uploaded, because it copies the traces and step titles.

**`research`**

```bash
uv run --project fraction-solver --no-sync python -m pytest fraction-solver/tests -ra
```

## Database migrations

A new database is created from `backend/app/database/init.sql`; an existing one is brought up to
date by the migrations in `backend/app/database/*/`. **Migrations are applied in file-name
order**, across all folders: each file starts with a three-digit number that no other migration
uses (`029_fix_29.sql`, `303_invites.sql`), and the folders (`migration-auth/`,
`migration-integrity/`, ...) only group related files. `sort` and `sort -V` on the file names
give the same order.

To add one:

- take the next free number after the highest one, unless it must run earlier (then pick a free
  number in the gap). Blocks so far: `0xx` the original schema, `2xx` workbench, `3xx` state
  machines and invites, `4xx` sign-in, `5xx` privacy, `6xx` accounts;
- add its path to `MIGRATIONS` in `scripts/schema_drift.py`, at its place in that order, and
  to `RUN_ONCE` if it cannot be run twice;
- put the same change into `init.sql`.

`backend/tests/test_schema_files.py` fails if a file is missing from `MIGRATIONS`, if two share a
number, or if `MIGRATIONS` is not in file-name order; the schema drift check in CI compares the
result with `init.sql`. Never renumber or edit a migration once a deployed database has run it.

## Formatting

Python is formatted with [Ruff](ruff.toml) and the frontend with
[Prettier](frontend/.prettierrc.json), both at 100 columns; `.editorconfig` covers
editors. The `format` CI job checks **only the files a pull request changes**, so
the standard applies to new work without a repository-wide reformat that would
conflict with open branches.

A changed file fails if it is new, or was formatted before the change and is not
now. A file that was already unformatted on `main` is listed as a notice and left
alone, so touching old code never forces you to reformat all of it. The one-time
full reformat is deferred until long-lived branches are merged; its commit then goes
in `.git-blame-ignore-revs`.

```bash
python3 scripts/format_check.py --base origin/main   # what CI runs
python3 scripts/format_check.py --staged             # staged changes only
uvx ruff@0.17.6 format path/to/file.py               # fix a Python file
frontend/node_modules/.bin/prettier --write frontend/src/path/to/file.vue
```

To run the staged check on every commit: `pip install pre-commit && pre-commit install`.
`git config blame.ignoreRevsFile .git-blame-ignore-revs` makes local `git blame` skip
reformat commits (GitHub does this on its own).

## Known bugs are tests that fail on purpose

A bug that is reported but not fixed yet gets a test that describes the correct
behaviour, marked as an expected failure with its issue number:

```python
@pytest.mark.xfail(reason="Known bug #27: DecompressionBombError is not caught and becomes a 500")
```

In Vitest, use `it.fails(...)` with a comment naming the issue.

These markers are strict. While the bug exists, the test fails and CI stays
green. When a change fixes the bug, the test passes, and CI **fails** with
`XPASS(strict)` (pytest) or a failing `it.fails` test (Vitest). That is the
signal to remove the marker in the same pull request as the fix, so the test
then guards against the bug coming back.

Current known bugs: none.

## When the API changes

`contract/openapi.json` is a snapshot of the backend's OpenAPI schema. If you
change a route or a response model on purpose, regenerate it and commit it with
your change:

```bash
UPDATE_API_CONTRACT=1 uv run --project backend --no-sync python -m pytest backend/tests/test_api_contract.py
```

The diff of that file shows reviewers exactly what changed in the API, and the
frontend contract tests then check that the frontend still matches it.

## Which jobs run

On a pull request, each job runs only when its area changed:

| Job | Runs when these change |
| --- | --- |
| `frontend` | `frontend/`, `package.json`, `package-lock.json`, `contract/` |
| `backend` | `backend/`, `contract/`, `fraction-solver/la/` (the backend imports it), `scripts/fetch_models.py`, `yolo26n.pt`, `docker-compose.yml`, `.env.example` |
| `research` | `fraction-solver/` |
| `e2e` | `e2e/`, `frontend/`, `backend/`, `contract/`, `fraction-solver/la/`, `scripts/fetch_models.py`, `yolo26n.pt`, `docker-compose.yml`, `.env.example`, `package.json`, `package-lock.json` |
| `format` | every pull request (see [Formatting](#formatting)) |

Changes to `.github/workflows/`, `pytest.ini` or `scripts/ci_summary.py` run
every job, and so do pushes to `main` and manual runs (Actions → CI → Run
workflow). A skipped job counts as passed for merging.

Each run's page shows a table of passed, failed, skipped and known-bug tests,
and the JUnit reports are attached to the run.

## Running the whole workflow locally

[act](https://github.com/nektos/act) runs the workflow in Docker. Two
differences from GitHub: the upload steps are skipped (reports stay in
`reports/`), and it does not remove the MySQL container between runs
(`docker rm -f ase-mysql`).

```bash
act pull_request -P ubuntu-24.04=catthehacker/ubuntu:act-24.04 --bind
```

## Order and time

The backend tests run in a random order (pytest-randomly, a dev dependency); the seed is
printed at the top of the run, and `-p randomly --randomly-seed=N` repeats an order. A test
must not depend on what another left behind. Tests about time use the `clock` fixture
(`backend/tests/conftest.py`), which freezes the rate limits' clock and the timestamps the
data controllers write; move it with `clock.advance(seconds)` instead of sleeping.

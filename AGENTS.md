# AGENTS.md — VitalForge

Personal health metrics platform: two independent FastAPI microservices sharing a Python
package (`shared/`) and one SQLite database, deployed via Docker Compose.

**PRIVACY:** This repo's Docker volume and `.garth` token cache can contain real personal
health data (weight, sleep, HRV, heart rate) and live Garmin Connect credentials. Never read,
log, print, or copy the contents of `.env`, `/app/data/fitness.db`, or `.garth/` token files
into commits, PRs, issues, or chat output. Treat any local `fitness.db` you find as sensitive
and out of scope for inspection beyond schema.

## Stack

- Python 3.12, FastAPI + uvicorn, Jinja2 server-rendered templates, vanilla JS (Chart.js on
  the dashboard), PWA manifest + service worker on each service.
- `aiosqlite` — one SQLite file (`/app/data/fitness.db` in containers) shared by both services
  via a Docker named volume (`vitalforge-data`).
- `garminconnect` (garth-based) for all Garmin Connect reads/writes, always reached through
  `shared/garmin_registry.call(person_id, op)`. Tokens persist per link to
  `/app/data/.garth/person-<id>/generation-<n>/`; Garmin passwords are never stored.
- `anthropic` SDK — optional LLM layer on top of a rules engine for health recommendations.
  Falls back to rules-only output if no `ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL` is set.
- No frontend build step, no JS package manager — templates and static JS are hand-written and
  served directly by FastAPI's `StaticFiles`/`Jinja2Templates`.

## Repo layout

```
shared/                   # imported by BOTH services as a real installed package (pip install -e .)
  auth.py                 # cookie/HMAC session auth + login page HTML + FastAPI middleware
  database.py             # aiosqlite connection + schema; migrations.py runs one-shot schema
                          # migrations on top of it (001-person-id-rebuild, Phase 1)
  database_bootstrap.py   # post-migration repairs split out of database.py
                          # (_attribute_orphaned_weight_log_rows)
  database_columns.py     # pure data: the `*_ADDITIVE_COLUMNS` lists init_db() hands to `_add_columns`
                          # (split out of database.py to stay under the line ceiling)
  env_paths.py            # path_from_env / refuse_leading_tilde: import-time read of a path-valued env
                          # var (DB_PATH's: blank = unset, leading `~` refused); stdlib only
  garmin_registry.py      # the facade: per-person Garmin links (link/relink/unlink), token dirs
                          # + GARTH_TOKEN_DIR (the monkeypatch seam), lock paths + person_flock /
                          # legacy_store_flock, call/call_paced. Imports common/runtime/errors/locks
                          # at the top; none of those imports it back (tests/test_registry_layering.py)
  garmin_registry_common.py  # leaf: link-state / attempt-limit constants, utc_now, canonical_email,
                             # call_interval_seconds, normalize_token_root (+ TokenRootRefused),
                             # configured_token_root / first_writable_ancestor (the import-time
                             # GARTH_TOKEN_DIR read and checks); imports only garmin_registry_errors
  garmin_registry_runtime.py # call permits, link-attempt quota, auth stamps, error classification,
                             # link-row publication (_publish_link); never imports the facade
  garmin_registry_legacy.py  # one-time legacy .garth flat-store adoption (bootstrap_legacy_token_store);
                             # imports the facade (never the reverse); both app lifespans import it
  garmin_registry_errors.py  # the registry's bounded error types + GarminLink; no registry import
  garmin_registry_locks.py   # root-agnostic leaf: flock_scope(key, lock_path) = flock across both
                             # processes plus the per-loop asyncio.Lock that flock alone does not give
  garmin_routes.py        # /p/{slug}/api/garmin/{status,link,relink,unlink}, mounted on both apps
  garmin_client.py        # thin wrapper over garminconnect.Garmin; `_clients` is a
                          # `(person_id, generation)` -> Garmin cache, not a singleton
vitalforge_weight/        # port 8085 — weight entry PWA, writes to Garmin + weight_log table
vitalforge_dashboard/     # port 8086 — reads synced metrics, runs sync.py + recommendations.py
vitalforge_connector/     # port 8087, internal only — optional read-only MCP connector for Claude,
                          # behind compose profile `connector`; calls the two services over HTTP
nginx/nginx.conf          # optional reverse proxy for subdomain routing (not used by docker-compose*.yml directly)
docker-compose.yml        # DEV — builds images from source (context: repo root, per-service Dockerfile)
docker-compose.prod.yml   # PROD — pulls prebuilt images from Docker Hub / GHCR, no build step
.github/workflows/docker.yml  # CI: tests, then builds images (pushes only on main / tags, not on PRs)
```

## Human-judgment chokepoints (now codified)

- **Which compose file to use:** `docker-compose.yml` builds from local source — use this any
  time you've changed `shared/`, `vitalforge_weight/`, or `vitalforge_dashboard/` and need to
  verify the change. `docker-compose.prod.yml` only pulls published images and is for
  deployment — it will silently ignore local edits. Never use `docker-compose.prod.yml` to
  validate a code change.
- **`shared/` is a blast-radius module, not a library boundary.** It has no version and no
  independent tests. It IS a real package: `pyproject.toml` declares `packages = ["shared"]`
  and each Dockerfile runs `pip install -e .`, so both services import it with plain
  `from shared.x import y` — there is no `sys.path` hack for `shared`, despite what this file
  used to claim. Any change to `shared/auth.py`, `shared/database.py`,
  `shared/garmin_registry.py`, or `shared/garmin_client.py` affects both services
  simultaneously — always re-check both
  `vitalforge_weight` and `vitalforge_dashboard` after touching `shared/`.
- **The service directories are `vitalforge_weight/` and `vitalforge_dashboard/` (underscores).**
  They are NOT pip-installed; they resolve as namespace packages off the working directory
  (`WORKDIR /app` in the images, `pythonpath = ["."]` for tests). Do not add them to
  `pyproject.toml` `packages`: each Dockerfile runs `pip install -e .` BEFORE copying its
  service directory, so listing them breaks the image build.
- **`vitalforge_dashboard/app.py` imports its siblings as a package** (`from
  vitalforge_dashboard.goals import ...`); its old `sys.path.insert` hack and the flat
  top-level imports it served are gone (b20b56c). Don't reintroduce either.
- **`VITALFORGE_SECRET` and the session cookie are shared across both services.** The same
  serializer secret and cookie name (`vf_session`) are used in both apps. This is intentional
  (single login covers both services when behind the same domain), not a bug — don't
  "fix" it by giving each service its own secret.
- **Auth is fully disabled only while the `users` table is empty**
  (`shared/auth.py`, `_is_auth_configured`). `VITALFORGE_USER`/`VITALFORGE_PASS` are one-time
  bootstrap inputs for the first admin, not the ongoing auth switch. An empty table with no
  bootstrap password still gives local development open access; once any account exists,
  auth remains enabled even if those environment variables are later removed.
- **Dashboard read endpoints do not call Garmin at request time.** `/api/metrics/{name}`,
  `/api/recommendations`, and `/api/recommendations/rules-only` only read from the local
  SQLite tables populated by `sync.py`. Garmin Connect is contacted only from
  `POST /p/{slug}/api/sync` and the scheduled sync (dashboard), `POST /p/{slug}/api/weight`
  and the strength-activity push (weight service), the `link`/`relink` routes on either
  service, and the one-time legacy-store adoption at boot — every one of them through
  the registry (`shared/garmin_registry` for routes and sync, `shared/garmin_registry_legacy`
  for the boot-time adoption). This means most dashboard bugs can be reproduced by seeding
  the local DB directly — no live Garmin account needed (see roadmap item 2).
- **`DB_PATH` and `GARTH_TOKEN_DIR` are env-overridable** (`shared/db_connection.py`,
  `shared/garmin_registry.py`), defaulting to `/app/data/...`. Point these at a scratch
  directory to run either service against an isolated database without touching the real
  `/app/data` volume. Both are read at import time; in tests, patch the module attribute
  (`tests/conftest.py::tmp_db_path` does), not just the env var. For both, a blank or
  whitespace-only value is UNSET (the default, nothing logged: a bare `NAME=` line in `.env`,
  which compose's `env_file` passes as an empty string, is one) and a non-blank value is never
  trimmed. `DB_PATH` is read through
  `shared/env_paths.path_from_env`: a value starting with `~` is REFUSED AT IMPORT -- a
  `ValueError` naming the variable, never the value, so the service does not start (nothing
  expands the `~`; expanding it would put the file under HOME, `/app`, the image). A relative
  `DB_PATH` is still accepted.
- **`GARTH_TOKEN_DIR` is normalized ONCE, at import** (`garmin_registry_common.configured_token_root`,
  which calls `normalize_token_root`): `~` expanded, `~name` and `..` refused, the root AND its
  ancestors resolved, every traversed symlink (including nested links in symlink targets)
  audited for root/service-user ownership; a patched value is used as given.
  A root that resolves to `/`, `$HOME` or the cwd is refused too (`_refuse_a_shared_directory`,
  realpath to realpath; the message names every match, and in the images HOME and WORKDIR are
  both `/app`, so a bare `~` or `.` reads "the working directory and the home directory"). Only
  those exact directories: `~/garth` and `/home` pass. A refusal logs a boot ERROR and disables
  Garmin (the global is `None`) instead of crashing. Archiving a person then succeeds without
  the person flock but leaves their token directories (it warns they were NOT removed; re-run the
  archive after fixing the variable), while unlink returns 502. The same archive fallback applies
  when a non-None root cannot prepare its person lock at runtime: remove the durable link,
  skip token cleanup, warn, and allow an idempotent archive retry after fixing the root.
  Under compose the root must live
  under `/app/data` (the volume): `~/garth` is accepted but is `/app/garth`, the image's ephemeral
  layer, so its tokens vanish when the container is recreated.
- **Two token-root checks only warn at boot, never raise.** `configured_token_root` logs one
  WARNING naming the highest ancestor (`first_writable_ancestor`) that is group- or other-writable;
  the root itself is not checked (the registry chmods it 0700), and a sticky directory owned by
  root or by the service's own uid is exempt. `check_token_root()` (called from
  `bootstrap_legacy_token_store` once the root is usable, so not for a refused one) probes the root
  plus the names garth receives below it (`person-1/generation-1` and a
  `.person-1-generation-1-probe.staging`), creating nothing below the root, and logs one
  path-free WARNING if garth and the registry disagree.
- **`shared/garmin_registry.call` is the only Garmin boundary.** Nothing else may
  authenticate or hold a Garmin client: `call()` resolves the person's durable link, picks
  the `(person_id, generation)` client (cold-loading tokens from that generation's directory
  on first use), takes the deployment-wide call permit (`garmin_call_budget`,
  `GARMIN_MIN_CALL_INTERVAL_SECONDS`), and stamps `last_auth_ok`/`last_auth_error` on the
  link. Pure helpers in `shared/garmin_client` are fine to call from anywhere -- the payload
  builders, and `push_weight_to_client` on a client the registry handed to your `op` -- what
  is off limits is `garmin_client.authenticate`/`get_client`/`_clients` outside the registry. There is no deployment credential any
  more: an unlinked person raises `GarminNotLinked` (callers report `link_required`), and a
  token Garmin rejects raises `GarminAuthenticationError` — never a re-login from `.env`.
  A re-link always gets a fresh generation, so stale work can never land on a new
  credential.
- **The legacy `.garth` flat store is adopted ONCE, at first boot.**
  `bootstrap_legacy_token_store()` (the last bootstrap step in both lifespans) verifies the old flat
  store resumes, physically moves it to `person-<id>/generation-1/garmin_tokens.json`,
  publishes the primary person's link as state `linked`, and commits the
  `legacy-garth-store-adopted` marker in `auth_migrations` — under `legacy_store_flock`
  with `person_flock` taken inside it (never the reverse; no path takes them the other
  way round). The marker, not the file, is what makes it one-time: unlink,
  archive, or a restored `.garth` backup never re-adopts. `GARMIN_EMAIL` is read only
  here (it becomes the adopted link's `garmin_email`); `GARMIN_PASSWORD` is read nowhere.
  The `legacy_bound`/`legacy_disabled` link states are retired — only `linked` exists —
  but stay in the `garmin_links` CHECK because SQLite cannot alter one (see the comment
  in `shared/database.py`).

- **`vitalforge_connector/` is deliberately cut off from everything else.** It must not import
  `shared/` or either service, mount the data volume, get `env_file: .env`, or publish a host
  port (`tests/test_connector_boundary.py`). It reads VitalForge only through the `Route` enum in
  `upstream.py`: fixed `GET` paths, with the profile from configuration, never from a tool
  argument. This version is fixed to one configured profile rather than a choice at sign-in.
  Its VitalForge account must be a plain user with `view` on that profile: admin tokens bypass
  grants, so the connector refuses one. `shaping.py` copies fields by name, so a new report
  field stays out until it is added there. A metric added to `METRIC_TABLES` must also be added
  to `MetricName` in `tools.py`. Cloudflare Access is the sign-in and `access_jwt.py` re-checks
  it on every request; never add a bypass. Setup: `docs/connector-runbook.md`.

## Verified run/build commands (from Dockerfile / README — do not invent alternatives)

```bash
# Dev, from repo root, builds from source:
cp .env.example .env        # fill in real values only when actually needed; never invent credentials
docker compose up --build
curl http://localhost:8085/health   # {"status": "ok", "service": "vitalforge-weight"}
curl http://localhost:8086/health   # {"status": "ok", "service": "vitalforge-dashboard"}

# Running a single service without Docker (matches Dockerfile CMD, from repo root):
pip install -r vitalforge_weight/requirements.txt
VF_TMP=$(mktemp -d)   # private (0700): never a guessable name in a shared /tmp
DB_PATH="$VF_TMP/vf-test.db" GARTH_TOKEN_DIR="$VF_TMP/garth" \
  uvicorn vitalforge_weight.app:app --host 0.0.0.0 --port 8085 --no-proxy-headers
rm -rf "$VF_TMP"      # when done (after Ctrl-C): the scratch DB and token dir are throwaway

# Lint and test (repo root; mirrors .github/workflows/docker.yml's `test` job).
# Use a venv, not the system/global Python — installing these into a shared interpreter
# that other tools (e.g. an LLM proxy, MCP servers) also use WILL downgrade packages like
# starlette/jinja2 out from under them:
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r vitalforge_weight/requirements.txt -r vitalforge_dashboard/requirements.txt -r vitalforge_connector/requirements.txt
pip install pytest pytest-asyncio httpx ruff playwright pytest-playwright pip-audit
pip install -e .
ruff check .
pytest -q
pip-audit -r vitalforge_weight/requirements.txt -r vitalforge_dashboard/requirements.txt -r vitalforge_connector/requirements.txt

# UI smoke tests (Playwright) — excluded from the default `pytest -q` run, see below:
playwright install --with-deps chromium   # `--with-deps` needs apt; on non-apt systems
                                           # (e.g. Fedora) run `playwright install chromium`
                                           # and ensure browser system libs are present
pytest -q -m playwright
```

`pyproject.toml` installs `shared/` as a real package (`pip install -e .`) and lists
`pytest`, `pytest-asyncio`, `httpx`, `ruff`, `playwright`, `pytest-playwright` in a
`[dependency-groups] dev` block (PEP 735 — informational for now; CI installs them
directly rather than via a `--group` flag). `[tool.pytest.ini_options]` sets
`pythonpath = ["."]`, `testpaths = ["tests"]`, `asyncio_mode = "auto"`, and
`addopts = "-m 'not playwright'"` — **`playwright`-marked tests are excluded from the
default `pytest -q` run on purpose**: `pytest-playwright`'s session-scoped `browser`
fixture keeps its own event loop running in the main thread for the rest of the process,
which breaks `pytest-asyncio`'s fixture setup for any async test that runs afterward in
the same session (`RuntimeError: Runner.run() cannot be called from a running event
loop`). Never remove that `addopts` line or merge the two suites into one `pytest`
invocation — run `pytest -q -m playwright` as a genuinely separate process instead (see
`tests/live_server.py` and `tests/test_smoke_ui.py`).
`.github/workflows/docker.yml` has a `test` job (`ruff check .`, then a "no scratch or tool-output files tracked" check, then
`pytest -q`, then `pip-audit`, then a separate Playwright-browser-install step and `pytest -q -m
playwright`) that gates `build-and-push` via `needs: test` — a failing lint, audit or
test blocks the image push. **`pip-audit` is scoped to the three `requirements.txt` files,
not the installed environment**: it still resolves and audits their transitive
dependencies (which is the point — `starlette` was transitive and unpinned until the
PYSEC-2026-1942 bump), but an advisory in `pytest`/`ruff`/`playwright` must not block an
image push for something that never ships in the image.
Tests live in `tests/` and never touch real infrastructure: `tests/conftest.py` points
`shared.db_connection.DB_PATH` and `shared.garmin_registry.GARTH_TOKEN_DIR` at a per-test
`tmp_path` and monkeypatches `shared.garmin_registry.call` to run operations against a
fake client backed by canned fixtures in `tests/fixtures/garmin/` — no live Garmin
account or `/app/data` access required. The
Playwright smoke tests reuse the same faked DB/Garmin setup but serve the app for real
over HTTP (`tests/live_server.py::LiveServer`, real `uvicorn` in a background thread)
since a browser needs an actual socket, not `httpx.ASGITransport`. There is still no
`black`, `mypy`, or `bandit` configured. See `.agent_native/agent_roadmap.md` item 1 for
the original test-suite rationale (marked DONE).

## Conventions observed in the existing code (follow these, don't impose new house style)

- FastAPI apps use `@asynccontextmanager` lifespan for startup (`init_db()`,
  `bootstrap_first_admin()`, `ensure_primary_person_grant()`, `bootstrap_migrated_token()`,
  `bootstrap_legacy_token_store()` — in that order), not `@app.on_event`. No Garmin login
  happens at startup beyond the one-time legacy adoption; clients are created lazily by
  the registry on first `call()`.
- DB access pattern: open a connection with `get_db()`, use `try/finally: await db.close()`
  per-request — no connection pooling. Preserve this pattern in new endpoints.
- Errors from Garmin calls are caught and logged, never allowed to crash a request; endpoints
  return `synced_to_garmin: false` / `garmin_error` rather than raising, except where the
  Garmin sync itself is the whole point of the request.
- Type hints are used inconsistently (present in `shared/` and `sync.py`, sparser elsewhere).
  Prefer adding hints to new/changed functions per the global Python style rule, but don't do a
  drive-by rewrite of untouched code just to add hints.
- Table names in `shared/database.py` map to metric keys via `METRIC_TABLES` in
  `vitalforge_dashboard/metrics.py` — when adding a new synced metric, you must update
  `shared/database.py` (schema), `sync.py` (populate), and this `METRIC_TABLES` dict
  (expose via `/api/metrics/{name}`) together, or the metric silently won't be queryable.
  If the new metric table is created before a future schema rebuild ships, it must also be
  added by name to `shared/migrations.py`'s `_REBUILD_TABLES` list — that list derives its
  column shapes from the live schema rather than duplicating them, so it only ever needs the
  table's name, not its columns.
- **`_REBUILD_TABLES` only covers `(person_id, date)`-keyed metric tables.** A table that keeps
  its own `id` primary key, or carries `NOT NULL`/`DEFAULT`/`CHECK`/`UNIQUE` columns, cannot go
  in that list — `_rebuild_columns` refuses exactly those shapes rather than silently dropping
  the constraint. Such tables get a hand-written rebuild instead (`_rebuild_sync_status`,
  `_rebuild_activities`, `_apply_strength_sessions_remove_garmin_target`). If you add one,
  also add it to `tests/test_migrations.py`'s parity checks: the generic
  `test_schema_parity_fresh_vs_migrated` only iterates `_REBUILD_TABLES`, so a bespoke rebuild
  whose DDL drifts from `shared/database.py`'s is invisible to it
  (`test_activities_schema_parity_fresh_vs_migrated` and
  `test_strength_sessions_schema_parity_fresh_vs_migrated` are the models — note the
  latter seeds its own pre-003 table because `tests/fixtures/production_schema.sql` predates
  `strength_sessions`, so a fixture-based version would compare fresh with fresh). A rebuild
  of a deployed table also gets its own `ensure_pre_migration_snapshot` call right before
  its `run_migration` (003 has `fitness.pre-003-strength-sessions.db`): the marker it
  commits makes the previous image refuse to boot, so the snapshot IS the rollback path.
  Note `run_migration` commits the marker even when `apply` no-ops, while the snapshot is
  gated on its predicate — a database that never had the column gets markers and no
  snapshot, which README's Upgrading section has to spell out for the operator.
- **Migrations are immutable once written — never add work to an existing marker.** A database
  that already committed a marker skips that migration wholesale forever, so anything appended
  to it silently never runs there while the app code assumes it did. Add a new marker instead
  (`002-activities-person-id` exists because the `activities` gap was found after 001 had
  already run on dev databases), and list it in `shared/migrations.py`'s `_KNOWN_MIGRATIONS` in
  the same commit — an applied marker missing from that tuple boot-loops the container.
- **Everything on the `init_db()` path runs TWICE, concurrently, against one file.** Compose
  starts both services together, so any step there needs its own cross-process story, and each
  one picks a different mechanism: `_add_columns` uses attempt-and-swallow, `run_migration` uses
  `BEGIN IMMEDIATE`, and `ensure_pre_migration_snapshot` uses an `flock` (it cannot use
  `BEGIN IMMEDIATE` — SQLite refuses `VACUUM` inside a transaction). A step with no such story
  is a bug: the snapshot had none and both services raced the same `.partial` path on the real
  001 upgrade, killing the dashboard's lifespan with a bare `disk I/O error`. Prefer an flock
  over a sentinel file — a killed container releases an flock, a sentinel file deadlocks every
  later boot.
- **A table rebuild resets `AUTOINCREMENT` unless you carry `sqlite_sequence` across by hand.**
  `DROP TABLE` deletes that table's `sqlite_sequence` row, and the `INSERT ... SELECT` leaves the
  new counter at `MAX(id)` of the rows that survived — so any id above it, belonging to a row
  deleted before the migration, gets issued a second time. `_rebuild_activities` reads the old
  `seq` before the `DROP` and restores it after the `RENAME`. Note `sqlite_sequence` has no
  `PRIMARY KEY`/`UNIQUE`, so `ON CONFLICT` cannot be used — it is `UPDATE`, then `INSERT` if the
  `UPDATE` matched nothing (which is what happens when every row was deleted and the copy was
  empty). Any future rebuild of an `AUTOINCREMENT` table needs the same treatment.
- **Two activity concepts share one database, deliberately.** `activities` holds FIT-file
  imports and is read by the dashboard; `strength_sessions` holds completed Cadence strength
  sessions and is written by the weight service (`POST /p/{slug}/api/activity`). They are
  separate on purpose and must stay that way: `activities` is FIT-only by its own
  `CHECK (source_format IN ('fit'))` and keyed on a `NOT NULL file_sha256` a manually-entered
  session does not have, and SQLite cannot alter a CHECK constraint — so "unifying" them means
  rebuilding a table two dashboard read routes already serve, changing their response shape.
  Do not unify them.
- **A `CREATE INDEX` in `init_db` cannot reference a column that only a migration adds.**
  The whole DDL block runs before any migration, so `activities`'s person-scoped index is
  guarded by a `PRAGMA table_info` check and re-created inside `_rebuild_activities` for the
  upgrade path. `weight_log` avoids this only because `_add_columns` gives it `person_id`
  earlier in the same block.

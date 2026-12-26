# VitalForge

Personal health metrics platform powered by Garmin Connect.

**Built to solve one problem:** stepping on a scale and getting that weight into Garmin Connect should be as fast as tapping your phone on an NFC tag.

### The workflow

1. Step on your scale, read your weight
2. Tap your phone on an NFC sticker attached to the scale
3. The VitalForge PWA opens instantly — type the number, hit Log
4. Weight is pushed to Garmin Connect and saved locally in under a second

No opening apps, no navigating menus, no waiting for Bluetooth sync. Just weigh, tap, done.

From there, VitalForge grew into a full health dashboard that pulls all your Garmin data (sleep, HRV, resting HR, stress, body battery, VO2 max, training load) and surfaces trends and AI-powered recommendations.

VitalForge complements [garmin-grafana](https://github.com/arpanghosh8453/garmin-grafana) rather than replacing it: grafana is the place for generic time-series charting, while VitalForge focuses on the tap-to-log weight workflow and opinionated trends and recommendations.

### Two services

- **vitalforge-weight** (port 8085) — Mobile-first PWA for quick weight logging to Garmin Connect
- **vitalforge-dashboard** (port 8086) — Health metrics dashboard with trends and AI-powered recommendations

## Quick Start (pre-built images)

No building required. Pull and run the latest images:

```bash
curl -O https://raw.githubusercontent.com/bearyjd/vitalforge/main/docker-compose.prod.yml
curl -O https://raw.githubusercontent.com/bearyjd/vitalforge/main/.env.example
cp .env.example .env
# Edit .env with your auth settings; Garmin is linked per person after first login
docker compose -f docker-compose.prod.yml up -d
```

Images are published to both registries on every push:

| Registry | Weight | Dashboard |
|---|---|---|
| **Docker Hub** | `bearyj/vitalforge-weight` | `bearyj/vitalforge-dashboard` |
| **GHCR** | `ghcr.io/bearyjd/vitalforge-weight` | `ghcr.io/bearyjd/vitalforge-dashboard` |

Or pull individually:

```bash
docker pull bearyj/vitalforge-weight:latest
docker pull bearyj/vitalforge-dashboard:latest
```

## Setup (build from source)

### 1. Clone and configure

```bash
git clone https://github.com/bearyjd/vitalforge.git
cd vitalforge
cp .env.example .env
```

Edit `.env` with your credentials:

```
ANTHROPIC_API_KEY=sk-ant-your-api-key-here
VITALFORGE_USER=admin
VITALFORGE_PASS=your-password-here
VITALFORGE_SECRET=your-random-secret-here
```

Garmin credentials do not go in `.env`: each person's Garmin account is linked from a
browser session after you sign in (see [Linking Garmin](#linking-garmin)).

### 2. Build and run

```bash
docker compose up --build
```

### 3. Verify

```bash
curl http://localhost:8085/health
curl http://localhost:8086/health
```

Visit `http://localhost:8085` for weight logging and `http://localhost:8086` for the dashboard.

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `GARMIN_EMAIL` | No | Upgrade compatibility only: read once, at first boot, to adopt a pre-existing `.garth` token store as the primary person's Garmin link (see [Upgrading](#upgrading)). Leave empty on new installs and link from the browser instead |
| `GARMIN_PASSWORD` | No | **No longer read.** Garmin passwords are submitted per person through `/p/{slug}/api/garmin/link` and never stored; remove this from `.env` |
| `GARMIN_MIN_CALL_INTERVAL_SECONDS` | No | Minimum spacing between any two Garmin Connect calls across both services (default `2`, clamped to 1–60; a non-numeric value falls back to the default). A call that would arrive sooner is refused with `429` and a `Retry-After` |
| `GARTH_TOKEN_DIR` | No | Where Garmin session tokens are kept (default `/app/data/.garth`, on the data volume). Blank means the default. Leave it unset under Docker Compose: a root outside `/app/data` is not on the volume and loses its tokens when the container is recreated. `/`, the home directory and the working directory are refused and disable Garmin; see [Storage paths](#storage-paths) |
| `DB_PATH` | No | The SQLite database file (default `/app/data/fitness.db`). Blank means the default. A value starting with `~` stops the service from starting; see [Storage paths](#storage-paths) |
| `SYNC_INTERVAL_HOURS` | No | Hours between scheduled Garmin syncs (default `2`). Must be a whole number: a blank or fractional value stops the dashboard from starting, and `0` means no wait between ticks. Each tick syncs one linked person, so a person's turn comes round every `SYNC_INTERVAL_HOURS` times the number of linked people |
| `ANTHROPIC_API_KEY` | No | Claude API key for AI recommendations (rules engine works without it) |
| `ANTHROPIC_BASE_URL` | No | Custom API base URL (e.g. `http://localhost:4000` for LiteLLM proxy) |
| `VITALFORGE_USER` | No | One-time bootstrap username (default: `admin`) — seeds the first admin account on first boot if no users exist yet; not read for ongoing auth after that (manage accounts from `/auth/admin/users` instead) |
| `VITALFORGE_PASS` | No | One-time bootstrap password for the above (min 10 characters; if it is set but shorter, the service refuses to start rather than run with auth disabled). If empty and no users exist yet, auth is disabled (open access) |
| `VITALFORGE_SECRET` | No | Secret key for signing session cookies. If unset or left as the placeholder default, a random one is generated per process at startup and a warning is logged — sessions won't survive a restart, and if you run both services, they won't share sign-on until this is set explicitly |
| `VITALFORGE_API_TOKEN` | No | Upgrade compatibility only: imported once as a named token owned by the first admin. Leave empty on new installs and create per-user tokens at `/auth/account` |
| `WEIGHT_URL` | No | Public URL for weight service (e.g. `https://weight.yourdomain.com`) |
| `DASHBOARD_URL` | No | Public URL for dashboard service (e.g. `https://health.yourdomain.com`) |
| `VITALFORGE_ALLOW_INSECURE_GARMIN_LINKS` | No | Development-only escape hatch for local HTTP: permits Garmin link/relink/unlink password submissions when set to `1`; never enable it in a deployed or network-reachable environment |
| `VITALFORGE_TRUSTED_PROXY_IPS` | No | Comma-separated source IPs of reverse proxies allowed to assert `X-Forwarded-Proto: https` for Garmin credential changes; leave unset for direct connections. The service launchers disable Uvicorn's implicit proxy-header handling, so this setting is the sole trust boundary for those routes. |
| `DEFAULT_UNIT` | No | Default weight unit: `lbs` or `kg` (default: `lbs`) |
| `TZ` | No | IANA timezone for timestamps (e.g. `America/New_York`). Omit for browser default |

Generate a random secret:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

### Storage paths

`GARTH_TOKEN_DIR` and `DB_PATH` normally stay unset. Both are read once, at startup, and both
services must see the same values: they share one database and one token tree.

- **Blank means unset.** An empty or whitespace-only value (such as a bare `GARTH_TOKEN_DIR=`
  line in `.env`, which `env_file` passes as an empty string) selects the default and logs
  nothing. A non-blank value is not trimmed: leading and trailing spaces stay part of the path.
- **`DB_PATH` must not start with `~`.** Nothing expands it, and expanding it would put the
  database in `/app`, the container image's own layer rather than the data volume. The service
  refuses to start instead. The container logs `ValueError: DB_PATH must not start with '~' (it
  is never expanded); write the path out in full` (never the value itself) and, under
  `restart: unless-stopped`, restarts in a loop. Fix `.env`, then run `docker compose up -d` to
  recreate the containers; a restart keeps the old environment. A relative path is still
  accepted; it is relative to `/app` in the images.
- **`GARTH_TOKEN_DIR` may not be `/`, the home directory or the working directory.** The
  registry sets its token root to mode `0700` and keeps lock files there, so it must not be one
  of these shared directories. In the images the home directory and the working directory are
  both `/app`, so `~`, `.` and `/app` are refused. Only those exact directories are refused: `~/garth`
  and `/home` are accepted, but `~/garth` is `/app/garth`, outside the data volume, so its tokens
  are lost whenever the container is recreated. Keep the root under `/app/data`. A `~user` path, a
  `..` component, a symlink loop and a symlink owned by another user are refused as well.
  Ownership is checked for every symlink traversed, including nested links inside another
  symlink's target; only root or the service user may own those links.

A refused `GARTH_TOKEN_DIR` does not stop the services; it disables Garmin. At startup each
service logs, at `ERROR` level,

```
GARTH_TOKEN_DIR is unusable (the working directory and the home directory); Garmin features are disabled
```

where the parenthesis names every directory the value matched (`the filesystem root`, `the
working directory`, `the home directory`), another refusal above (`another user's home`, `a '..'
component`, `a symlink owned by another user`, `a symlink loop`) or an error type such as
`OSError`; the path itself is never logged. This line, and the writable-directory warning below,
print before the services configure their log format, so they carry no timestamp or level in
front. A warning `Legacy Garmin token-store adoption could not prepare its token root` follows
once startup reaches the lifespan. Until `.env` is fixed and the containers are recreated
(`docker compose up -d`; a restart keeps the old environment), weigh-ins are saved locally with
`synced_to_garmin: false`, link, relink and unlink answer `502`, and the dashboard's syncs still
run but every read fails without contacting Garmin, so each sync records `completed with N
errors` and logs two warnings per read. Archiving a person still succeeds, but their token
directories are not removed; see [Linking Garmin](#linking-garmin).

The same `could not prepare its token root` warning with no `GARTH_TOKEN_DIR is unusable` line
before it means the root passed these checks but the service user cannot create it or make it
private. Check the owner and permissions of the directory and of its parent. Garmin is unusable
in the same way (the same `502`s and failed syncs) until that is fixed. Archiving a person still
succeeds if token-root lock setup fails: it removes their durable link and skips token cleanup,
with the same warning and retry procedure as a refused root below.

Two other warnings do not stop either service. The first is advisory; the second means Garmin
logins will fail until it is fixed:

- `GARTH_TOKEN_DIR is below a directory other users can write ('<path>'); another local
  user could replace the token root` names the highest directory above the token root that is
  group- or other-writable, and the root is still used. Tighten that directory (for example
  `chmod go-w`) or move the root below one only the service user can write. The root itself is
  not checked, since the registry makes it `0700`, and a sticky directory owned by root or by the
  service's own user (`/tmp` on a normal host) is not reported. The default `/app/data/.garth`
  in the images does not trigger it.
- `Garmin token root is not a directory garminconnect will use (<reason>); every Garmin
  login will fail until GARTH_TOKEN_DIR is fixed` (logged at `WARNING` level once startup reaches
  the lifespan) means the root passed the checks above but the
  installed `garminconnect` would address a different directory or refuses the root or a name
  VitalForge creates below it (a person's `generation-<n>` directory or a hidden staging
  directory); it can appear after a `garminconnect` upgrade. The reason is `another directory` or
  an error type such as `ValueError`. It is not logged for a refused root; look for the
  `GARTH_TOKEN_DIR is unusable` line above instead.

## Architecture

```
vitalforge/
├── shared/                    # Shared Python modules
│   ├── auth.py                # Cookie-session + bearer-token authentication
│   ├── database.py            # SQLite connection and schema setup
│   ├── garmin_registry.py     # Per-person Garmin links: link/relink/unlink, token dirs, call pacing
│   ├── garmin_routes.py       # /p/{slug}/api/garmin/* lifecycle routes, mounted on both services
│   └── garmin_client.py       # Garmin Connect API wrapper (garminconnect), one client per link
├── vitalforge_weight/         # Weight logging PWA service
│   ├── app.py                 # FastAPI app — weight CRUD + Garmin push
│   ├── templates/index.html   # Mobile-first weight entry UI
│   └── static/                # PWA manifest, service worker, icons
├── vitalforge_dashboard/      # Health dashboard service
│   ├── app.py                 # FastAPI app — metrics API + sync
│   ├── sync.py                # Garmin data sync (scheduled + manual)
│   ├── recommendations.py     # Hybrid rules + LLM recommendation engine
│   ├── templates/index.html   # Dashboard UI with Chart.js visualizations
│   └── static/                # PWA manifest, service worker
├── nginx/                     # Reverse proxy config for custom domains
├── docker-compose.yml         # Development — builds from source
├── docker-compose.prod.yml    # Production — pulls from GHCR
└── .github/workflows/         # CI/CD — builds and pushes Docker images
```

- **Data volume** — SQLite database and Garmin auth tokens persist in a Docker volume at `/app/data`; tokens live under `/app/data/.garth/person-<id>/generation-<n>/`, one directory per link
- **Docker health checks** — Both containers report health via `/health` endpoint
- **Non-root containers** — Entrypoint fixes volume permissions, then drops to dedicated `vitalforge` user
- **CI/CD** — GitHub Actions builds and pushes images to GHCR on every push to `main`

### Data sync

The dashboard automatically syncs from Garmin Connect on a schedule: every 2 hours
(`SYNC_INTERVAL_HOURS`) one tick syncs the linked, non-archived person whose last sync is oldest
(`next_person_to_sync`), so with several linked people each person's turn comes round every
2 hours times the number of people. You can also trigger a manual sync for any person you hold
`manage` on from the dashboard UI.
Both need that person to have a Garmin link: a manual sync on an unlinked person is refused
with `{"status": "link_required", ...}` and nothing is started. Synced metrics:

- Sleep duration and sleep score
- Resting heart rate and HRV
- Body Battery (daily high/low)
- Stress levels
- VO2 Max
- Weight, body fat %, body water %, bone mass, and muscle mass
- Training load
- Steps and active calories

All of the above are synced, stored, and queryable via `/p/{slug}/api/metrics/{name}` (see
[API Reference](#api-reference)). The dashboard UI currently charts weight and body fat
only — body water, bone mass, and muscle mass are not yet rendered as charts, though the
data is there for anyone querying the API directly.

**Garmin throttling (`429`).** When Garmin answers a person's sync with a `429`, that person's
scheduled syncs are skipped for 15 minutes; each further consecutive `429` doubles the wait (15
minutes, 30 minutes, 1, 2, 4, then 6 hours, which is the cap). The scheduler sleeps
`SYNC_INTERVAL_HOURS` (default 2) after each tick and each tick syncs one person, so between
restarts a backoff only delays a person when it outlasts their normal turn (the interval times
the number of linked people): with the default, the 4 and 6 hour steps for one linked person,
only the 6 hour step for two, none for three or more. The state lives in the database
(`sync_status.backoff_until` and `backoff_streak`), so a restart does not reset it; the first
tick runs at boot, so even a short backoff still running then pushes that person to a later
tick. A sync that runs to the end with at least one answer from Garmin (even with some metrics
skipped) clears it; one that stops early for any other reason, gets no answers, or crashes
leaves it as it was. A manual sync is not blocked by a backoff in progress, but its result
updates it like any other. A person's first scheduled sync after boot is a 90-day backfill,
retried while it stops early; once two of those have been throttled, the person drops to the
3-day window.

### Recommendations engine

The recommendations feature uses a hybrid approach:

1. **Rules engine** — Detects patterns like consecutive poor sleep, elevated RHR, declining HRV, overtraining risk, and cross-metric correlations
2. **LLM layer** (optional) — Sends findings to Claude API for personalized, actionable recommendations

If no `ANTHROPIC_API_KEY` or `ANTHROPIC_BASE_URL` is set, the system falls back to rules engine output only.

### Authentication

VitalForge has real user accounts (a `users` table, shared by both services) instead of one
password for everyone. Two roles:

- **admin** — everything a `user` can do, plus creating/editing/deleting any account from
  `/auth/admin/users`.
- **user** — logs weigh-ins, views the dashboard, manages their own password from
  `/auth/account`.

**First boot.** If no users exist yet, `VITALFORGE_USER`/`VITALFORGE_PASS` seed one admin
account automatically — after that, those two env vars are no longer read for ongoing auth,
only for this one-time bootstrap. An empty `users` table (both env vars unset) means auth is
disabled entirely (open access), matching local-dev convenience; the moment any account
exists, auth is always on for both services.

Two credential types, both optional and checked independently — a request with either a
valid cookie or a valid bearer token is authenticated, and a wrong or missing one never
blocks the other:

- **Cookie-based session auth** for browsers, 30-day expiry. A signed cookie only proves
  *who* you are — your role is re-read from the database on every request, so demoting or
  deleting an account takes effect on its very next request, not after the cookie expires.
- **Bearer-token auth** for unattended/machine clients (Tasker, scripts, the Bascule Android
  client). Each account creates named tokens from `/auth/account`; the raw value is shown
  only once and requests present it as `Authorization: Bearer <token>`. Only a SHA-256 hash
  is stored. Tokens inherit their owner's current role and can be revoked independently, with one
  exception: even an admin token cannot create, edit or delete users, persons or grants
  (those need a logged-in browser session and get `403` otherwise). Cookie-session
  writes to those routes must also send `X-VitalForge-Write: admin` (the admin pages do).
  Existing `VITALFORGE_API_TOKEN` values are imported once for upgrade compatibility as a
  token owned by the first admin.

**Revoking a credential.** Rotating one does **not** revoke the other:

- Rotate `VITALFORGE_SECRET` to invalidate every outstanding session cookie at once.
- Revoke an individual bearer token from `/auth/account`, or from the administrator token
  list. Tokens do not expire automatically.
- Delete a user's account from `/auth/admin/users` to revoke their sessions, all of their
  tokens, and every person-access grant they held outright — takes effect immediately, not
  just on their next login.

### People and access

Accounts (*who logs in*) and people (*whose health data it is*) are separate. Every
person-scoped URL is `/p/{slug}/…`, and an account can only open a person it holds a grant
on. Administrators manage both from `/auth/admin/persons`.

Three access levels, ranked — a route asking for `view` is satisfied by anything higher:

| Level | Can |
|---|---|
| `view` | Read that person's dashboard, metrics, weight history and recommendations |
| `manage` | Everything in `view`, plus logging weigh-ins and triggering a sync |
| `own` | Everything in `manage`, plus granting and revoking other accounts' access |

Administrators reach every non-archived person regardless of grants, and can manage grants on
any person including archived ones.

A few behaviours are deliberate and worth knowing before they surprise you:

- **A person is archived, never deleted.** Their data is kept, they drop out of every
  dashboard, and `/p/{slug}/` stops resolving. **Slugs are never reused**, archived ones
  included — a freed slug would let an old bookmark open a different person's health data.
  For the same reason a slug cannot be renamed after creation.
- **Exactly one person is primary**: among other things, the only person a pre-existing
  `.garth` token store is adopted for. Scheduled Garmin syncs rotate over every linked person,
  not just the primary. Garmin links are managed per person, so promotion does not move or
  change a person's Garmin link. The primary person cannot be archived; promote someone else
  first.
- **A person can end up with zero grants** — by revoking the last one, or by deleting the
  only account that held it. That is allowed on purpose: any administrator can still reach
  them and restore access, and the alternative would make deleting an *account* fail for
  reasons invisible from the users page.
- **Asking for a person you cannot reach returns 404, not 403**, whether or not they exist.
  The two answers are identical so that guessing cannot enumerate the household.
- **Open access (empty `users` table) does not include these pages.** Like `/auth/admin/users`,
  the person-administration surface needs a real admin account. Use `scripts/seed_db.py
  --person` to put extra people into a development database.

If a token is leaked, revoke that token. If the session signing secret is leaked, rotate
`VITALFORGE_SECRET` to invalidate all cookies.

### Linking Garmin

Each person has their own Garmin Connect link, or none. A link is created by submitting that
person's Garmin credentials once; only the resulting session tokens are kept (on disk, under
`/app/data/.garth/person-<id>/generation-<n>/`), never the password.

Administrators can manage links at `/auth/admin/persons` on either service. Select a person's
**Access** button to load their Garmin status, then use **Link Garmin**, **Re-link Garmin** or
**Unlink Garmin**. Link and re-link ask for that person's Garmin email and password plus your
current VitalForge password; unlink asks for your current VitalForge password. Use HTTPS.
The page shows redacted link status and hides credential controls for archived people.

Both services mount the same four routes:

| Method | Endpoint | Body | Description |
|---|---|---|---|
| `GET` | `/p/{slug}/api/garmin/status` | — | Whether the person is linked, plus last-success/last-failure times |
| `POST` | `/p/{slug}/api/garmin/link` | `{"email", "password", "current_password"}` | Link a Garmin account to a person who has none |
| `POST` | `/p/{slug}/api/garmin/relink` | `{"email", "password", "current_password"}` | Replace the person's link (new credentials or a rejected token) |
| `POST` | `/p/{slug}/api/garmin/unlink` | `{"current_password"}` | Remove the link and delete its tokens |

`email`/`password` are the Garmin Connect credentials; `current_password` is the password of
the VitalForge account making the request (a step-up check, so a stolen cookie alone cannot
change a link). Extra fields are rejected.

All four require, in this order:

1. **A browser session cookie** holding `manage` (or higher) on the person. Bearer tokens are
   refused even when their owner holds `manage`, and so are anonymous open-access callers —
   both get the same non-enumerating `404 Person not found` that a stranger gets. `status`
   is included in this rule: an API token must not be able to learn who in a household has a
   linked account.
2. **HTTPS**, for the three password-carrying routes. Plain HTTP is refused with `400`. A
   reverse proxy terminating TLS must be listed in `VITALFORGE_TRUSTED_PROXY_IPS` for its
   `X-Forwarded-Proto: https` to count; `VITALFORGE_ALLOW_INSECURE_GARMIN_LINKS=1` waives the
   check for local development only.
3. **The step-up password**, checked before anything is sent to Garmin (`401 Current password
   incorrect`).

Responses are the same redacted status object the `GET` returns — the Garmin email is never
echoed, and errors are bounded codes, not provider text:

```json
{"linked": true, "last_auth_ok": "2026-09-18T07:12:04+00:00", "last_auth_error": null, "last_auth_error_at": null}
```

`last_auth_error`, when set, is one of `auth_failed`, `rate_limited`, `network`, `unknown`.

| Status | Meaning |
|---|---|
| `200` | Done; body is the status object above |
| `400` | Not HTTPS (see 2. above) |
| `401` | `current_password` wrong, or your account changed mid-request — sign in again |
| `401` `Garmin authentication failed` | Garmin rejected the credentials |
| `404` | No such person, no `manage` grant, bearer token, or anonymous caller — indistinguishable on purpose |
| `409` | That Garmin account is already linked to a different person |
| `422` | Malformed body (the rejected input is never echoed back) |
| `429` | Rate limited — the deployment-wide Garmin call spacing (`GARMIN_MIN_CALL_INTERVAL_SECONDS`), the per-account link limit of 3 attempts per 15 minutes, or Garmin throttling the login itself; honour `Retry-After` |
| `502` | Garmin could not be reached or answered unexpectedly — including a login that hit a network error or a transient block; retry |

From a shell, reuse the `vf_session` cookie your browser holds after signing in (DevTools →
Application → Cookies):

```bash
curl -sS https://health.example.com/p/alice/api/garmin/link \
  -H 'Content-Type: application/json' \
  --cookie 'vf_session=<paste the cookie value>' \
  -d '{"email": "alice@example.com", "password": "garmin-password", "current_password": "vitalforge-password"}'
```

A link that Garmin later rejects (password changed, session revoked) is **not** re-tried with
anything from `.env`: `status` reports `last_auth_error: "auth_failed"`, that person's syncs
and weight pushes report `auth_failed` (an unlinked person's report `link_required`), and the
fix is `relink`. A login that merely hit a transient block, network error, or throttle also
stops that sync, but reports its own code (`network`, `rate_limited`, `unknown`), leaves the
link in place, and is simply retried at the next sync — only `auth_failed` needs a `relink`.
Archiving a person removes their link and tokens. The exception is a deployment whose
`GARTH_TOKEN_DIR` was refused at startup or cannot prepare its person lock at runtime (for
example, the service user cannot create the token root; see [Storage paths](#storage-paths)): the archive
still succeeds and removes the link, but the person's token directories stay on disk and the log
says `Archived person's Garmin token directories were NOT removed`. After fixing
`GARTH_TOKEN_DIR` and recreating the containers (`docker compose up -d`), an administrator can
repeat the archive from a logged-in browser session (`POST /api/persons/{id}/archive`, which
is idempotent; an API token gets `403`) to remove them from
the current token root, or delete `person-<id>` by hand from whichever root the tokens are
actually in. Unlinking in that state fails with `502`.

## Deployment

### Docker images

Images are automatically built and pushed to **Docker Hub** and **GHCR** on every push to `main`:

- `bearyj/vitalforge-weight:latest` / `ghcr.io/bearyjd/vitalforge-weight:latest`
- `bearyj/vitalforge-dashboard:latest` / `ghcr.io/bearyjd/vitalforge-dashboard:latest`

Tagged releases (`v1.0.0`) also produce versioned image tags.

### Deploy to a server

```bash
# On your server
mkdir vitalforge && cd vitalforge
curl -O https://raw.githubusercontent.com/bearyjd/vitalforge/main/docker-compose.prod.yml
curl -O https://raw.githubusercontent.com/bearyjd/vitalforge/main/.env.example
cp .env.example .env
# Edit .env with your credentials
docker compose -f docker-compose.prod.yml up -d
```

### Claude connector (optional)

`vitalforge_connector/` is a separate, read-only service that lets Claude read one person's
trends when asked. It is off by default: a normal `docker compose up` does not start it.

- **Sign-in:** Cloudflare Access protects its own public address and lets in one email. The
  service checks that sign-in again on every request. The dashboard and weight service stay private.
- **Data:** it calls existing `GET` routes with a view-only VitalForge account's token. It has no
  data volume, no `.env`, no Garmin access, and no way to sync or write.
- **One profile:** this version is fixed to one configured profile instead of offering a profile
  choice at sign-in. No tool takes a person's name.
- **Left out:** notes, tags, workout session names, goals and profile names.
- **Keep in mind:** what Claude reads leaves your server and stays in that chat.

| Tool | Returns |
|---|---|
| `data_status` | Last sync, latest dates and missing days per metric |
| `weekly_review` | This week against last week, and what the rules flag |
| `compare_periods` | Averages for 7, 30 or 90 days against the period before, plus readiness |
| `metric_history` | Daily values for 1 to 5 metrics, up to 90 days |
| `recent_workouts` | Strength sessions and imported activities, up to 30 days |

Set it up with the [connector runbook](docs/connector-runbook.md).

### Update to latest

```bash
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

## Upgrading

Some releases (starting with the `001-person-id-rebuild` schema migration) change the
database schema in a way that is not safely readable by an older image. For these:

1. **Stop both services before upgrading**: `docker compose down`, not a rolling restart —
   an old container must never run against the new schema mid-upgrade. This step is the only
   thing protecting you here, and it is not optional. The boot-time schema guard cannot catch
   this particular case: the image that shipped the guard already lists `001-person-id-rebuild`
   as a migration it knows, so it will start happily against the rebuilt schema and read the
   metric tables *without* a `person_id` filter — quietly merging every person's data together.
   The guard only refuses migrations newer than itself. Take both services down.

   An old **weight** service does something different and worse: its `INSERT` predates
   `person_id` entirely, so anything you log through it lands unattributed and is invisible
   to `/recent`, `/trend` and delete — not merged, missing. The next boot of a current image
   repairs those rows automatically by assigning them to the primary person (logged as a
   warning), but the timestamps will be whatever the old container recorded. Still: take both
   services down.
2. Pull/build the new images, then `docker compose up`.
3. The new image takes an automatic pre-migration snapshot (`fitness.pre-001-person-id.db`,
   next to `fitness.db` in the `vitalforge-data` volume) before it changes anything, verified
   with a SQLite integrity check. To name the primary person yourself, set
   `VITALFORGE_PRIMARY_PERSON` in `.env` **before** this upgrade — it is read once, during the
   one-shot migration. Without it the name defaults to the first admin's username, slugified,
   on an upgrade of an existing deployment, and to `primary` on a brand-new install (where no
   admin account exists yet at the moment the migration runs).
4. If the migration fails (most commonly: insufficient free space for the snapshot), the
   container will restart-loop with an error naming the cause and the fix. Free up space and
   restart, or — after taking your own volume-level backup — set
   `VITALFORGE_SKIP_MIGRATION_SNAPSHOT=1` to proceed without the automatic snapshot.
5. **Rollback**: stop both services, replace `fitness.db` with the pre-migration snapshot
   (removing any `-wal`/`-shm` sidecar files), redeploy the previous images.
6. Once the upgrade is verified good and at least 7 days have passed, delete
   `fitness.pre-001-person-id.db` — it is a full second copy of your health data and is not
   cleaned up automatically.

### Per-person Garmin links (migrations 003 and 004)

This release moves Garmin from one deployment-wide credential in `.env` to a link per person
(see [Linking Garmin](#linking-garmin)). The same rules as above apply, with these specifics:

1. **Stop both services first** (`docker compose down`). Migration 003 rebuilds
   `strength_sessions`; an old **weight** image still running against the rebuilt table
   answers every strength-activity route with a `500`, so a rolling restart is not safe.
2. The new image takes `fitness.pre-003-strength-sessions.db` (next to `fitness.db`, integrity
   checked) before 003 runs. It is taken *after* 001/002, so on a database that skipped
   several releases you get both snapshot files, from different points — and the volume
   needs room for two extra full copies in that one boot, not one. The snapshot is only
   taken when `strength_sessions` still has the column 003 removes, which is every database
   that has the table at all; one that predates the table (older than the Cadence
   write-back release) gets the `003`/`004` markers with no pre-003 snapshot — see step 5.
3. **Your existing Garmin login is adopted once, automatically.** On the first boot, if
   `/app/data/.garth` still holds the old flat token store and `GARMIN_EMAIL` is set, the store
   is verified against Garmin, moved to `/app/data/.garth/person-<id>/generation-1/`, and
   published as the primary person's link. This happens exactly once and is recorded in the
   database: unlinking later, or restoring an old `.garth` backup, never re-adopts it. If
   `GARMIN_EMAIL` is unset or the store no longer resumes, nothing is adopted and the primary
   person starts unlinked — link from the browser. Only the primary person is ever adopted. A
   *transient* verification failure (Garmin unreachable, rate-limited, and so on) leaves the
   flat store exactly where it was and is retried only at the next boot — adoption is not
   retried while the container keeps running, so restart it if you expect adoption and the
   primary comes up unlinked.
   On the one boot where adoption actually runs (`GARMIN_EMAIL` is set, the marker is not yet
   recorded, an adoptable primary person exists, and either the flat store is present or an
   interrupted earlier adoption left it already moved under `generation-1`), it holds the
   legacy-store lock and the primary person's lock while it waits for a Garmin call permit
   (at most three call intervals, so 6 s with the default `GARMIN_MIN_CALL_INTERVAL_SECONDS`
   and 180 s at the clamp) and resumes the token store; that resume is bounded only by the
   Garmin SDK's own per-request timeouts (about 394 s for the login alone, per the header
   comment in `vitalforge_weight/garmin_claim.py`, plus the permit wait; long enough that
   Docker may report the other service unhealthy while it waits). The other service's startup waits on the
   legacy-store lock, with no timeout of its own, until adoption finishes.
4. **`GARMIN_PASSWORD` is no longer read.** A token Garmin later rejects is not re-logged-in
   from `.env`; the person's status shows `auth_failed` and the fix is the `relink` route.
   Remove `GARMIN_PASSWORD` from `.env`; `GARMIN_EMAIL` can go once step 3 has happened.
5. **Rollback**: stop both services and restore `fitness.pre-003-strength-sessions.db` over
   `fitness.db` (removing `-wal`/`-shm` sidecars), then redeploy the previous images. Do not
   simply redeploy the old images against the migrated file: they refuse to boot on the
   unknown `003`/`004` markers, on purpose. The `garmin_*` tables themselves are additive and
   would have been ignored — the markers are what make the snapshot necessary. If there is
   no pre-003 snapshot (step 2), restore `fitness.pre-001-person-id.db` if this same boot
   wrote one, otherwise a volume-level backup taken before the upgrade. Rolling back also
   strands the moved token directory: the previous image expects the flat store and
   recreates it by logging in from `GARMIN_EMAIL`/`GARMIN_PASSWORD`, so put both back in
   `.env` before rolling back.

### Token-root and `DB_PATH` checks (no migration)

Startup now checks `GARTH_TOKEN_DIR` and `DB_PATH` (see [Storage paths](#storage-paths)). There
is no schema change and no snapshot, but an existing `.env` that sets either variable can behave
differently. Check it before `docker compose up`:

- **A `DB_PATH` starting with `~` no longer starts.** It used to be taken literally: the database
  was created in a directory named `~` under the working directory (`/app` in the images),
  inside each container's own writable layer and outside the data volume. Each service has its
  own copy, and it exists only inside the running container: it is lost when `docker compose up`
  recreates it. Run `docker compose stop` first (the database is in WAL mode, so a copy taken
  while the services are writing can be inconsistent; `stop` keeps the containers, so `cp` still
  works), then copy it out of both containers (for example `docker compose cp
  vitalforge-weight:'/app/~/fitness.db' .`, then the same for `vitalforge-dashboard`; use your
  own file name, and take any `-wal` and `-shm` files next to it). Neither copy is complete: the
  weight service's holds the weigh-ins, the dashboard's the synced metrics and FIT imports, and
  merging them is manual. Put the one you keep into the data volume before upgrading. Then write
  `DB_PATH` out in full, or remove it.
- **An empty `GARTH_TOKEN_DIR=` now means the default.** It used to resolve to the working
  directory (a whitespace-only value, to a directory named by that whitespace under it). Every
  person linked while it was blank kept their tokens in that directory, not on the volume; after
  the upgrade they report `auth_failed` and need a `relink`. Outside Docker, the default
  `/app/data/.garth` usually cannot be created, so set `GARTH_TOKEN_DIR` to a usable directory
  before relinking, and delete the old `person-*` and `.person-*` entries from the working
  directory: they are live Garmin session tokens.
- **`GARTH_TOKEN_DIR` set to `/`, the home directory or the working directory now disables
  Garmin** (the `GARTH_TOKEN_DIR is unusable` line at startup, see above) instead of trying to
  use that directory as the token root. People linked under such a root need a `relink` once
  the variable points somewhere usable.

## Nginx (optional)

Copy `nginx/nginx.conf` to your nginx configuration and update the `server_name` values:

```
server_name weight.yourdomain.com;
server_name dashboard.yourdomain.com;
```

The nav bar in each service automatically detects whether you're behind nginx (subdomain routing) or using direct ports.

`POST /auth/login` is rate limited per client IP (10 requests/minute, burst 5, then HTTP 429). Behind a front proxy or CDN you must configure nginx `real_ip` (`set_real_ip_from` plus `real_ip_header`), or every user shares one bucket. Ports 8085/8086 are published on all interfaces (the prod topology serves them over plain HTTP on the LAN/tailnet) and bypass this limit, so firewall them to trusted hosts when nginx fronts the apps.

Login backoff keys failures per client source taken from `X-Real-IP`, honoured only from trusted peers: loopback and the container's default gateway (detected from `/proc/net/route` at startup; if undetectable only loopback is trusted). With nginx on the host, Docker port publishing makes the container see the bridge gateway (e.g. `172.18.0.1`) as the peer. Set `VITALFORGE_TRUSTED_PROXIES` (comma-separated CIDRs, e.g. `127.0.0.1/32,172.18.0.1/32`) to override the detection exactly; an invalid value aborts startup with an error naming the variable. LAN (RFC1918/ULA) hosts are NOT trusted: a LAN host hitting the published ports directly is keyed on its own address and its `X-Real-IP` is ignored, so the per-source cap on the per-account lane holds per host. A trusted hop with a missing or invalid `X-Real-IP` is keyed on the peer itself (shared by all such requests; only the per-account and global lanes bound it). The compose files publish the ports IPv4-only (`0.0.0.0:8085:8085`, `0.0.0.0:8086:8086`) on purpose: docker-proxy presents IPv6 clients as the Docker gateway, which the default trust would honour, so if you change the publish binding (e.g. to `8085:8085` or `[::]:`) or enable IPv6 on the compose network, reassess `VITALFORGE_TRUSTED_PROXIES` (restrict it to `127.0.0.1/32,::1/128`, or the exact proxy address). On bare metal or with `network_mode: host` the detected default gateway is your LAN router, so set `VITALFORGE_TRUSTED_PROXIES=127.0.0.1/32,::1/128`. Residual risk: anything that reaches the app as the trusted gateway address (other processes on the Docker host via docker-proxy, or any client if the ports are exposed over IPv6) can choose its source key, and one host can drain the global lane, delaying new-device logins (never device-cookie holders). Firewall the published ports to trusted hosts. Clients sharing one IP (NAT, office) share one nginx limit bucket and one backoff source key, and an IPv6 /64 host can drain the single global lane; nginx keys on the full /128. Rootless podman and rootless Docker (builtin port driver) lose the client source address, so every client shares one lane-A key; this fails closed. Very old engines may open a dual-stack docker-proxy socket: check with `ss -ltnp | grep 808[56]`. Usernames are normalized case-insensitively (`Bob` and `bob` share lanes). A malformed `VITALFORGE_TRUSTED_PROXIES` aborts startup.

The config sends a `Content-Security-Policy-Report-Only` header (no `'unsafe-inline'`, no nonces). It blocks nothing; violations appear in the browser console. Switch it to `Content-Security-Policy` only after a clean week. The header is set inside each `server` block; if you add `add_header` (e.g. certbot `--hsts`) to a `location`, repeat the CSP line there or nginx drops it for that location. The same applies upward: since each `server` block declares `add_header`, any `add_header` at `http` level (HSTS, X-Frame-Options, etc.) is no longer inherited by these server blocks and must be repeated in each one.

For SSL, add Let's Encrypt with certbot:

```bash
sudo certbot --nginx -d weight.yourdomain.com -d dashboard.yourdomain.com
```

## PWA Installation

Both services are installable as Progressive Web Apps:

- **Desktop**: Visit `http://localhost:8085` in Chrome, click the install icon in the address bar
- **Android (local)**: Connect phone via USB, use Chrome DevTools port forwarding, visit `localhost:8085` on phone
- **Android (production)**: Visit `https://weight.yourdomain.com`, tap "Add to Home Screen"
- **Quick access**: Use ngrok (`ngrok http 8085`) for a temporary HTTPS URL to install from

## Tasker Integration (Android)

Log weight from your Android phone using Tasker without opening the browser.

### Quick weight-log task

1. **Create a new Task** in Tasker
2. Add action: **Input > Input Dialog**
   - Title: `Weight`
   - Input Type: `Decimal`
3. Add action: **Net > HTTP Request**
   - Method: `POST`
   - URL: `https://weight.yourdomain.com/p/YOUR_SLUG/api/weight`
   - Headers: `Content-Type: application/json`
   - Body: `{"weight": %input, "unit": "lbs"}`
   - If using auth, add header: `Authorization: Bearer YOUR_API_TOKEN`
4. Add action: **Alert > Flash**
   - Text: `Weight logged: %input lbs`

### Home screen widget

1. Go to Tasker > Tasks > long-press your weight task
2. Select "Add Shortcut to Home"
3. One tap to log weight from your home screen

### Auth with Tasker

Tasker is an unattended client, so use bearer-token auth rather than a browser session cookie:

1. Sign in as the account Tasker should use and create a named token at `/auth/account`
2. Add as header in HTTP Request: `Authorization: Bearer YOUR_API_TOKEN`
3. The token has no expiry — revoke it from `/auth/account` when it is no longer needed

## NFC Tag Integration

Pair an NFC tag with your scale for a tap-to-log workflow:

1. **Get an NFC tag** — NTAG213 stickers work well, attach one to or near your scale
2. **Install Tasker + AutoNFC plugin** (or use Tasker's built-in NFC support)
3. **Write the tag** — Use any NFC writer app to write a unique identifier
4. **Create a Tasker Profile:**
   - Trigger: **Event > Net > NFC Tag** (select your tag)
   - Link to the weight-logging task above
5. **Workflow:** Step on scale, read weight, tap phone to NFC tag, enter weight, done

### Alternative: NFC Tools app

If you don't use Tasker, the free "NFC Tools" app can open a URL on tap:

1. Write a URL record to the tag: `https://weight.yourdomain.com`
2. Tapping the tag opens the weight PWA directly

## API Reference

Person-scoped routes live under `/p/{slug}/` (`{slug}` is the person's slug; the caller needs
a grant on that person, see [People and access](#people-and-access)). `/health`, `/auth/*`
and `/api/persons*` are global. [Authentication](#authentication) and
[People and access](#people-and-access) cover `/auth/account`, `/auth/admin/users` and
`/auth/admin/persons`; the `/api/persons*` routes (`shared/persons_admin.py`) are not
documented in this README. The Garmin
link routes are listed under [Linking Garmin](#linking-garmin).

### Weight Service (port 8085)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Health check |
| `GET` | `/` | Redirects to the caller's own person page |
| `GET` | `/p/{slug}/` | Weight entry UI |
| `POST` | `/p/{slug}/api/weight` | Log weight and optional body composition (see below) |
| `GET` | `/p/{slug}/api/weight/recent` | Last 10 weigh-ins |
| `GET` | `/p/{slug}/api/weight/trend` | Last 30 days for trend chart |
| `DELETE` | `/p/{slug}/api/weight/{id}` | Delete a weigh-in |
| `POST` | `/p/{slug}/api/activity` | Store a completed strength session (`202`) |
| `GET` | `/p/{slug}/api/activity/{session_id}` | One stored strength session by its client-generated id |
| `GET` | `/p/{slug}/api/strength-sessions` | Stored strength sessions, newest first |

**Body composition.** All composition fields are optional and independent of each other:

```json
{
  "weight": 185.4,
  "unit": "lbs",
  "body_fat_pct": 19.9,
  "body_water_pct": 54.4,
  "muscle_pct": 40.7,
  "bone_mass_kg": 3.72,
  "source": "pwa"
}
```

| Field | Required | Range | Notes |
|---|---|---|---|
| `weight` | Yes | 2–500 kg after unit conversion | |
| `unit` | No | `lbs` or `kg` | defaults to `lbs` |
| `body_fat_pct` | No | 3–75 | |
| `body_water_pct` | No | 30–80 | |
| `muscle_pct` | No | 10–90 | converted to a mass before being pushed to Garmin |
| `bone_mass_kg` | No | 0.5–10 | |
| `source` | No | `pwa`, `bascule`, `bridge`, or `tasker` | free-text tag, not tied to a specific credential |

Every field pushed to Garmin is best-effort — the local write always succeeds
independently of Garmin's response. `synced_to_garmin` reports whether the Garmin push
worked; `garmin_error` is present when it didn't.

**Deduplication.** A POST within 60 seconds and 50g of an existing entry is treated as
the same weigh-in rather than a new one:

- No new data (including `source`) → the existing row is returned unchanged
  (`"deduplicated": true`).
- New composition fields or `source` the existing row doesn't have yet → those fields
  are added to the existing row and (for composition fields) re-pushed to Garmin
  (`"deduplicated": true, "enriched": true`).
- A field present on both sides with a different value (composition fields or `source`)
  → the original value is kept, and the response returns both `"conflict": true` and
  `"conflict_fields"` (an array naming every field that conflicted, e.g.
  `["body_fat_pct", "source"]`) so a client doesn't need server-log access to see what
  was rejected.

### Dashboard Service (port 8086)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Health check |
| `GET` | `/` | Redirects to the caller's own person dashboard |
| `GET` | `/p/{slug}/` | Dashboard UI |
| `POST` | `/p/{slug}/api/sync?days=7` | Trigger manual Garmin sync; `200 {"status": "link_required", "store_only": true, "message": ...}` when the person has no Garmin link (nothing is started) |
| `GET` | `/p/{slug}/api/sync/status` | Last sync time and status |
| `GET` | `/p/{slug}/api/metrics/{name}?days=30` | Time series data with 7-day moving average |
| `GET` | `/p/{slug}/api/recommendations` | AI-powered health recommendations |
| `GET` | `/p/{slug}/api/recommendations/rules-only` | Rules engine output without LLM |
| `GET` | `/p/{slug}/api/correlations?metrics=a,b,c&days=30&lag=0&min_pairs=5` | Ad-hoc cross-metric correlation matrix |
| `GET` | `/p/{slug}/api/export?metric=all\|{name}&days=30&format=csv\|json` | Download metric data as a CSV or JSON file |
| `GET` | `/p/{slug}/api/export/package?days=30` | Download an AI-ready JSON package with metric definitions, stored units, source limitations, and data-quality metadata |
| `GET` | `/p/{slug}/api/data-quality?days=30` | Per-metric observation dates and calendar-day coverage, plus the profile's latest sync attempt |
| `GET` | `/p/{slug}/api/comparisons?days=30` | Equal-period comparisons, descriptive historical ranges, and evidence for existing readiness/anomaly rules; accepts 7, 30, or 90 days |
| `GET` | `/p/{slug}/api/weekly-review` | On-demand rules-only weekly review: changes between the last two 7-day periods, existing rule findings with supporting dates, data coverage, your account's goals, and one fixed-template follow-up; never reads context notes |
| `GET` | `/p/{slug}/report?days=30&include_identity=false&include_context=false` | Printable, server-rendered clinician report (print / Save as PDF; `days` is 7, 30, or 90): units, coverage, period comparisons, sparklines, rule findings, no goals, never public. The profile name and your notes/tags appear only when explicitly requested |
| `GET` | `/p/{slug}/api/context?days=30` | Logged notes/tags for the selected period, tag suggestions, saved routine plan, and editing capability |
| `GET` / `PUT` / `DELETE` | `/p/{slug}/api/context/days/{date}` | Read, replace, or delete a daily context entry (`YYYY-MM-DD`) |
| `GET` / `PUT` / `DELETE` | `/p/{slug}/api/context/experiment` | Read, replace, or remove the profile's one saved routine experiment |
| `GET` | `/p/{slug}/api/context/associations?days=30` | Descriptive same-date associations for the saved experiment; accepts 7, 30, or 90 days |
| `GET` | `/p/{slug}/api/readiness` | Composite readiness/recovery score (0-100) |
| `POST` / `GET` | `/p/{slug}/api/goals` | Create / list the caller's goals |
| `GET` / `PATCH` | `/p/{slug}/api/goals/{id}` | Read / update one goal |
| `DELETE` | `/api/goals/{id}` | Delete a goal. Account-scoped, not person-scoped, so it is the one goals route outside `/p/{slug}/` |

Cookie-session writes (`POST`/`PATCH`/`DELETE`) must send `X-VitalForge-Write: goals` and are refused when `Sec-Fetch-Site: cross-site` (CSRF guard). Bearer-token clients are exempt.
| `POST` | `/p/{slug}/api/import/activity` | Import a local FIT activity file |
| `GET` | `/p/{slug}/api/activities` | Imported FIT activities |
| `GET` | `/p/{slug}/api/activities/{id}` | One imported activity |

Available metrics: `sleep_duration`, `sleep_score`, `resting_hr`, `hrv`, `body_battery`, `body_battery_low`, `stress`, `vo2max`, `weight`, `body_fat`, `body_water`, `bone_mass`, `muscle_mass`, `training_load`, `steps`, `active_calories`

**Exporting for AI.** The dashboard offers an AI-ready JSON download for its selected
7/30/90-day range, alongside the original raw JSON download. You choose whether to upload
the file to ChatGPT, Claude, or another service; downloading it makes no AI or Garmin
request. The versioned package includes all available metric series, their definitions
and units, and the same quality information shown in the dashboard. It excludes profile
and account identifiers, credentials, and free-form sync errors. Both new endpoints
require view access to the selected profile, accept `days=1..365`, and return
`Cache-Control: no-store, private`.

The new package and quality report use exactly N calendar dates, from UTC today minus
N−1 days through today, inclusive, and exclude future or invalid dates. Stored dates
remain Garmin source calendar dates with unknown source timezone; they are not converted
to UTC observations. The legacy CSV/JSON endpoint keeps its existing window semantics
for compatibility. Coverage counts dates with a finite numeric value, including zero;
missing records are never filled with zero. Today may be incomplete. Weight and other
event/snapshot metrics do not imply a daily measurement schedule. Daily metrics are
marked stale after more than three calendar days, a display rule rather than a medical
threshold. A sync timestamp records the latest attempt, not necessarily a success, and
the stored sync result cannot identify which individual metrics failed.

The [health dashboard roadmap](docs/roadmaps/2026-10-25-health-dashboard.md) describes
the staged follow-up work, including comparisons, context notes, reports, and an
optional read-only AI connector.

**Context notes, tags, and routines.** The expandable context section stores one note
and up to 12 custom tags per chosen calendar date. People with view access to that
profile can read its entries; manage access is required to change them. A saved day
with an empty note and no tags is still explicitly logged. Deleting that day makes
it unlogged again. Unlogged dates are unknown, not evidence that a routine was absent.
Context markers and tooltip summaries annotate existing charts without adding metric
observations; the date list also includes logged days with no measurement.

One saved experiment identifies a user-chosen routine tag, daily metric, and date
window. Saving or replacing a plan does not log adherence. Its analysis intersects the
plan and selected period, pairing a metric with context on the same recorded date.
Only explicitly logged tagged days and explicitly logged days without that tag enter
the groups. At least three paired observations per group are needed to display a
difference. Counts, dates, missing logging/readings, co-occurring tags, and historical
observations remain visible. Differences describe an association; self-selection,
time trends, other routines, and unknown source timezones limit interpretation.

Notes, tags, and routine labels stay out of downloads by default and are never fed
automatically into recommendations. The AI-ready export's unchecked **Include context**
option adds selected-period entries and relevant saved-plan metadata through
`include_context=true`. User-entered text can identify people; review it before sharing.
The opt-in package reads context and metrics in the same SQLite snapshot. Raw JSON/CSV
exports are unchanged. Entries are retained when a profile is archived, consistently
with its health history, and its normal routes become inaccessible.

New context mutations require `X-VitalForge-Write: context`; PUT bodies also require
`Content-Type: application/json`. The fixed header protects browser writes through
the existing disabled-CORS policy. Request bodies are limited to 32 KiB; notes to
1,000 characters, tags to 40 characters each, experiment titles to 100 characters,
and experiment windows to 365 inclusive dates. Private text is omitted from validation
errors and application logs. Context endpoints use private/no-store response headers.

Storage uses standalone additive tables initialized transactionally by both services.
There is no change to an existing migration marker or metric-table shape. The previous
image can still initialize the upgraded database and ignores the new tables; rolling
back images retains context for a subsequent upgrade. Take the usual predeployment
backup before upgrading.

**Personal comparisons.** The dashboard compares the selected 7/30/90-day period with
the equally long, immediately preceding period. Both periods use exact inclusive UTC
date boundaries and one sanitized local database snapshot. Source calendar dates retain
their unknown timezone. Daily comparisons require observations on at least half the
dates, rounded up, and at least three observations in each period. Sparse or stale
inputs show their counts and observed means without a change interpretation. A zero
previous mean leaves percentage change undefined; missing readings stay missing.
Event/snapshot metrics show recorded counts and means without implying independent
measurements or a daily measurement schedule.

Sleep duration/score, HRV, resting heart rate, and stress charts can show the previous
period's mean plus or minus one sample standard deviation. This shaded historical
spread is descriptive, not a medical normal range or a confidence interval. Readiness
keeps the existing HRV/resting-HR/sleep-score formula and explains missing or stale
inputs. Notable-change evidence names the actual dates and sample counts behind the
existing anomaly rule: latest three observations versus the preceding up to 21
observations. A constant baseline is explicitly identified as an assigned rule flag
rather than an estimated z-score. Findings and readiness use the last 30 calendar
dates independently of the comparison range; today's data may be incomplete.

`weight`, `bone_mass`, and `muscle_mass` are in **grams** (matching the `_kg`-suffixed
request fields' storage convention, confirmed against a real Garmin read-back — see
`docs/prp/00-design.md` §3.5/§4.3 and `docs/prp/03-live-validation.md`); `body_fat` and
`body_water` are plain percentages, same as the request fields they come from.

**Correlations.** `/p/{slug}/api/correlations` returns a row-major NxN Pearson correlation matrix
(`cells[i][j] = {"r": float|null, "n": int}`) across any subset of the metrics above —
`weight_log` (the raw, timestamp-keyed weigh-in log) is deliberately not queryable here since
every other metric is date-keyed and the alignment is a plain date inner-join. `lag` shifts
each row metric forward `lag` calendar days before joining against each column metric, so a
positive lag tests whether a change in the row metric predicts the column metric `lag` days
later — this makes the matrix asymmetric by design when `lag != 0`. `r` is `null` (never
`NaN`) whenever fewer than `min_pairs` aligned points exist or either series has zero
variance; `n` always reports the actual aligned pair count regardless. The dashboard UI's
Correlations section renders this as a heatmap with a click-to-drill-down scatter plot.

## License

MIT

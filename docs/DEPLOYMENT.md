# CineMatchd V1: Render + Neon + Cloudflare R2

Repository preparation only: no cloud resources have been created and nothing
has been deployed. Use a private R2 bucket containing only trusted CineMatchd
artifacts. Pickle/joblib files execute Python when loaded; checksums do not make
untrusted artifacts safe.

## Before starting

- Commit the deployment changes and all existing migrations. Do not run
  `makemigrations` in production.
- Personal CSVs under `Data/test_users/` have been removed from the Git index
  while retaining the local copies. **They may still exist in Git history.**
  Keep the GitHub repository private until you have reviewed and removed private
  history (or created a clean repository). This task did not rewrite history.
- Install the runtime dependencies using Python 3.12. `.python-version` selects
  the latest available 3.12 patch on Render; the local verification used 3.12.10.
  Do not refit or upgrade serialized ML artifacts during deployment.
- Allow enough startup time for Neon wake-up, migrations, and the initial R2
  download. Large synchronous imports can exceed the 120-second worker timeout.

## Manual deployment, in order

### A. Create Neon PostgreSQL

Create a Neon project, branch, database, and application role. Choose a region
near the intended Render region. Use this new database, never the existing local
development database. The application role needs permission to apply migrations.
No Render PostgreSQL resource is needed.

### B. Copy Neon DATABASE_URL

In Neon's Connect dialog copy the PostgreSQL connection string for that database.
Keep the supplied `sslmode=require` and any `channel_binding` parameter. Store
the value privately as `DATABASE_URL`. The application supports a direct or
pooled connection: persistent connections/server-side cursors are disabled for
URL connections, and the catalog lock is transaction-scoped.

### C. Create a Cloudflare R2 bucket

Create a private bucket dedicated to this deployment. Keep public bucket access
disabled. Do not configure a lifecycle rule that deletes `catalog_snapshots/`,
and do not manually replace CURRENT or overwrite published snapshot objects.

### D. Create R2 API credentials

Create an R2 API token with **Object Read & Write**, scoped to this bucket.
Save its Access Key ID, Secret Access Key, bucket name, and S3 API HTTPS endpoint
as `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`, and
`R2_ENDPOINT_URL`. Use the S3 credentials, not a Cloudflare dashboard bearer token.
See [Cloudflare's S3 setup](https://developers.cloudflare.com/r2/get-started/s3/).

### E. Upload/bootstrap initial CineMatchd artifacts to R2

On Windows, from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Keep local `.env` configured with `DEBUG=True` and
`ARTIFACT_STORAGE_BACKEND=local`. Add the four R2 variables privately to `.env`.
The upload command deliberately loads the local artifacts even when the configured
backend is R2. Run:

```powershell
python manage.py upload_artifacts_to_r2 --dry-run
python manage.py upload_artifacts_to_r2
```

The dry run reads and validates local files only; it makes no DB/R2 connection.
The real command refuses a bucket with an existing CURRENT. It validates the
current local snapshot (or legacy files if there is no local CURRENT), packages
the frozen vectorizer and feature names, verifies all uploads, then creates
CURRENT conditionally. It never uploads `.env` or CSV exports. After a failed
initial upload without CURRENT, retry; orphaned incomplete directories are inert.
Do not use this initial-upload command to replace a running production catalog.

### F. Connect the GitHub repository to Render

Create a **Web Service**, connect the intended repository and branch, select
**Python 3** and the **Free** instance. Keep root directory at the repository root.
Complete G–J before clicking the final deploy/create button. You can use a private
GitHub repository. No Blueprint or Render database resource is required.

### G. Configure the Render build command

```bash
bash build.sh
```

This installs `requirements.txt` and runs `collectstatic --noinput`. It does not
connect to PostgreSQL, R2, or TMDB. Environment configuration must still be valid.
The scripts use fail-fast shell options and Git enforces LF line endings.

### H. Configure the Render start command

```bash
bash start.sh
```

This runs, in sequence:

```bash
python manage.py migrate --noinput
python manage.py bootstrap_production
gunicorn config.wsgi:application --bind "0.0.0.0:${PORT}" --workers 1 --threads 1 --timeout 120
```

The script also sets numerical-library thread counts to one and sends access/error
logs to stdout/stderr, omitting query strings. Gunicorn uses WSGI and no preload;
each worker validates/warm-loads its catalog at startup. Render supplies PORT.
Free services cannot rely on a paid release/pre-deploy shell, so initialization
runs in the start script. Use one instance/worker for V1.

### I. Configure the health check

Set Health Check Path to `/health/`. It returns `{"status":"ok"}` without touching
the DB, artifacts, or TMDB. The endpoint is exempt from Django's HTTP→HTTPS redirect
for internal health probes. It indicates the web process is alive, not cloud
dependency availability. Bootstrap must succeed before the worker starts serving.

### J. Add all required environment variables

Use Render's Environment panel; never put secret values in Git or shell commands
that are saved in history.

| Variable | Production value/instructions |
| --- | --- |
| `DEBUG` | `False` |
| `SECRET_KEY` | Fresh cryptographically random value, at least 50 characters; Render's generator is suitable |
| `ALLOWED_HOSTS` | Actual assigned Render hostname, without scheme; comma-separated for multiple hosts |
| `CSRF_TRUSTED_ORIGINS` | `https://` plus the actual hostname; comma-separated origins |
| `DATABASE_URL` | Neon connection URL from B, including SSL options |
| `ARTIFACT_STORAGE_BACKEND` | `r2` |
| `R2_ENDPOINT_URL` | Private account's R2 S3 API HTTPS endpoint |
| `R2_ACCESS_KEY_ID` | Bucket-scoped S3 access key |
| `R2_SECRET_ACCESS_KEY` | Corresponding secret key |
| `R2_BUCKET_NAME` | Bucket from C |
| `TMDB_API_READ_TOKEN` | TMDB API read access token |
| `TRUST_PROXY_HEADERS` | `True` on Render only |

Optional: `ARTIFACT_CACHE_DIR` selects a parent directory for disposable process
caches. The default uses the operating system temporary directory. Do not set
`PORT` yourself. `TMDB_API_KEY` or the existing `TMDB_TOKEN` alias also work.
Production HTTPS redirect and secure session/CSRF cookies default on. Keep them on.
`SECURE_SSL_REDIRECT` can be explicitly changed for controlled local diagnostics.
`CINEMATCHD_LOAD_DOTENV=False` prevents local `.env` loading in isolated verification.

Generate a key locally if needed with `python -c "import secrets;
print(secrets.token_urlsafe(64))"`, then paste it privately into Render. Do not
record the generated output in documentation or source control.

### K. Deploy

Deploy manually. Watch build/start logs. Expect static collection, migrations,
`Catalog verified: ... movies`, and one Gunicorn worker. Open `/health/`, signup,
and login over HTTPS. A missing CURRENT, invalid artifact, or populated but
misaligned Movie table must fail startup. Do not bypass bootstrap to get online.

### L. Create the production superuser safely

Render Free has no dashboard/SSH shell or one-off jobs
([free-service limits](https://render.com/docs/free)). Run the interactive Django
command from your trusted local checkout against Neon. In a **new PowerShell
session**, activate `.venv`, then enter the URL with a hidden prompt:

```powershell
$neonUrl = Read-Host 'Paste the Neon DATABASE_URL' -AsSecureString
$env:DATABASE_URL = [System.Net.NetworkCredential]::new('', $neonUrl).Password
$env:CINEMATCHD_LOAD_DOTENV = 'False'
$env:DEBUG = 'True'
$env:ARTIFACT_STORAGE_BACKEND = 'local'
python manage.py createsuperuser
Remove-Item Env:DATABASE_URL
Remove-Variable neonUrl
```

`DEBUG=True` here only affects this local CLI process; Render remains DEBUG=False.
`createsuperuser` does not load artifacts or need R2/TMDB. Enter the username,
email and password interactively. Close that PowerShell session afterward. Never
set a permanent `DJANGO_SUPERUSER_PASSWORD` or add credentials to the start script.

### M. Test fresh-user signup/import

Create an ordinary account. Confirm onboarding requests exactly `ratings.csv`,
`watched.csv`, and `watchlist.csv`. Upload a small genuine export containing a
rating above 4.0 so the existing positive-preference engine can produce results.
Confirm import completion and the user profile. Raw files must disappear after
processing; there is no persistent media upload directory.

### N. Test Top 10

Open Top 10. Verify movies, poster/placeholder rendering, relative match scores,
and that watched movies are excluded. Check favicon, CineMatchd branding, footer,
TMDB/Letterboxd logos, CSS and JavaScript. Check `/admin/` static files as well.

### O. Test More Like This

Type at least two characters in seed search, select the correct title/year, and
request recommendations. Verify posters and match scores. The engine still uses
the contextual matrix for both the seed and user preference, with 80/20 weights.

### P. Test dynamic catalog expansion

Import a small export containing a real TMDB movie absent from the catalog.
Confirm the completed ImportJob has an expanded count, the movie appears in
search, and it can seed More Like This. In R2 verify CURRENT changed and the new
snapshot directory contains all six files listed below. Note the new movie's
`catalog_index` in Django Admin. Never edit that index manually.

### Q. Restart/redeploy Render

Use Render's restart or manual deploy action. This deliberately discards any
runtime cache. Watch CURRENT download and successful catalog validation again.

### R. Verify persistence

Find the expanded movie again. Confirm its `catalog_index` is unchanged, your
imported history is intact, and both recommendation modes still work. R2 must
still hold the expanded snapshot and Neon its Movie/UserMovie records.

## Storage and consistency contract

### Poster source of truth and staged repair

PostgreSQL `Movie.poster_path` supplies posters for all three presentation routes.
Ranking continues to use the unchanged artifact matrices. Deploying code or
running `sync_catalog` does not enrich existing blank posters: sync only appends
missing catalog rows, preserving database enrichment.

Trace (verified from the latest development base, `fix/auth-abuse-protection`):

- `/recommendations/movie-search/` -> `movie_autocomplete` -> `search_catalog`
  -> `Movie.objects.filter(title__icontains=...)` -> `Movie.get_poster_url(w92)`
  -> JSON `poster_url` -> `static/js/cinematchd.js` `posterElement`
  -> `image.src = movie.poster_url || placeholderUrl`.
- `/recommendations/top-10/` -> `get_top_recommendations` -> metadata ranking
  -> `_recommendation_items` -> one `Movie` query keyed by `catalog_index`
  -> current database poster at `w185` -> `recommendation_list.html` image `src`.
- `/recommendations/more-like-this/` -> `get_more_like_this` -> contextual
  ranking (same 80/20 weights) -> the same database hydration and template.
  The selected seed is also fetched directly from `Movie`.

`movies.presentation.movie_poster_url` remains the sole URL constructor; the
model property retains `w342`. Empty/invalid paths return an empty URL and the
UI uses its existing placeholder, including the image-error fallback. Search
selects only the small display-field projection. Responses have `no-store`
headers so a later request observes persisted repairs rather than a cached
response. The browser must request search again (retype or refresh).

Earlier code already read database posters, including on `main`; stale artifact
poster values did not override them. Missing database metadata therefore needs
an explicit repair, not another URL helper change. The isolated tests deliberately
leave stale artifact posters untouched while changing and repairing database
posters. This diagnosis does not establish which commit is deployed or whether
a production backfill previously ran; inspect the deployed environment below.

The centralized `repair_movie_poster` reuses a valid stored poster; otherwise it
fetches details by existing TMDB ID. Only absent IDs trigger normalized title/year
search, requiring one exact match. It verifies the returned ID and rejects ties
and IDs already assigned to another catalog row. It saves only `tmdb_id`,
`poster_path` and `updated_at`, with a concurrency guard. It never loads or writes
ML artifacts. Unknown identities, API failures and genuinely absent posters stay
unresolved, and processing continues. Rendering never retries them; a later
explicit backfill can retry after upstream metadata or connectivity changes.
No new schema or recurring repair job is required.

`backfill_posters` now filters absent posters in SQL before applying `--limit`,
including blank/space-only paths and legacy `None`, `null`, `nan` strings.
`--only-missing` remains accepted for compatibility. To investigate malformed
nonempty paths, explicitly use `--include-invalid` (which scans the selected
metadata projection). Repaired rows disappear from subsequent default runs.
The command reports scanned/attempted/repaired/from-ID/resolved-ID/unresolved/error
counts; dry runs fetch real TMDB metadata without writing database fields.

Dynamic expansion already carries TMDB's `tmdb_id` and `poster_path` through the
new artifact row into `append_missing_movies` and PostgreSQL before import
completion. A real ZIP-import regression verifies its first search has the poster
without backfill. `sync_catalog` validates existing identities and only inserts
the missing suffix; it cannot overwrite a repaired poster or enriched TMDB ID
with empty artifact values.

Run the following **in the deployed application environment configured for the
intended Neon database**, after this code is available. Do not put credentials
in command text. Coding verification uses isolated databases; the operator runs
the production repair deliberately. Neither inspection command contacts TMDB or
loads R2 artifacts.

```text
# A. Read-only totals, missing count, and first 20 missing movies.
# Each row contains catalog_index, title, year, tmdb_id and poster_path.
python manage.py inspect_posters

# Read-only diagnosis of the two examples, even if already repaired.
python manage.py inspect_posters --catalog-index 167
python manage.py inspect_posters --catalog-index 235

# B. Preview Fellowship only (TMDB reads, no database writes).
python manage.py backfill_posters --catalog-index 167 --dry-run

# C. Repair Fellowship only.
python manage.py backfill_posters --catalog-index 167

# D. Verify the persisted PostgreSQL value.
python manage.py inspect_posters --catalog-index 167
```

E. Refresh More Like This, type `Lord of the Rings`, inspect the real
`/recommendations/movie-search/?q=Lord%20of%20the%20Rings` response and confirm
Fellowship's URL ends with the stored path. Confirm the visible image loads.
Top 10 and More Like This show that same stored path at `w185` whenever the movie
is returned by ranking. Do not change ranking to force a production example.

```text
# F. Preview the first 20 still-missing movies.
python manage.py backfill_posters --limit 20 --dry-run

# G. Repair the full missing set, with the default inter-movie delay/backoff.
python manage.py backfill_posters

# H. Count remaining missing metadata and inspect both examples again.
python manage.py inspect_posters
python manage.py inspect_posters --catalog-index 167 235
```

None of these poster commands reorder/allocate `catalog_index`, duplicate movies,
refit TF-IDF, publish R2 snapshots or change scores. Legitimate placeholders can
remain for missing TMDB artwork, ambiguous or unavailable identities, API errors,
malformed stored paths awaiting explicit repair, or browser/CDN image failures.

Verification on 2026-09-29:

- Base: `origin/fix/auth-abuse-protection` at `39741b8`, after fetching origin.
  It includes ZIP import, optimized import, prior posters, expansion and abuse
  protection. Work is isolated on `fix/poster-source-of-truth`; main's existing
  uncommitted changes are preserved.
- Focused tests on a disposable localhost PostgreSQL 18 cluster: **78 passed,
  3 subtests passed**. Tests exercise real endpoints, adapters, ranking and
  templates, with controlled artifact/TMDB inputs. The additional title/year
  precedence assertion also passes on PostgreSQL. Database titles/years now
  take precedence after ranking, as posters already did.
- Full suite using isolated default test settings: **227 passed, 7 subtests
  passed**. `manage.py check`, `makemigrations --check --dry-run`, JavaScript
  syntax and `git diff --check` pass. No migration or JavaScript change is needed.
- Ten populated autocomplete requests on localhost PostgreSQL: **0 TMDB calls**,
  one movie query per request, median **14.40 ms**, maximum **169.35 ms** in the
  final run alongside the full test suite. This measures Django's authenticated
  test client and a small fixture, not production load. The no-JavaScript search
  also uses one movie query, including the genres displayed by its template.
- Headless Chrome 139 verified actual CDN image loading after live TMDB backfill
  on a separate local PostgreSQL database, using synthetic ranking features at
  the real diagnostic indexes 167 and 235. Autocomplete, Top 10 and More Like This
  all transition from placeholders to real posters. Browser image-error fallback
  passes. Page loads make zero TMDB API calls. Order, scores, database identities,
  catalog indexes, and stale artifact poster values remain unchanged.
- Live existing-client details returned Fellowship (120):
  `/6oom5QYQ2yQTMJIbnvbkBL9cHo6.jpg`, and Two Towers (121):
  `/5VTN0pR8gcqV3EPUHHfMGnJYN9L.jpg`. No token is logged. No production database
  was inspected or mutated and no R2 bundle was changed.

Local development retains the original `data/processed/` artifacts and filesystem
`catalog_snapshots/CURRENT`. Windows' existing `Data/Processed` casing works locally.
The public loader caches one set keyed by local CURRENT and file modification
metadata. Explicit test paths remain supported.

R2 uses this layout (additional frozen files are required for dynamic expansion):

```text
catalog_snapshots/
  CURRENT
  <snapshot_id>/
    movies.pkl
    metadata_matrix.npz
    contextual_matrix.npz
    vectorizer.joblib
    feature_names.npy
    manifest.json
```

Each manifest records dimensions, snapshot ID and SHA-256 for the five data files.
Every bundle is immutable. The publisher serializes and validates the snapshot,
uploads each object with `If-None-Match: *`, reads it back and verifies SHA-256,
then changes CURRENT using the previous ETag (`If-Match`) or creates it only if
absent. R2 supports these [conditional S3 operations](https://developers.cloudflare.com/r2/api/s3/api/).
A partial file upload never changes CURRENT. Old snapshots are retained for
investigation/recovery; no automatic deletion policy is installed.

Each running process checks the small remote CURRENT object on artifact access,
but downloads/deserializes only when its snapshot ID changes. Temporary download
files are discarded after loading. It never falls back to stale local files if
R2 is unavailable. Vectorizer vocabulary/order, matrix dimensions, finite matrix
values, index continuity, and TMDB uniqueness are validated.

The Django import adapter holds PostgreSQL transaction advisory lock `1129137220`
from current-catalog validation through expansion, R2 publication, and insertion
of the new Movie rows. Recommendation reads and bootstrap use the same lock.
Overlapping imports/deployments therefore cannot assign the same new indices.
Neon's transaction pooler is compatible with this transaction-scoped lock.

The shared catalog commits separately from user-history updates. Failure to save
an individual user's import cannot discard already published shared movies.
No catalog command deletes Movie or UserMovie rows. Existing per-user reimports
continue to replace that user's imported history as before.

### Recovery after a crash between CURRENT and the database commit

R2 and PostgreSQL do not provide a distributed atomic transaction. Publication is
ordered **complete R2 snapshot → CURRENT → database commit**. Thus PostgreSQL
never intentionally exposes an index beyond the active artifacts. A killed
process or ambiguous network response can leave CURRENT ahead of PostgreSQL.
Reads/startup fail loudly on that mismatch, rather than guessing or reverting
CURRENT (which another process may already have seen).

Pause imports and inspect the error/current snapshot. From a trusted local CLI
configured with the production Neon URL and R2 environment variables, run:

```powershell
python manage.py bootstrap_production
python manage.py bootstrap_production --recover-append-only
python manage.py bootstrap_production
```

Use the recovery flag only for this documented missing-suffix case. It verifies
all existing row identities and indices, then appends missing rows in a transaction.
It refuses gaps, conflicting identities, or a DB longer than the artifacts.
Existing poster enrichment and user records remain intact. Restart Render after
successful recovery and retry the affected user's import.

`sync_catalog` reuses the original field conversion logic but now also validates
existing identities and only fills a missing suffix, instead of overwriting
existing Movie rows. For routine startup use `bootstrap_production` without flags.

## Local Windows development

Add these nonsecret settings to your existing ignored `.env` (keep existing DB
and TMDB credentials private):

```dotenv
DEBUG=True
ARTIFACT_STORAGE_BACKEND=local
TRUST_PROXY_HEADERS=False
TURNSTILE_ENABLED=False
```

Leave `DATABASE_URL` unset/empty to use `DB_NAME`, `DB_USER`, `DB_PASSWORD`,
`DB_HOST`, `DB_PORT`. DEBUG=True permits a development-only secret fallback.
Otherwise SECRET_KEY and ALLOWED_HOSTS are required. Then:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python manage.py check
python manage.py runserver
python -m pytest
```

Tests use isolated SQLite and mocked cloud calls; they do not read `.env`.
The two existing real-artifact recommendation tests still require local artifacts.
The private friend's export script is excluded from pytest collection. Tests
cover an end-to-end synthetic signup/import/recommendation/expansion/restart flow.

## Static files, security, and operational limits

WhiteNoise follows SecurityMiddleware. Production uses
`CompressedManifestStaticFilesStorage` with `/static/` and generated `staticfiles/`.
There is no media storage for Letterboxd CSVs. Error pages do not show tracebacks.
Logs omit raw exception values and TMDB response bodies, which may contain URLs,
credentials or private data. R2 errors report the failed stage and safe diagnostics.
V1 does not send email; configure SMTP before adding an email/password-reset flow.

`check --deploy` intentionally reports `security.W005` and `security.W021`:
HSTS subdomains and preload remain disabled until you control and audit the actual
domain and all its subdomains. They are not silenced. HSTS itself, HTTPS redirect,
and secure cookies are enabled with DEBUG=False. Proxy trust must only be enabled
behind the deployment platform's controlled reverse proxy. Railway documents
`X-Real-IP` as its client-address header; CineMatchd never uses client-supplied
`X-Forwarded-For` for abuse limits. See [Railway's public-networking header specification](https://docs.railway.com/networking/public-networking/specs-and-limits)
and [Django's proxy-header guidance](https://docs.djangoproject.com/en/6.0/ref/settings/#secure-proxy-ssl-header).

## Authentication and import abuse protection

Production registration requires Cloudflare Turnstile and server-side Siteverify
validation. Configure a widget restricted to the production hostname, then set:

```dotenv
TURNSTILE_ENABLED=True
TURNSTILE_SITE_KEY=<public-widget-site-key>
TURNSTILE_SECRET_KEY=<private-siteverify-secret>
```

The application refuses to start with Turnstile enabled and either key missing.
Local development and tests set `TURNSTILE_ENABLED=False`. The secret is sent only
from Django to Siteverify; it must never appear in templates, logs, or commits.
Siteverify has a three-second timeout and registration fails closed on upstream
errors. Tokens are also checked for the `register` action and request hostname.

Rate limits use the `core_ratelimitbucket` PostgreSQL table created by migration.
Atomic database updates make counters shared across Gunicorn workers/replicas and
durable across Railway restarts without adding Redis. The tradeoff is one or two
small database writes per protected POST and fixed-window boundary bursts. The
defaults are:

- registration: 5 attempts per IP per 10 minutes, plus 20 per IP per hour;
- login: 10 failed attempts per IP per 10 minutes and 5 per username/IP pair;
- import: 3 attempts per authenticated user per 15 minutes.

Successful login reservations are removed; failed login reservations expire with
the window. All 429 responses include `Retry-After`. Security logs contain the
endpoint, event, status, reason category, authenticated user ID when available,
and a keyed digest of the client address—not raw IPs or submitted form data.

Registration also has a screen-reader-hidden honeypot. It is supplemental; CSRF,
database-backed rate limits, and Turnstile remain the primary controls. Rate and
bot checks run before user creation, password hashing, ZIP parsing, TMDB calls,
catalog mutation, R2 publication, or ImportJob creation.

Optional rate values are listed in `.env.example`. Apply migrations during deploy
before serving traffic. To inspect suspected synthetic accounts without changing
production data:

```text
python manage.py inspect_suspicious_users --prefix ratelimit_
python manage.py inspect_suspicious_users --prefix ratelimit_ --delete --dry-run
```

Only after reviewing the output should an operator deliberately omit `--dry-run`
while retaining `--delete`. Deletion uses Django ORM cascades and is never run by
startup or deployment code.

The current single-worker/single-thread Gunicorn configuration serializes PBKDF2
password hashing and long imports. A local pre-protection burst of 50 independent
valid signups took 94.585 seconds and created 50 users. This makes 30–38 second
request durations consistent with requests queueing behind prior signup hashes or
an import; it does not point to Neon compromise or justify raising the timeout.
With protection enabled, the same 50-request burst took 6.464 seconds: 5 requests
were processed and created users, while 45 returned 429 before form validation,
password hashing, or user creation.

Render Free provides 512 MB RAM and limited CPU
([compute plans](https://render.com/docs/compute-plans)). The 5,653-row real catalog
has 45,670 features and about 3.5 MiB of sparse matrix buffers. Initial Windows
measurement with Django and a synthetic user peaked around 212 MiB while loading
the catalog and running both recommendation modes; a separate one-movie expansion,
snapshot serialization/reload, and initialized S3 client peaked around 247 MiB.
The original local snapshot was not changed. This is not a Linux/Render
load benchmark. R2 transfers, snapshot validation, larger imports and Python's
allocator can raise the peak. Monitor actual Render RSS and request duration
before considering this production capacity proven. Keep one worker, one thread,
and numerical-library threads at one. Free-service cold starts and synchronous
large-import timeouts remain practical limitations; use a larger instance if
memory or runtime limits are reached.

## Repository verification (2026-09-19)

- `python -m pytest -q`: **82 passed, 3 subtests passed**, no warnings in the
  final run. This includes both original real-artifact recommendation tests.
- `python manage.py check`: passed with fake production R2/Neon configuration.
- `python manage.py check --deploy`: no errors; only the two intentional HSTS
  warnings described above. No checks were silenced.
- `python manage.py collectstatic --noinput`: passed, 136 collected assets;
  repeated collection also passed. Production hashed CSS, JavaScript, all four
  image assets, login rendering, proxy HTTPS detection, and health redirect
  exemption have automated smoke coverage.
- `python manage.py upload_artifacts_to_r2 --dry-run`: validated the current
  5,653-row local snapshot without any R2 or database access.
- `python manage.py makemigrations --check --dry-run --settings=config.test_settings`:
  no model changes/migrations needed.
- A separate temporary PostgreSQL 18 cluster on localhost successfully applied
  all migrations, bootstrapped the real catalog twice, and demonstrated that a
  second database connection waits for the catalog advisory lock. It was stopped
  afterward; the existing development PostgreSQL database was never used.
- Bash syntax checks, `pip check`, and `git diff --check` passed. Both scripts
  have executable Git modes and LF line endings.
- Automated tests use mocked R2/TMDB and isolated databases. Live R2 credentials,
  Neon connectivity, and Gunicorn on Linux remain deployment-time verification.

Created deployment files: `.env.example`, `.gitattributes`, `.python-version`,
`build.sh`, `start.sh`, `requirements-dev.txt`, `config/environment.py`,
`config/logging.py`, `src/artifacts/storage.py`, `movies/catalog.py`, the
`bootstrap_production`/`upload_artifacts_to_r2` commands, 404/500 templates,
`pytest.ini`, deployment/storage/import regression tests, and this guide.

Updated existing code: settings/test settings, WSGI startup, URL/health view,
artifact loader/store, catalog sync, import orchestration, recommendation adapter,
TMDB error handling, Letterboxd parser, runtime requirements, ignore rules and
artifact-loader tests. The parser fixes independently process watched/watchlist
when ratings are empty and retain the rating flag for unmatched movies. No
recommendation-engine mathematics or 80/20 weights changed.

New deployment dependencies are Gunicorn, WhiteNoise, dj-database-url and boto3.
Django and psycopg were installed locally but missing from the old runtime file;
they are now declared. ML package versions match the verified local environment.
Notebook/test dependencies are separated into `requirements-dev.txt`.

Official setup references: [Render Python version selection](https://render.com/docs/python-version),
[WhiteNoise Django configuration](https://whitenoise.readthedocs.io/en/stable/django.html).

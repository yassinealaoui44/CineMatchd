# Poster repair on the ZIP-import version

This branch is based on `feature/letterboxd-zip-import` at
`c8c08e012659f313431555ad9c3b604aa018e918`. It reuses reviewed poster-only code
from `f5d6129` and retains every ZIP feature file unchanged.

## Diagnosis (2026-09-20)

A read-only transaction against the configured Neon database found **5,696 Movie
rows, 562 missing posters**, and no additional malformed poster paths.

| Movie | catalog_index | TMDB ID | Stored poster |
| --- | ---: | ---: | --- |
| The Fellowship of the Ring | 167 | 120 | empty |
| The Two Towers | 235 | 121 | empty |
| The Crimes of Grindelwald | 1787 | 338952 | present |

The old `extract_tmdb_metadata()` in `notebooks/02_movie_metadata.ipynb` omitted
`poster_path`. The local active artifact snapshot contains 5,653 movies and 562
missing posters from the older Letterboxd source. This is missing persisted
metadata, not an image-size or ranking bug. The two Neon rows still need repair;
this observation cannot establish whether an earlier command was never run,
ran against another database, or whether rows were subsequently restored.

Live TMDB details for IDs 120 and 121 returned usable paths. Dry-run and repair
against an isolated in-memory snapshot copy changed its missing count from 562
to 560. No configured Neon rows or original artifacts were modified.

## Full presentation path

- Top 10 and More Like This retain the engine's ordered `catalog_index` and
  scores. `recommendations.services._recommendation_items()` fetches current
  PostgreSQL `Movie.poster_path` and calls `Movie.get_poster_url(size="w185")`.
  Artifact poster values are not used as overrides or fallbacks.
- `templates/components/recommendation_list.html` renders that URL as the image
  `src`. Missing paths use the CineMatchd placeholder; image-load errors still
  reveal the existing hidden fallback.
- Autocomplete reads `Movie` through `search_catalog()` and returns w92 URLs;
  browser JavaScript uses those URLs and falls back on image errors. The Movie
  property retains w342. These requests make no poster-resolution TMDB calls.
- `movies/presentation.py` handles leading slashes, missing/sentinel values,
  malformed paths and legacy HTTP(S) image URLs centrally.

## Resolution and persistence

`backfill_posters` always skips valid stored posters without fetching TMDB.
Missing/invalid posters with a known ID use details directly. Without an ID,
resolution requires a unique exact normalized title/original-title and year match,
followed by details confirming the ID. Ambiguous, undated, wrong-year and duplicate
catalog identities are rejected. A confidently discovered ID can be saved even
when no usable poster is available; the poster is then reported unresolved.

Only `poster_path`, a newly discovered `tmdb_id`, and `updated_at` are written.
Conditional updates guard against concurrent changes. No Movie rows are recreated,
no UserMovie records change, and no matrices, vectorizers or artifact files change.
The command is idempotent. Individual failures report exception types without
credential-bearing messages and allow the next movie to proceed.

`--dry-run` performs TMDB reads and reports **proposed** repairs; it writes nothing.
`--limit` bounds incomplete movies attempted. `--only-missing` suppresses progress
for already-complete rows; they are skipped in either mode. `--catalog-index` and
`--tmdb-id` narrow the selection. `--delay` defaults to 0.25 seconds between
incomplete movies; existing TMDB retries/backoff remain active. Summary counts
include scanned, already complete, repairs, repairs through existing IDs,
discovered IDs, unresolved and errors.

Catalog sync already validates alignment and only appends missing suffix rows.
It never overwrites repaired paths or discovered IDs with empty artifact metadata.
The regression test executes `sync_catalog` to prove this. Dynamic expansion
already parses and persists TMDB ID/poster metadata; normalization now also runs
when creating a new Movie. Recommendation mathematics are unchanged.

## Staged Neon procedure (operator executes)

Run these from the deployed revision containing this branch, in the intended
production environment. Keep its existing database/TMDB environment variables;
do not use `config.test_settings` or the disposable test PostgreSQL settings.
No migration, artifact rebuild, catalog resync or token output is needed.

1. Count missing posters and preview 20 public catalog rows:

```powershell
python manage.py shell -c "from django.db.models import Q; from movies.models import Movie; rows = Movie.objects.filter(Q(poster_path__isnull=True) | Q(poster_path='')).order_by('catalog_index'); print('Missing poster count:', rows.count()); print(list(rows.values('catalog_index','title','year','tmdb_id','poster_path')[:20]))"
```

Inspect both diagnostic rows:

```powershell
python manage.py shell -c "from movies.models import Movie; print(list(Movie.objects.filter(catalog_index__in=[167,235]).values('catalog_index','title','year','tmdb_id','poster_path')))"
```

For invalid-but-nonempty paths, also count everything the backfill considers incomplete:

```powershell
python manage.py shell -c "from movies.models import Movie; from movies.presentation import normalized_poster_path; print('Missing or invalid:', sum(not normalized_poster_path(p) for p in Movie.objects.values_list('poster_path',flat=True)))"
```

2. Preview 20 incomplete movies, without writing:

```powershell
python manage.py backfill_posters --dry-run --only-missing --limit 20
```

3. After reviewing the preview, repair Fellowship only:

```powershell
python manage.py backfill_posters --catalog-index 167 --tmdb-id 120
```

4. Verify the persisted value and presentation URL:

```powershell
python manage.py shell -c "from movies.models import Movie; m=Movie.objects.get(catalog_index=167,tmdb_id=120); print(m.catalog_index,m.title,m.tmdb_id,m.poster_path,m.get_poster_url(size='w185')); assert m.get_poster_url(size='w185'), 'Poster is still unresolved'"
```

Open the application and search for Fellowship in More Like This. Its autocomplete
poster should load immediately; when ranked as a result, it should also display
in Top 10/More Like This. Do not expect metadata repair to change ranking.

5. Only after the sample is verified, repair the remaining incomplete rows:

```powershell
python manage.py backfill_posters --only-missing
```

6. Repeat step 1 and inspect both diagnostic rows again. Review the final
`Unresolved` and `Errors` counts. Retry errors after resolving their cause.

## Verification and remaining placeholders

Automated tests cover URL normalization, conservative matching, duplicate IDs,
concurrency, dry-run, idempotence, persistence, sync preservation, dynamic expansion,
ZIP import and real engine scores/order before and after repair. The two diagnostic
rows pass from missing placeholders through command persistence to rendered w185
images and autocomplete w92 URLs. HTTP calls are prohibited during that rendering
test. Poster and ZIP integration tests also run on disposable PostgreSQL 18.

Browser smoke checks use isolated users/catalogs and live TMDB/CDN reads. Production
users are never modified. ZIP regressions retain the one native file input and all
existing validation/privacy behavior.

Legitimate placeholders remain for movies without a TMDB poster or confident
identity, duplicate/ambiguous matches, API errors and inaccessible image URLs.
A syntactically valid existing URL is not re-fetched or CDN-probed by backfill;
frontend load-failure fallback remains the protection for stale 404 URLs. Restoring
an older database or creating one from an old snapshot requires backfilling again.

Verification for this revision: full suite **184 passed, 7 subtests passed**;
focused poster/integration suite on disposable PostgreSQL 18 **52 passed**.
Django checks and migration detection passed (no migrations). Test warnings only
reported the unbuilt `staticfiles` directory. Chrome 139 and Edge 153 passed ZIP
signup/login/import/reimport and live-CDN posters in both recommendation pages,
with JavaScript enabled and disabled; autocomplete images were checked with
JavaScript enabled. No Brave, Firefox or physical-phone claim is made.

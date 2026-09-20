# Poster metadata repair

The older Letterboxd baseline was built by `notebooks/02_movie_metadata.ipynb`.
Its `extract_tmdb_metadata()` omitted `poster_path`. The saved catalog therefore
has missing image metadata even for movies with a correct TMDB ID. Catalog sync
copies this metadata; its append-only behavior deliberately does not overwrite
existing Movie rows. Rebuilding recommendation artifacts is not needed for repair.

Read-only diagnostics on 2026-09-20 found 562 missing posters among 5,654 movies
in the configured database. The active local snapshot has 5,653 rows and the same
562 missing posters, all from the older `letterboxd` source:

| Movie | catalog_index | TMDB ID | Stored poster |
| --- | ---: | ---: | --- |
| The Fellowship of the Ring | 167 | 120 | empty |
| The Two Towers | 235 | 121 | empty |
| The Crimes of Grindelwald | 1787 | 338952 | present |

Live TMDB details resolved both LOTR posters in a disposable in-memory copy of the
local snapshot. That copy had 560 missing posters after the two targeted repairs.
The original artifacts and configured database were not modified; their missing
poster count remained 562. The other missing posters have not all been queried.

## Inspect Neon without changing it

Run from the deployed revision (or its checkout) with the intended production
`DATABASE_URL` and normal production settings supplied through the environment.
Do not use `config.test_settings` for these operational commands. No migrations
or catalog/matrix rebuilds are required.

Count missing posters and preview the first 20:

```powershell
python manage.py shell -c "from django.db.models import Q; from movies.models import Movie; rows = Movie.objects.filter(Q(poster_path__isnull=True) | Q(poster_path='')).order_by('catalog_index'); print('Missing posters:', rows.count()); print(list(rows.values('catalog_index', 'title', 'year', 'tmdb_id', 'poster_path')[:20]))"
```

The model currently uses an empty string, not SQL NULL, for missing poster paths;
the diagnostic includes both. The repair command also recognizes invalid paths
such as whitespace and legacy `nan`/`None` strings.

## Preview, then repair

First preview at most 20 incomplete movies:

```powershell
python manage.py backfill_posters --dry-run --only-missing --limit 20
```

Dry-run performs TMDB reads but makes **no database writes**. Its counts are
proposed repairs. TMDB credentials must be supplied through the normal environment.

Optional previews of individual rows:

```powershell
python manage.py backfill_posters --dry-run --catalog-index 167
python manage.py backfill_posters --dry-run --tmdb-id 121
```

After reviewing the preview, repair all incomplete movies:

```powershell
python manage.py backfill_posters --only-missing
```

Repeat the count/preview diagnostic afterward. Normal page requests read the
persisted posters immediately. They do not call TMDB. The command is safe to rerun:
valid stored posters are always skipped. It makes no R2 writes and does not load
or update recommendation artifacts. Recreating a database from an older snapshot
would require backfilling that new database again.

## Resolution and limits

- Existing valid path: reused without any TMDB request.
- Missing/invalid path with TMDB ID: details lookup for that ID, then persist its
  usable poster. The details response must confirm the requested ID.
- Missing TMDB ID: require one unique exact normalized title (or original title)
  and release-year match. Ambiguous, undated, and wrong-year matches are rejected.
  Another catalog row owning the ID also blocks the repair.
- Confidently resolved IDs can be saved even when TMDB has no usable poster.
  The poster remains unresolved and the placeholder remains visible.
- Only `poster_path`, a newly resolved `tmdb_id`, and `updated_at` can be written.
  Updates guard against concurrent changes; they never change `catalog_index`,
  delete/recreate Movie rows, or touch UserMovie records.

`--limit` counts incomplete movies attempted, not already-complete rows inspected.
`--only-missing` suppresses complete-row progress output; complete rows are never
refetched in either mode. `--verbosity 0` suppresses per-movie progress.
`--delay` defaults to 0.25 seconds between incomplete movies. The existing TMDB
client retains its rate-limit/server-error retries. Individual failures are
reported without secret-bearing exception text and do not stop later movies.
Summary `Unresolved` and `Errors` are separate counts.

Rendering keeps the existing sizes: w185 for recommendation lists, w92 for
autocomplete, and w342 for the Movie property. Path validation/URL construction
is centralized in `movies/presentation.py`; valid legacy HTTP(S) image URLs are
also supported. Missing or malformed paths return an empty URL so the existing
CineMatchd placeholder and image-error fallback remain in use. URL syntax does
not prove an image still exists on the CDN; syntactically valid broken URLs are
not refetched by this command.

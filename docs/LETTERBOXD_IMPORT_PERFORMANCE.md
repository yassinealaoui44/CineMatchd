# Letterboxd import performance

Measured on 2026-09-22 from baseline commit `6c92135`. All benchmarks use
isolated temporary snapshots. Synthetic TMDB calls are mocked with 10 ms
latency; the two private exports were read locally and their movie histories
were never logged or committed.

## What the baseline did

- CSV sources were already combined into a unique title/year interaction map.
- Catalog title/year matching was already a single pandas merge, approximately
  O(user movies + catalog movies).
- Unmatched rows were resolved through TMDB sequentially.
- Every resolved movie scanned the complete catalog again for its TMDB ID.
- Every new movie separately generated features, called `transform`, copied the
  catalog DataFrame, and called sparse `vstack` twice.
- Snapshot publication was already once per import, not once per movie.
- The Django adapter called `UserMovie.update_or_create` once per interaction.
- The web flow called the artifact loader for validation, processing, and
  post-publication database synchronization. Local cache hits reduced disk I/O,
  but R2 publication invalidated its cache and the final load could redownload
  the new snapshot.

The resulting dynamic-expansion path combined sequential network waits with
repeated O(new movies × growing catalog/matrix) work.

## Synthetic benchmark

Scenarios contain 2%, 20%, and 75% unmatched movies respectively. Times are
seconds. Each expansion case publishes one real local temporary snapshot.

| Movies | Scenario | Before | After | TMDB calls | Snapshots | Stacks before → after |
|---:|---|---:|---:|---:|---:|---:|
| 100 | mostly cataloged | 0.201 | 0.107 | 2 | 1 | 4 → 2 |
| 100 | moderate unmatched | 0.440 | 0.142 | 20 | 1 | 40 → 2 |
| 100 | many unmatched | 1.369 | 0.283 | 75 | 1 | 150 → 2 |
| 500 | mostly cataloged | 0.272 | 0.126 | 10 | 1 | 20 → 2 |
| 500 | moderate unmatched | 1.765 | 0.370 | 100 | 1 | 200 → 2 |
| 500 | many unmatched | 6.485 | 1.089 | 375 | 1 | 750 → 2 |
| 1,000 | mostly cataloged | 0.432 | 0.122 | 20 | 1 | 40 → 2 |
| 1,000 | moderate unmatched | 3.460 | 0.616 | 200 | 1 | 400 → 2 |
| 1,000 | many unmatched | 16.571 | 2.106 | 750 | 1 | 1,500 → 2 |
| 2,000 | mostly cataloged | 1.095 | 0.189 | 40 | 1 | 80 → 2 |
| 2,000 | moderate unmatched | 7.523 | 1.146 | 400 | 1 | 800 → 2 |
| 2,000 | many unmatched | 27.871 | 4.149 | 1,500 | 1 | 3,000 → 2 |

The TMDB call count is unchanged for already-unique inputs because calls remain
necessary; their wall time is reduced by four-worker bounded concurrency. A
duplicate title/year regression test confirms duplicate source rows now make one
call. Failures are isolated per movie and result ordering remains deterministic.

### Instrumented 2,000 / many-unmatched breakdown

The extra timing wrappers add overhead, so these totals should be compared only
to each other, not to the table above.

| Stage | Before (s) | After (s) |
|---|---:|---:|
| Normalization | 0.017 | 0.022 |
| Existing catalog matching | 0.057 | 0.062 |
| TMDB request wall time | 16.500 | 3.995 |
| Feature generation | 0.029 | 0.020 |
| Metadata vectorization | 2.831 | 0.004 |
| Contextual vectorization | 1.287 | <0.001 |
| Sparse matrix append | 1.648 | <0.001 |
| Artifact snapshot creation | 0.198 | 0.069 |
| Resolution/publication total | 41.119 | 4.218 |
| Total | 41.205 | 4.307 |

The remaining baseline time is primarily repeated DataFrame copies, catalog
validation/scans, and per-movie orchestration. The optimized path builds catalog
lookups once, transforms the represented batch once, appends each matrix once,
validates the complete result, and publishes once.

## Private-export regressions

Labels are intentionally anonymous. TMDB responses were deterministic local
mocks with known features, so no private titles or live requests were exposed.

| Export | Unique interactions | Misses / TMDB calls | Before total | After total | Before resolution | After resolution |
|---|---:|---:|---:|---:|---:|---:|
| export_1 | 729 | 242 | 20.643 s | 1.804 s | 20.398 s | 1.304 s |
| export_2 | 581 | 7 | 2.418 s | 1.665 s | 2.077 s | 1.166 s |

ZIP validation took 0.009/0.010 seconds for export_1 and 0.006/0.005 seconds
for export_2 before/after. CSV normalization and matching remained below 0.5
seconds in every run. Both exports completed with zero unresolved mock results.

## Database and artifact behavior

- New shared `Movie` suffix rows continue to use `bulk_create` under the catalog
  lock after the complete snapshot is published.
- `UserMovie` persistence now uses one bulk lookup plus `bulk_create` and
  `bulk_update` in batches of 500. A 200-row create and re-import regression is
  bounded to at most 12 SQL statements per operation rather than one
  `update_or_create` call per movie.
- The initial artifacts are passed through the import operation and the newly
  built in-memory artifacts are passed directly to PostgreSQL synchronization.
  No post-publication artifact reload is needed.
- Local and R2 publication still validate a complete immutable snapshot before
  switching `CURRENT`; R2 keeps its compare-and-swap pointer update.

## Watchlist behavior and request timeouts

Watchlist-only dynamic expansion was not removed. Although those rows do not
shape the taste vector, the current product persists every imported interaction
through a required `UserMovie.movie` relation and exposes watchlist titles in the
library. Skipping expansion would silently drop visible state or require a new
unresolved-watchlist product model.

Gunicorn is configured with a 120-second timeout. Mostly-cataloged imports are
now dominated by CSV and batched database work, but an import with hundreds of
true misses can still exceed browser or worker patience when TMDB is slow,
rate-limits requests, or retries 5xx responses. A future background import job is
still recommended for that worst case; increasing timeouts is not the primary
fix and no Celery/Redis infrastructure is introduced here.

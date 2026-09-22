from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor
import logging
from numbers import Integral

import pandas as pd

from src.artifacts.loader import (
    RecommenderArtifacts,
    load_recommender_artifacts,
)
from src.artifacts.store import (
    DEFAULT_SNAPSHOT_ROOT,
    save_catalog_snapshot,
)
from src.catalog.expansion import (
    append_movies_to_catalog,
    NoKnownMetadataFeatures,
    raise_no_known_metadata_features,
)
from src.importers.letterboxd import build_movie_key
from src.services.import_performance import ImportPerformance


logger = logging.getLogger(__name__)
DEFAULT_TMDB_WORKERS = 4


def _log_expansion_failure(movie, movies, metadata, contextual, *, unresolved):
    # Never interpolate arbitrary TMDB values, exception text, or user history.
    tmdb_id = movie.get("tmdb_id")
    if not isinstance(tmdb_id, Integral):
        tmdb_id = None
    logger.log(
        logging.WARNING if unresolved else logging.ERROR,
        "Catalog expansion %s stage=append_movie_to_catalog tmdb_id=%s "
        "catalog_index=unallocated candidate_catalog_index=%s "
        "catalog_size=%s metadata_shape=%s contextual_shape=%s",
        "unresolved" if unresolved else "failed", tmdb_id, len(movies),
        len(movies), metadata.shape, contextual.shape, exc_info=True,
    )


# User-specific fields that may come from
# the Letterboxd importer.
KNOWN_USER_FIELDS = (
    "rating",
    "has_rating",
    "watched",
    "in_watchlist",
    "first_watched",
    "last_watched",
    "diary_entries",
    "rewatch_count",
    "rating_source",
    "has_diary_entry",
    "in_watched_export",
)


@dataclass
class ImportServiceResult:
    user_history: pd.DataFrame
    unresolved_movies: pd.DataFrame
    expanded_movies: pd.DataFrame

    snapshot_id: str | None

    initial_catalog_size: int
    final_catalog_size: int
    artifacts: RecommenderArtifacts | None = None
    performance: ImportPerformance | None = None


def _catalog_tmdb_lookup(movies):
    """Build the O(1) TMDB-ID lookup once for the complete import."""
    if "tmdb_id" not in movies.columns:
        return {}
    lookup = {}
    ids = pd.to_numeric(movies["tmdb_id"], errors="coerce")
    for tmdb_id, catalog_index in zip(ids, movies["catalog_index"]):
        if pd.notna(tmdb_id):
            lookup.setdefault(int(tmdb_id), int(catalog_index))
    return lookup


def _catalog_identity_lookup(movies):
    """Build the same normalized title/year key used by the CSV matcher."""
    lookup = {}
    years = movies["year"] if "year" in movies.columns else [None] * len(movies)
    for title, year, catalog_index in zip(
        movies["title"], years, movies["catalog_index"],
    ):
        lookup.setdefault(build_movie_key(title, year), int(catalog_index))
    return lookup


def _is_missing(value):
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return value is None


def _merge_interaction(target, source):
    """Merge duplicate source rows without losing user-specific state."""
    for field in ("watched", "in_watchlist", "has_rating", "has_diary_entry", "in_watched_export"):
        if field in source:
            target[field] = bool(target.get(field, False)) or (
                False if _is_missing(source[field]) else bool(source[field])
            )
    if "rating" in source and not _is_missing(source["rating"]):
        target["rating"] = source["rating"]
        target["has_rating"] = True
    for field in ("first_watched", "last_watched"):
        value = source.get(field)
        current = target.get(field)
        if not _is_missing(value):
            if _is_missing(current):
                target[field] = value
            elif field == "first_watched":
                target[field] = min(current, value)
            else:
                target[field] = max(current, value)
    for field in ("diary_entries", "rewatch_count"):
        value = source.get(field)
        if not _is_missing(value):
            current = target.get(field)
            target[field] = value if _is_missing(current) else max(current, value)
    for field in KNOWN_USER_FIELDS:
        if field in source and field not in target:
            target[field] = source[field]


def _deduplicate_unmatched_movies(unmatched_movies):
    """Resolve every normalized title/year identity at most once per import."""
    rows = []
    positions = {}
    for position, source in enumerate(unmatched_movies.to_dict("records")):
        title = source.get("title")
        key = None if _is_missing(title) or not str(title).strip() else build_movie_key(
            title, source.get("year"),
        )
        if key is None:
            rows.append(source)
            continue
        existing = positions.get(key)
        if existing is None:
            positions[key] = len(rows)
            rows.append(source)
        else:
            _merge_interaction(rows[existing], source)
    return pd.DataFrame(rows, columns=unmatched_movies.columns)


def _deduplicate_history(user_history):
    if user_history.empty or "catalog_index" not in user_history:
        return user_history.reset_index(drop=True)
    rows = []
    positions = {}
    for source in user_history.to_dict("records"):
        catalog_index = int(source["catalog_index"])
        if catalog_index not in positions:
            positions[catalog_index] = len(rows)
            source["catalog_index"] = catalog_index
            rows.append(source)
        else:
            _merge_interaction(rows[positions[catalog_index]], source)
    return pd.DataFrame(rows, columns=user_history.columns)


def _get_history_columns(
    user_history,
    unmatched_movies,
):
    """
    Determine which user-specific columns should
    be preserved when an unmatched movie becomes
    matched through TMDB.
    """

    if len(user_history.columns) > 0:
        columns = [
            column
            for column
            in user_history.columns
            if column != "catalog_index"
        ]

        if columns:
            return columns

    return [
        column
        for column in KNOWN_USER_FIELDS
        if column in unmatched_movies.columns
    ]


def _build_history_row(
    unmatched_row,
    catalog_index,
    history_columns,
):
    """
    Convert one previously-unmatched Letterboxd
    interaction into a user_history row.
    """

    result = {
        "catalog_index":
            int(catalog_index),
    }

    for column in history_columns:
        result[column] = (
            unmatched_row.get(column)
        )

    return result


def resolve_unmatched_movies(
    user_history,
    unmatched_movies,
    artifacts,
    tmdb_client,
    snapshot_root=DEFAULT_SNAPSHOT_ROOT,
    *,
    max_workers=DEFAULT_TMDB_WORKERS,
    performance=None,
):
    """Resolve unique misses concurrently and append represented movies once."""
    performance = performance or ImportPerformance()
    user_history = user_history.copy().reset_index(drop=True)
    unmatched_movies = _deduplicate_unmatched_movies(
        unmatched_movies.copy().reset_index(drop=True)
    )
    working_movies = artifacts.movies
    working_metadata = artifacts.metadata_matrix
    working_contextual = artifacts.contextual_matrix
    initial_catalog_size = len(working_movies)
    history_columns = _get_history_columns(user_history, unmatched_movies)
    resolved_history_rows = []
    unresolved_rows = []
    expanded_rows = []
    performance.set_count("unmatched_unique_movies", len(unmatched_movies))

    identity_lookup = _catalog_identity_lookup(working_movies)
    tmdb_lookup = _catalog_tmdb_lookup(working_movies)
    rows = unmatched_movies.to_dict("records")
    resolved_movies = {}
    resolved_indices = {}
    requests = []

    for position, row in enumerate(rows):
        title = row.get("title")
        if _is_missing(title) or not str(title).strip():
            unresolved_rows.append({**row, "unresolved_reason": "missing_title"})
            continue
        identity = build_movie_key(title, row.get("year"))
        catalog_index = identity_lookup.get(identity)
        if catalog_index is not None:
            resolved_indices[position] = catalog_index
            continue
        year = None if _is_missing(row.get("year")) else int(row["year"])
        requests.append((position, str(title), year))

    def resolve_one(title, year):
        return tmdb_client.resolve_and_fetch(title=title, year=year)

    performance.set_count("tmdb_calls", len(requests))
    if requests:
        with performance.stage("tmdb_requests"):
            if max_workers > 1 and len(requests) > 1:
                with ThreadPoolExecutor(
                    max_workers=min(int(max_workers), len(requests)),
                    thread_name_prefix="tmdb-import",
                ) as executor:
                    futures = {
                        position: executor.submit(resolve_one, title, year)
                        for position, title, year in requests
                    }
                    for position, _, _ in requests:
                        try:
                            resolved_movies[position] = futures[position].result()
                        except Exception:
                            logger.warning(
                                "TMDB resolution failed stage=tmdb_request request_index=%s",
                                position,
                                exc_info=True,
                            )
                            unresolved_rows.append({
                                **rows[position], "unresolved_reason": "tmdb_error",
                            })
            else:
                for position, title, year in requests:
                    try:
                        resolved_movies[position] = resolve_one(title, year)
                    except Exception:
                        logger.warning(
                            "TMDB resolution failed stage=tmdb_request request_index=%s",
                            position,
                            exc_info=True,
                        )
                        unresolved_rows.append({
                            **rows[position], "unresolved_reason": "tmdb_error",
                        })

    pending_movies = []
    pending_positions = []
    pending_by_tmdb = {}
    for position, _, _ in requests:
        if position not in resolved_movies:
            continue
        movie = resolved_movies[position]
        if movie is None:
            unresolved_rows.append({
                **rows[position], "unresolved_reason": "tmdb_not_found",
            })
            continue
        tmdb_id = movie.get("tmdb_id")
        if tmdb_id is not None:
            tmdb_id = int(tmdb_id)
            if tmdb_id in tmdb_lookup:
                resolved_indices[position] = tmdb_lookup[tmdb_id]
                continue
            pending = pending_by_tmdb.get(tmdb_id)
            if pending is not None:
                pending_positions[pending].append(position)
                continue
            pending_by_tmdb[tmdb_id] = len(pending_movies)
        pending_movies.append(movie)
        pending_positions.append([position])

    if pending_movies:
        try:
            expansion = append_movies_to_catalog(
                movies=working_movies,
                metadata_matrix=working_metadata,
                contextual_matrix=working_contextual,
                vectorizer=artifacts.vectorizer,
                feature_names=artifacts.feature_names,
                new_movies=pending_movies,
                performance=performance,
            )
        except Exception:
            failed = next(
                (movie for movie in pending_movies if movie.get("tmdb_id") is None),
                pending_movies[0],
            )
            _log_expansion_failure(
                failed, working_movies, working_metadata, working_contextual,
                unresolved=False,
            )
            raise

        working_movies = expansion.movies
        working_metadata = expansion.metadata_matrix
        working_contextual = expansion.contextual_matrix
        added_by_tmdb = {
            int(movie["tmdb_id"]): int(movie["catalog_index"])
            for movie in expansion.added_movies
        }
        unrepresented_ids = {
            int(movie["tmdb_id"])
            for movie in expansion.unrepresented_movies
            if movie.get("tmdb_id") is not None
        }
        for movie in expansion.unrepresented_movies:
            try:
                raise_no_known_metadata_features()
            except NoKnownMetadataFeatures:
                _log_expansion_failure(
                    movie, artifacts.movies, artifacts.metadata_matrix,
                    artifacts.contextual_matrix, unresolved=True,
                )
        for movie in expansion.added_movies:
            expanded_rows.append({
                "catalog_index": int(movie["catalog_index"]),
                "tmdb_id": movie.get("tmdb_id"),
                "title": movie.get("title"),
                "year": movie.get("year"),
            })
        for pending_index, movie in enumerate(pending_movies):
            tmdb_id = movie.get("tmdb_id")
            if tmdb_id is not None and int(tmdb_id) in added_by_tmdb:
                for position in pending_positions[pending_index]:
                    resolved_indices[position] = added_by_tmdb[int(tmdb_id)]
            elif tmdb_id is not None and int(tmdb_id) in unrepresented_ids:
                for position in pending_positions[pending_index]:
                    unresolved_rows.append({
                        **rows[position],
                        "unresolved_reason": "no_known_metadata_features",
                    })

    for position, row in enumerate(rows):
        catalog_index = resolved_indices.get(position)
        if catalog_index is not None:
            resolved_history_rows.append(
                _build_history_row(row, catalog_index, history_columns)
            )

    if resolved_history_rows:
        user_history = pd.concat(
            [user_history, pd.DataFrame(resolved_history_rows)],
            ignore_index=True,
            sort=False,
        )
        user_history = _deduplicate_history(user_history)

    snapshot_id = artifacts.snapshot_id
    runtime_artifacts = artifacts
    if expanded_rows:
        from src.artifacts.storage import get_r2_store

        runtime_artifacts = RecommenderArtifacts(
            working_movies, working_metadata, working_contextual,
            artifacts.vectorizer, artifacts.feature_names, artifacts.source,
            artifacts.snapshot_id,
        )
        if artifacts.source == "r2":
            snapshot_id = get_r2_store().publish(
                runtime_artifacts,
                expected_snapshot_id=artifacts.snapshot_id,
                performance=performance,
            )
            runtime_artifacts.source = "r2"
        else:
            with performance.stage("artifact_snapshot_creation"):
                snapshot_id = save_catalog_snapshot(
                    movies=working_movies,
                    metadata_matrix=working_metadata,
                    contextual_matrix=working_contextual,
                    feature_names=artifacts.feature_names,
                    snapshot_root=snapshot_root,
                )
            performance.increment("snapshot_publications")
            runtime_artifacts.source = "snapshot"
        runtime_artifacts.snapshot_id = snapshot_id

    performance.set_count("expanded_movies", len(expanded_rows))
    performance.set_count("unresolved_movies", len(unresolved_rows))
    return ImportServiceResult(
        user_history=user_history,
        unresolved_movies=pd.DataFrame(unresolved_rows),
        expanded_movies=pd.DataFrame(expanded_rows),
        snapshot_id=snapshot_id,
        initial_catalog_size=initial_catalog_size,
        final_catalog_size=len(working_movies),
        artifacts=runtime_artifacts,
        performance=performance,
    )


def _unpack_import_result(result):
    """
    Support a few common return styles from the
    existing Letterboxd importer without forcing
    us to rename/refactor it.
    """

    if (
        isinstance(result, tuple)
        and len(result) == 2
    ):
        return result

    if isinstance(result, dict):
        return (
            result["user_history"],
            result["unmatched_movies"],
        )

    if (
        hasattr(result, "user_history")
        and hasattr(
            result,
            "unmatched_movies",
        )
    ):
        return (
            result.user_history,
            result.unmatched_movies,
        )

    raise TypeError(
        "Letterboxd importer must return "
        "(user_history, unmatched_movies), "
        "a dict containing those fields, or "
        "an object exposing those attributes."
    )


def process_letterboxd_import(
    importer,
    tmdb_client,
    snapshot_root=
        DEFAULT_SNAPSHOT_ROOT,
    loader_kwargs=None,
    *,
    artifacts=None,
    performance=None,
    max_workers=DEFAULT_TMDB_WORKERS,
):
    """
    High-level CineMatchd import operation.

    `importer` must be a callable accepting the
    current movies catalog.

    Example:

        importer=lambda catalog:
            existing_import_function(
                ...,
                movies_catalog=catalog,
            )
    """

    loader_kwargs = loader_kwargs or {}
    performance = performance or ImportPerformance()
    if artifacts is None:
        with performance.stage("artifact_load"):
            artifacts = load_recommender_artifacts(
                snapshot_root=snapshot_root,
                **loader_kwargs,
            )
        performance.increment("artifact_loads")

    import_result = importer(
        artifacts.movies
    )

    (
        user_history,
        unmatched_movies,
    ) = _unpack_import_result(
        import_result
    )

    with performance.stage("unmatched_resolution"):
        return resolve_unmatched_movies(
            user_history=user_history,
            unmatched_movies=unmatched_movies,
            artifacts=artifacts,
            tmdb_client=tmdb_client,
            snapshot_root=snapshot_root,
            max_workers=max_workers,
            performance=performance,
        )

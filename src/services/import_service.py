from dataclasses import dataclass
import logging
from numbers import Integral

import pandas as pd

from src.artifacts.loader import (
    load_recommender_artifacts,
)
from src.artifacts.store import (
    DEFAULT_SNAPSHOT_ROOT,
    save_catalog_snapshot,
)
from src.catalog.expansion import (
    append_movie_to_catalog,
    NoKnownMetadataFeatures,
)


logger = logging.getLogger(__name__)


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


def _find_catalog_index_by_tmdb_id(
    movies,
    tmdb_id,
):
    """
    Return catalog_index if a TMDB movie already
    exists in CineMatchd.

    Returns None otherwise.
    """

    if (
        tmdb_id is None
        or "tmdb_id" not in movies.columns
    ):
        return None

    ids = pd.to_numeric(
        movies["tmdb_id"],
        errors="coerce",
    )

    matches = movies.loc[
        ids.eq(int(tmdb_id))
    ]

    if matches.empty:
        return None

    return int(
        matches.iloc[0][
            "catalog_index"
        ]
    )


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
):
    r"""
    Resolve imported movies that were not found
    in the current CineMatchd catalog.

    Flow:

        unmatched Letterboxd movie
                    ↓
                TMDB lookup
                    ↓
        already known by TMDB ID?
              /             \
            yes              no
             ↓                ↓
      use existing      vectorize + append
      catalog_index
              \             /
               ↓           ↓
                 user_history
                      ↓
          save catalog snapshot if
          new movies were actually added
    """

    user_history = (
        user_history
        .copy()
        .reset_index(drop=True)
    )

    unmatched_movies = (
        unmatched_movies
        .copy()
        .reset_index(drop=True)
    )

    # append_movie_to_catalog returns new objects; no eager full-set copies.
    working_movies = artifacts.movies
    working_metadata = artifacts.metadata_matrix
    working_contextual = artifacts.contextual_matrix

    initial_catalog_size = len(
        working_movies
    )

    history_columns = (
        _get_history_columns(
            user_history,
            unmatched_movies,
        )
    )

    resolved_history_rows = []
    unresolved_rows = []
    expanded_rows = []

    for _, row in (
        unmatched_movies.iterrows()
    ):

        title = row.get("title")
        year = row.get("year")

        if pd.isna(title) or not str(
            title
        ).strip():
            unresolved = row.to_dict()
            unresolved[
                "unresolved_reason"
            ] = "missing_title"

            unresolved_rows.append(
                unresolved
            )

            continue

        if pd.isna(year):
            year = None
        else:
            year = int(year)

        movie = (
            tmdb_client
            .resolve_and_fetch(
                title=str(title),
                year=year,
            )
        )

        if movie is None:
            unresolved = row.to_dict()
            unresolved[
                "unresolved_reason"
            ] = "tmdb_not_found"

            unresolved_rows.append(
                unresolved
            )

            continue

        # Important edge case:
        #
        # Letterboxd title matching may have failed,
        # but TMDB may reveal that this movie is
        # actually already in our catalog.
        catalog_index = (
            _find_catalog_index_by_tmdb_id(
                working_movies,
                movie.get("tmdb_id"),
            )
        )

        if catalog_index is None:

            try:
                expansion = append_movie_to_catalog(
                    movies=working_movies,
                    metadata_matrix=
                        working_metadata,
                    contextual_matrix=
                        working_contextual,
                    vectorizer=
                        artifacts.vectorizer,
                    feature_names=
                        artifacts.feature_names,
                    movie=movie,
                )
            except NoKnownMetadataFeatures:
                # A valid TMDB record can contain only out-of-vocabulary
                # people and no genres/keywords. Keep the existing unresolved
                # import semantics; never refit or append an unusable zero row.
                _log_expansion_failure(
                    movie, working_movies, working_metadata, working_contextual,
                    unresolved=True,
                )
                unresolved = row.to_dict()
                unresolved["unresolved_reason"] = "no_known_metadata_features"
                unresolved_rows.append(unresolved)
                continue
            except Exception:
                _log_expansion_failure(
                    movie, working_movies, working_metadata, working_contextual,
                    unresolved=False,
                )
                raise

            working_movies = (
                expansion.movies
            )

            working_metadata = (
                expansion.metadata_matrix
            )

            working_contextual = (
                expansion.contextual_matrix
            )

            catalog_index = (
                expansion.catalog_index
            )

            expanded_rows.append(
                {
                    "catalog_index":
                        catalog_index,
                    "tmdb_id":
                        movie.get("tmdb_id"),
                    "title":
                        movie.get("title"),
                    "year":
                        movie.get("year"),
                }
            )

        resolved_history_rows.append(
            _build_history_row(
                unmatched_row=row,
                catalog_index=
                    catalog_index,
                history_columns=
                    history_columns,
            )
        )

    if resolved_history_rows:

        resolved_history = pd.DataFrame(
            resolved_history_rows
        )

        user_history = pd.concat(
            [
                user_history,
                resolved_history,
            ],
            ignore_index=True,
            sort=False,
        )

    snapshot_id = (
        artifacts.snapshot_id
    )

    # Save only once, after ALL movies in this
    # import have been processed.
    #
    # We do not want one snapshot per movie.
    if expanded_rows:
        from src.artifacts.storage import get_r2_store
        from src.artifacts.loader import RecommenderArtifacts

        if artifacts.source == "r2":
            snapshot_id = get_r2_store().publish(
                RecommenderArtifacts(
                    working_movies, working_metadata, working_contextual,
                    artifacts.vectorizer, artifacts.feature_names, "r2",
                ),
                expected_snapshot_id=artifacts.snapshot_id,
            )
        else:
            snapshot_id = save_catalog_snapshot(
                movies=working_movies,
                metadata_matrix=working_metadata,
                contextual_matrix=working_contextual,
                feature_names=artifacts.feature_names,
                snapshot_root=snapshot_root,
            )

    return ImportServiceResult(
        user_history=user_history,

        unresolved_movies=pd.DataFrame(
            unresolved_rows
        ),

        expanded_movies=pd.DataFrame(
            expanded_rows
        ),

        snapshot_id=snapshot_id,

        initial_catalog_size=
            initial_catalog_size,

        final_catalog_size=
            len(working_movies),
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

    loader_kwargs = (
        loader_kwargs or {}
    )

    artifacts = (
        load_recommender_artifacts(
            snapshot_root=
                snapshot_root,
            **loader_kwargs,
        )
    )

    import_result = importer(
        artifacts.movies
    )

    (
        user_history,
        unmatched_movies,
    ) = _unpack_import_result(
        import_result
    )

    return resolve_unmatched_movies(
        user_history=user_history,
        unmatched_movies=
            unmatched_movies,
        artifacts=artifacts,
        tmdb_client=tmdb_client,
        snapshot_root=
            snapshot_root,
    )

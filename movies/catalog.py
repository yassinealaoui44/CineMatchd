"""Django catalog consistency boundary; recommendation mathematics stay in src."""
from contextlib import contextmanager
import logging

import pandas as pd
from django.db import connection, transaction

from movies.models import Movie
from src.artifacts.loader import load_recommender_artifacts
from src.catalog.expansion import validate_catalog_alignment

logger = logging.getLogger(__name__)
CATALOG_LOCK_ID = 1129137220


class CatalogConsistencyError(RuntimeError):
    pass


@contextmanager
def catalog_lock():
    """Transaction-scoped lock also works with Neon's transaction pooler."""
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CATALOG_LOCK_ID])
        elif connection.vendor != "sqlite":
            raise CatalogConsistencyError("Catalog locking requires PostgreSQL.")
        # SQLite is used only by the isolated test settings.
        yield


def validate_database_catalog(artifacts, *, allow_prefix=False):
    validate_catalog_alignment(
        artifacts.movies, artifacts.metadata_matrix, artifacts.contextual_matrix,
        artifacts.feature_names,
    )
    if "catalog_index" not in artifacts.movies:
        raise CatalogConsistencyError("Artifact catalog is missing catalog_index.")
    rows = list(Movie.objects.order_by("catalog_index").values_list(
        "catalog_index", "tmdb_id", "title", "year",
    ))
    count = len(artifacts.movies)
    if len(rows) > count or (not allow_prefix and len(rows) != count):
        raise CatalogConsistencyError(
            f"Database/artifact mismatch: {len(rows)} Movie rows, {count} artifact rows. "
            "Stop catalog writes; inspect CURRENT. For a verified missing suffix, "
            "use bootstrap_production --recover-append-only."
        )
    for expected, (catalog_index, tmdb_id, title, year) in enumerate(rows):
        if catalog_index != expected:
            raise CatalogConsistencyError(f"Database catalog_index sequence breaks at row {expected}.")
        artifact_row = artifacts.movies.iloc[expected]
        artifact_tmdb = artifact_row.get("tmdb_id")
        artifact_year = artifact_row.get("year")
        # Poster recovery may fill a formerly absent TMDB ID/year in PostgreSQL.
        # Where the artifact has an ID it must match; otherwise use title/year.
        if pd.notna(artifact_tmdb):
            matches = tmdb_id == int(artifact_tmdb)
        else:
            matches = title == str(artifact_row.get("title", ""))
            if pd.notna(artifact_year):
                matches = matches and year == int(artifact_year)
        if not matches:
            raise CatalogConsistencyError(f"Database/artifact movie identity differs at catalog_index {expected}.")
    return len(rows)


def append_missing_movies(artifacts):
    """Only fill a validated suffix. Never rewrite/delete existing Movie rows."""
    from movies.management.commands.sync_catalog import movie_defaults

    start = validate_database_catalog(artifacts, allow_prefix=True)
    Movie.objects.bulk_create([
        Movie(catalog_index=int(row["catalog_index"]), **movie_defaults(row))
        for _, row in artifacts.movies.iloc[start:].iterrows()
    ], batch_size=500)
    return validate_database_catalog(artifacts)


def bootstrap_catalog(*, recover_append_only=False):
    with catalog_lock():
        artifacts = load_recommender_artifacts()
        if not Movie.objects.exists() or recover_append_only:
            count = append_missing_movies(artifacts)
        else:
            count = validate_database_catalog(artifacts)
        logger.info("Catalog verified: %s movies, metadata/contextual rows aligned", count)
        return count

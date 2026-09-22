from dataclasses import dataclass
from contextvars import ContextVar
from datetime import date, datetime
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from django.db import transaction
from django.utils import timezone

from accounts.models import Profile
from library.models import UserMovie
from movies.models import Movie

from .models import ImportJob
from src.services.import_performance import ImportPerformance


logger = logging.getLogger(__name__)
_active_performance = ContextVar("letterboxd_import_performance", default=None)


class ImportProcessingError(Exception):
    """A safe, user-facing import failure."""


@dataclass(frozen=True)
class DjangoImportResult:
    job: ImportJob
    matched_count: int
    expanded_count: int
    unresolved_count: int


def _is_missing(value):
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _optional_int(value):
    return None if _is_missing(value) else int(value)


def _optional_string(value):
    return "" if _is_missing(value) else str(value)


def _optional_date(value):
    if _is_missing(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def _boolean(value):
    return False if _is_missing(value) else bool(value)


def _write_transient_uploads(directory, uploads):
    for filename, upload in uploads.items():
        destination = Path(directory) / filename
        with destination.open("wb") as output:
            for chunk in upload.chunks():
                output.write(chunk)


def _process_transient_import(directory):
    from src.catalog.tmdb import TMDBClient
    from src.importers.letterboxd import import_letterboxd_user
    from src.services.import_service import process_letterboxd_import
    from src.artifacts.loader import load_recommender_artifacts
    from movies.catalog import catalog_lock, validate_database_catalog, append_missing_movies

    performance = _active_performance.get() or ImportPerformance()
    with catalog_lock():
        with performance.stage("artifact_load"):
            artifacts = load_recommender_artifacts()
        performance.increment("artifact_loads")
        with performance.stage("postgres_catalog_validation"):
            validate_database_catalog(artifacts)
        result = process_letterboxd_import(
            importer=lambda catalog: import_letterboxd_user(
                directory, catalog, performance=performance,
            ),
            tmdb_client=TMDBClient(),
            artifacts=artifacts,
            performance=performance,
        )
        # R2 CURRENT is complete before any new Movie rows become visible.
        # Commit this shared catalog independently of per-user import persistence.
        if result.expanded_movies is not None and not result.expanded_movies.empty:
            with performance.stage("postgres_movie_persistence"):
                append_missing_movies(result.artifacts)
        return result


def _minimal_movie_defaults(catalog_row):
    genres = catalog_row.get("genres")
    directors = catalog_row.get("directors")
    cast = catalog_row.get("cast")
    return {
        "tmdb_id": _optional_int(catalog_row.get("tmdb_id")),
        "title": _optional_string(catalog_row.get("title")) or "Untitled",
        "original_title": _optional_string(catalog_row.get("original_title")),
        "year": _optional_int(catalog_row.get("year")),
        "genres": genres if isinstance(genres, list) else [],
        "directors": directors if isinstance(directors, list) else [],
        "cast": cast if isinstance(cast, list) else [],
        "runtime": _optional_int(catalog_row.get("runtime")),
        "overview": _optional_string(catalog_row.get("overview")),
        "poster_path": _optional_string(catalog_row.get("poster_path")),
        "backdrop_path": _optional_string(catalog_row.get("backdrop_path")),
        "catalog_source": _optional_string(catalog_row.get("catalog_source")) or "base",
    }


def _ensure_database_movies(catalog_indices, artifacts=None):
    from src.artifacts.loader import load_recommender_artifacts

    existing = set(
        Movie.objects.filter(catalog_index__in=catalog_indices).values_list(
            "catalog_index",
            flat=True,
        )
    )
    missing_indices = sorted(set(catalog_indices) - existing)
    if not missing_indices:
        return

    artifacts = artifacts or load_recommender_artifacts()
    catalog = artifacts.movies.set_index("catalog_index", drop=False)
    missing_movies = []
    for catalog_index in missing_indices:
        if catalog_index not in catalog.index:
            raise ValueError(f"Catalog index {catalog_index} is missing from artifacts.")
        row = catalog.loc[catalog_index]
        missing_movies.append(Movie(
            catalog_index=int(catalog_index),
            **_minimal_movie_defaults(row),
        ))
    Movie.objects.bulk_create(missing_movies, batch_size=500)


def _persist_user_history(user, user_history, artifacts=None):
    history = user_history.copy()
    if history.empty:
        raise ValueError("No Letterboxd movie interactions were found.")

    history = history.drop_duplicates(subset="catalog_index", keep="last")
    catalog_indices = [int(value) for value in history["catalog_index"].tolist()]
    _ensure_database_movies(catalog_indices, artifacts=artifacts)
    movies_by_index = {
        movie.catalog_index: movie
        for movie in Movie.objects.filter(catalog_index__in=catalog_indices)
    }
    existing_by_movie_id = {
        interaction.movie_id: interaction
        for interaction in UserMovie.objects.filter(
            user=user,
            movie_id__in=[movie.pk for movie in movies_by_index.values()],
        )
    }
    create_rows = []
    update_rows = []
    now = timezone.now()
    for _, row in history.iterrows():
        catalog_index = int(row["catalog_index"])
        rating = row.get("rating")
        has_rating = _boolean(row.get("has_rating")) and not _is_missing(rating)
        defaults = {
            "rating": None if not has_rating else float(rating),
            "watched": _boolean(row.get("watched")),
            "in_watchlist": _boolean(row.get("in_watchlist")),
            "first_watched": _optional_date(row.get("first_watched")),
            "last_watched": _optional_date(row.get("last_watched")),
            "diary_entries": _optional_int(row.get("diary_entries")) or 0,
            "rewatch_count": _optional_int(row.get("rewatch_count")) or 0,
        }
        movie = movies_by_index[catalog_index]
        interaction = existing_by_movie_id.get(movie.pk)
        if interaction is None:
            create_rows.append(UserMovie(user=user, movie=movie, **defaults))
        else:
            for field, value in defaults.items():
                setattr(interaction, field, value)
            interaction.updated_at = now
            update_rows.append(interaction)

    UserMovie.objects.bulk_create(create_rows, batch_size=500)
    if update_rows:
        UserMovie.objects.bulk_update(
            update_rows,
            fields=[
                "rating", "watched", "in_watchlist", "first_watched",
                "last_watched", "diary_entries", "rewatch_count", "updated_at",
            ],
            batch_size=500,
        )

    UserMovie.objects.filter(user=user).exclude(
        movie__catalog_index__in=catalog_indices
    ).delete()

    return len(catalog_indices)


def run_letterboxd_import(user, uploads):
    """Run the existing importer and atomically persist its Django state."""
    job = ImportJob.objects.create(
        user=user,
        status=ImportJob.Status.PROCESSING,
        started_at=timezone.now(),
    )

    performance = ImportPerformance()
    performance.set_count("uploaded_csv_files", len(uploads))
    token = _active_performance.set(performance)
    stage = "write_temporary_csvs"
    try:
        with TemporaryDirectory(prefix="cinematchd-letterboxd-") as directory:
            with performance.stage("temporary_upload_write"):
                _write_transient_uploads(directory, uploads)
            stage = "process_catalog_import"
            result = _process_transient_import(directory)

        stage = "summarize_import"
        expanded_count = len(result.expanded_movies)
        unresolved_count = len(result.unresolved_movies)

        with transaction.atomic():
            stage = "persist_user_history"
            with performance.stage("user_movie_persistence"):
                total_history = _persist_user_history(
                    user,
                    result.user_history,
                    artifacts=getattr(result, "artifacts", None),
                )
            matched_count = max(total_history - expanded_count, 0)
            completed_at = timezone.now()

            stage = "complete_import_job"
            job.status = ImportJob.Status.COMPLETED
            job.matched_count = matched_count
            job.expanded_count = expanded_count
            job.unresolved_count = unresolved_count
            job.completed_at = completed_at
            job.error_message = ""
            job.save(
                update_fields=[
                    "status",
                    "matched_count",
                    "expanded_count",
                    "unresolved_count",
                    "completed_at",
                    "error_message",
                    "updated_at",
                ]
            )

            stage = "complete_onboarding"
            profile, _ = Profile.objects.get_or_create(user=user)
            profile.onboarding_completed_at = completed_at
            profile.save(update_fields=["onboarding_completed_at", "updated_at"])

        performance.finish()
        logger.info("Letterboxd import performance %s", performance.log_fields())

        return DjangoImportResult(
            job=job,
            matched_count=matched_count,
            expanded_count=expanded_count,
            unresolved_count=unresolved_count,
        )
    except Exception as error:
        performance.finish()
        logger.info("Letterboxd import performance failed %s", performance.log_fields())
        logger.exception(
            "Letterboxd import failed user_id=%s job_id=%s stage=%s",
            user.pk, job.pk, stage,
        )
        job.status = ImportJob.Status.FAILED
        job.error_message = f"Import processing failed ({type(error).__name__}). Check server configuration and catalog alignment."
        job.completed_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "error_message",
                "completed_at",
                "updated_at",
            ]
        )
        raise ImportProcessingError(
            "CineMatchd couldn't process those files. Check the exports and try again."
        ) from error
    finally:
        _active_performance.reset(token)

from dataclasses import dataclass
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


logger = logging.getLogger(__name__)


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

    with catalog_lock():
        validate_database_catalog(load_recommender_artifacts())
        result = process_letterboxd_import(
            importer=lambda catalog: import_letterboxd_user(directory, catalog),
            tmdb_client=TMDBClient(),
        )
        # R2 CURRENT is complete before any new Movie rows become visible.
        # Commit this shared catalog independently of per-user import persistence.
        append_missing_movies(load_recommender_artifacts())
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


def _ensure_database_movies(catalog_indices):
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

    artifacts = load_recommender_artifacts()
    catalog = artifacts.movies.set_index("catalog_index", drop=False)
    for catalog_index in missing_indices:
        if catalog_index not in catalog.index:
            raise ValueError(f"Catalog index {catalog_index} is missing from artifacts.")
        row = catalog.loc[catalog_index]
        Movie.objects.update_or_create(
            catalog_index=int(catalog_index),
            defaults=_minimal_movie_defaults(row),
        )


def _persist_user_history(user, user_history):
    history = user_history.copy()
    if history.empty:
        raise ValueError("No Letterboxd movie interactions were found.")

    history = history.drop_duplicates(subset="catalog_index", keep="last")
    catalog_indices = [int(value) for value in history["catalog_index"].tolist()]
    _ensure_database_movies(catalog_indices)
    movies_by_index = {
        movie.catalog_index: movie
        for movie in Movie.objects.filter(catalog_index__in=catalog_indices)
    }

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
        UserMovie.objects.update_or_create(
            user=user,
            movie=movies_by_index[catalog_index],
            defaults=defaults,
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

    stage = "write_temporary_csvs"
    try:
        with TemporaryDirectory(prefix="cinematchd-letterboxd-") as directory:
            _write_transient_uploads(directory, uploads)
            stage = "process_catalog_import"
            result = _process_transient_import(directory)

        stage = "summarize_import"
        expanded_count = len(result.expanded_movies)
        unresolved_count = len(result.unresolved_movies)

        with transaction.atomic():
            stage = "persist_user_history"
            total_history = _persist_user_history(user, result.user_history)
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

        return DjangoImportResult(
            job=job,
            matched_count=matched_count,
            expanded_count=expanded_count,
            unresolved_count=unresolved_count,
        )
    except Exception as error:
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

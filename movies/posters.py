from dataclasses import dataclass
import unicodedata

from django.db import transaction
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import Movie
from .presentation import normalized_poster_path


def missing_poster_movies():
    """Select absent metadata in SQL, including legacy serialized null values."""
    return Movie.objects.alias(
        _poster_value=Lower(Trim("poster_path")),
    ).filter(_poster_value__in=("", "none", "null", "nan"))


@dataclass(frozen=True)
class PosterRepairResult:
    status: str
    poster_recovered: bool = False
    tmdb_id_resolved: bool = False
    poster_path: str = ""
    tmdb_id: int | None = None
    reason: str = ""
    error: str = ""


def _normalized_title(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _search_result_year(result):
    try:
        release_date = parse_date(str(result.get("release_date") or ""))
    except ValueError:
        return None
    return release_date.year if release_date else None


def select_reliable_tmdb_match(results, *, title, year=None):
    """Require one exact normalized title/year identity; never pick the first tie."""
    expected_title = _normalized_title(title)
    if not expected_title or year is None:
        return None
    matches = {}
    for result in results or []:
        if not isinstance(result, dict):
            continue
        tmdb_id = result.get("id")
        if not isinstance(tmdb_id, int) or isinstance(tmdb_id, bool) or tmdb_id <= 0:
            continue
        titles = {_normalized_title(result.get(key)) for key in ("title", "original_title")}
        if expected_title in titles and _search_result_year(result) == int(year):
            matches[tmdb_id] = result
    return next(iter(matches.values())) if len(matches) == 1 else None


def repair_movie_poster(movie, *, tmdb_client=None, dry_run=False):
    """Resolve poster metadata off the request path; dry runs never mutate rows/objects."""
    existing_path = normalized_poster_path(movie.poster_path)
    if existing_path:
        return PosterRepairResult(status="reused", poster_path=existing_path, tmdb_id=movie.tmdb_id)
    if movie.tmdb_id is None and (not movie.title.strip() or movie.year is None):
        return PosterRepairResult(status="unresolved", reason="An exact title and release year are required.")

    try:
        if tmdb_client is None:
            from src.catalog.tmdb import TMDBClient

            tmdb_client = TMDBClient()

        resolved_tmdb_id = movie.tmdb_id
        if resolved_tmdb_id is None:
            match = select_reliable_tmdb_match(
                tmdb_client.search_movie(_normalized_title(movie.title), year=movie.year),
                title=movie.title,
                year=movie.year,
            )
            if match is None:
                return PosterRepairResult(status="unresolved", reason="No unique exact title/year match.")
            resolved_tmdb_id = match["id"]

        metadata = tmdb_client.get_movie_metadata(resolved_tmdb_id)
        if not isinstance(metadata, dict) or metadata.get("tmdb_id") != resolved_tmdb_id:
            return PosterRepairResult(status="unresolved", reason="TMDB details did not confirm the requested ID.")

        updates = {}
        if movie.tmdb_id is None:
            if Movie.objects.exclude(pk=movie.pk).filter(tmdb_id=resolved_tmdb_id).exists():
                return PosterRepairResult(status="unresolved", reason="TMDB ID already belongs to another catalog row.")
            updates["tmdb_id"] = resolved_tmdb_id

        poster_path = normalized_poster_path(metadata.get("poster_path"))
        if poster_path:
            updates["poster_path"] = poster_path

        if updates and not dry_run:
            # Do not overwrite a repair or identity change made during the lookup.
            # The UPDATE never includes catalog_index or any recommendation metadata.
            with transaction.atomic():
                changed = Movie.objects.filter(
                    pk=movie.pk,
                    catalog_index=movie.catalog_index,
                    tmdb_id=movie.tmdb_id,
                    poster_path=movie.poster_path,
                ).update(**updates, updated_at=timezone.now())
            if not changed:
                return PosterRepairResult(status="unresolved", reason="Movie changed during lookup; retry later.")
            for field, value in updates.items():
                setattr(movie, field, value)

        return PosterRepairResult(
            status="recovered" if poster_path else "unresolved",
            poster_recovered=bool(poster_path),
            tmdb_id_resolved="tmdb_id" in updates,
            poster_path=poster_path,
            tmdb_id=resolved_tmdb_id,
            reason="" if poster_path else "TMDB returned no usable poster.",
        )
    except Exception as error:
        # Exception URLs/messages may include TMDB credentials. Report only the type.
        return PosterRepairResult(status="error", error=f"Poster lookup failed ({type(error).__name__}).")

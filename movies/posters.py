from dataclasses import dataclass

from django.utils.dateparse import parse_date

from .models import Movie


@dataclass(frozen=True)
class PosterRepairResult:
    status: str
    poster_recovered: bool = False
    tmdb_id_resolved: bool = False
    error: str = ""


def _normalized_title(value):
    return " ".join(str(value or "").casefold().split())


def _search_result_year(result):
    release_date = str(result.get("release_date") or "")
    if len(release_date) < 4:
        return None
    try:
        return int(release_date[:4])
    except ValueError:
        return None


def select_reliable_tmdb_match(results, *, title, year=None):
    """Choose only an exact-title TMDB result, preferring the requested year."""
    expected_title = _normalized_title(title)
    exact_matches = [
        result
        for result in results or []
        if expected_title
        and expected_title
        in {
            _normalized_title(result.get("title")),
            _normalized_title(result.get("original_title")),
        }
    ]

    if not exact_matches:
        return None

    if year is None:
        return exact_matches[0]

    year_matches = [
        result for result in exact_matches if _search_result_year(result) == int(year)
    ]
    if year_matches:
        return year_matches[0]

    undated_matches = [
        result for result in exact_matches if _search_result_year(result) is None
    ]
    if len(exact_matches) == 1 and undated_matches:
        return undated_matches[0]

    return None


def _safe_metadata_updates(movie, metadata, resolved_tmdb_id=None):
    updates = {}
    tmdb_id = metadata.get("tmdb_id") or resolved_tmdb_id

    if movie.tmdb_id is None and tmdb_id is not None:
        tmdb_id = int(tmdb_id)
        duplicate_exists = Movie.objects.exclude(pk=movie.pk).filter(tmdb_id=tmdb_id).exists()
        if duplicate_exists:
            raise ValueError(f"TMDB ID {tmdb_id} already belongs to another movie.")
        updates["tmdb_id"] = tmdb_id

    poster_path = str(metadata.get("poster_path") or "").strip()
    if poster_path:
        updates["poster_path"] = poster_path

    if movie.year is None and metadata.get("year") is not None:
        updates["year"] = int(metadata["year"])

    if movie.release_date is None and metadata.get("release_date"):
        release_date = parse_date(str(metadata["release_date"]))
        if release_date:
            updates["release_date"] = release_date

    return updates


def repair_movie_poster(movie, *, tmdb_client=None):
    """Recover and persist one missing poster without changing catalog alignment."""
    if movie.poster_path:
        return PosterRepairResult(status="reused")

    original_catalog_index = movie.catalog_index

    try:
        if tmdb_client is None:
            from src.catalog.tmdb import TMDBClient

            tmdb_client = TMDBClient()

        resolved_tmdb_id = movie.tmdb_id
        if resolved_tmdb_id is None:
            search_results = tmdb_client.search_movie(movie.title, year=movie.year)
            match = select_reliable_tmdb_match(
                search_results,
                title=movie.title,
                year=movie.year,
            )
            if match is None or match.get("id") is None:
                return PosterRepairResult(status="unresolved")
            resolved_tmdb_id = int(match["id"])

        metadata = tmdb_client.get_movie_metadata(resolved_tmdb_id)
        if not isinstance(metadata, dict):
            return PosterRepairResult(status="unresolved")

        updates = _safe_metadata_updates(
            movie,
            metadata,
            resolved_tmdb_id=resolved_tmdb_id,
        )
        tmdb_id_resolved = movie.tmdb_id is None and "tmdb_id" in updates

        if updates:
            for field, value in updates.items():
                setattr(movie, field, value)
            movie.save(update_fields=[*updates, "updated_at"])

        if movie.catalog_index != original_catalog_index:
            raise RuntimeError("Poster repair changed catalog_index.")

        poster_recovered = bool(movie.poster_path)
        return PosterRepairResult(
            status="recovered" if poster_recovered else "unresolved",
            poster_recovered=poster_recovered,
            tmdb_id_resolved=tmdb_id_resolved,
        )
    except Exception as error:
        return PosterRepairResult(status="error", error=str(error))

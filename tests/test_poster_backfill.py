from io import StringIO
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from movies.catalog import append_missing_movies, validate_database_catalog
from movies.models import Movie
from movies.posters import repair_movie_poster, select_reliable_tmdb_match
from movies.presentation import movie_poster_url
from src.catalog.tmdb import TMDBClient


@pytest.mark.parametrize("value", [None, "", "  ", "None", "null", "nan", float("nan"),
    "javascript:alert(1)", "data:image/png;base64,abc", "/../poster.jpg", "/folder/poster.jpg",
    "https://", "https://[broken/poster.jpg", "https://user:password@example.com/poster.jpg",
    "https://example.com/not-an-image", "https://example.com/poster.jpg\nignored"])
def test_invalid_paths_have_no_image_url(value):
    assert movie_poster_url(value) == ""


@pytest.mark.parametrize("path", ["/poster.jpg", "poster.jpg", "//poster.jpg", " /poster.jpg "])
def test_relative_paths_have_exactly_one_separator(path):
    assert movie_poster_url(path, size="w342") == "https://image.tmdb.org/t/p/w342/poster.jpg"


def test_uppercase_legacy_url_scheme_is_normalized():
    assert movie_poster_url("HTTPS://cdn.example.com/poster.jpg") == "https://cdn.example.com/poster.jpg"


@pytest.mark.parametrize("year,results", [
    (None, [{"id": 1, "title": "Dune", "release_date": "2021-09-15"}]),
    (2021, [{"id": 1, "title": "Dune", "release_date": ""}]),
    (2021, [{"id": 1, "title": "Dune", "release_date": "2021-invalid"}]),
    (2021, [{"id": 1, "title": "Dune Part Two", "release_date": "2021-09-15"}]),
    (2021, [{"id": 1, "title": "Dune", "release_date": "1984-12-14"}]),
    (2021, [{"id": i, "title": "Dune", "release_date": "2021-09-15"} for i in (1, 2)]),
    (2021, [{"id": None, "title": "Dune", "release_date": "2021-09-15"}]),
])
def test_uncertain_search_results_are_rejected(year, results):
    assert select_reliable_tmdb_match(results, title="Dune", year=year) is None


def test_match_normalizes_case_unicode_and_spacing_without_fuzzy_matching():
    result = {"id": 1, "title": "Another title", "original_title": "Ｄｕｎｅ", "release_date": "2021-09-15"}
    assert select_reliable_tmdb_match([result], title=" DUNE  ", year=2021) == result


@pytest.fixture
def missing_movie(db):
    return Movie.objects.create(catalog_index=8, title="Arrival", year=2016, tmdb_id=100)


@pytest.fixture
def tmdb():
    client = Mock()
    client.get_movie_metadata.return_value = {"tmdb_id": 100, "poster_path": "/arrival.jpg"}
    client.search_movie.return_value = [{"id": 100, "title": "Arrival", "release_date": "2016-09-01"}]
    return client


def run_backfill(tmdb, **options):
    stdout, stderr = StringIO(), StringIO()
    with patch("movies.management.commands.backfill_posters.TMDBClient", return_value=tmdb):
        call_command("backfill_posters", stdout=stdout, stderr=stderr, delay=0, **options)
    return stdout.getvalue(), stderr.getvalue()


@pytest.mark.django_db
def test_dry_run_previews_live_resolution_without_mutating_any_field(missing_movie, tmdb):
    missing_movie.tmdb_id = None
    missing_movie.save(update_fields=["tmdb_id"])
    before = list(Movie.objects.values())
    output, errors = run_backfill(tmdb, dry_run=True)
    assert "DRY RUN" in output and "would repair" in output
    assert "TMDB IDs proposed: 1" in output
    assert "Posters repaired:" not in output
    assert not errors
    assert list(Movie.objects.values()) == before
    result = repair_movie_poster(missing_movie, tmdb_client=tmdb, dry_run=True)
    assert result.poster_recovered and result.tmdb_id_resolved
    assert missing_movie.poster_path == "" and missing_movie.tmdb_id is None


@pytest.mark.django_db
def test_backfill_is_idempotent_and_preserves_identity_and_other_metadata(missing_movie, tmdb):
    before = Movie.objects.values().get(pk=missing_movie.pk)
    tmdb.get_movie_metadata.return_value.update(year=1999, release_date="1999-01-01", title="Changed")
    output, errors = run_backfill(tmdb)
    assert "Poster repaired from tmdb_id: 1" in output and not errors
    after = Movie.objects.values().get(pk=missing_movie.pk)
    assert {key for key in before if before[key] != after[key]} == {"poster_path", "updated_at"}
    run_backfill(tmdb)
    tmdb.get_movie_metadata.assert_called_once_with(100)
    tmdb.search_movie.assert_not_called()
    assert Movie.objects.count() == 1


@pytest.mark.django_db
def test_failed_movie_does_not_stop_next_repair_or_expose_credentials(missing_movie, tmdb):
    Movie.objects.create(catalog_index=9, tmdb_id=101, title="Other", year=2017)
    tmdb.get_movie_metadata.side_effect = [
        RuntimeError("https://api.example/?api_key=must-not-appear"),
        {"tmdb_id": 101, "poster_path": "/other.jpg"},
    ]
    output, errors = run_backfill(tmdb)
    assert "Errors: 1" in output and "Posters repaired: 1" in output
    assert "must-not-appear" not in output + errors
    assert Movie.objects.get(catalog_index=9).poster_path == "/other.jpg"


@pytest.mark.django_db
def test_complete_rows_need_no_tmdb_credentials():
    Movie.objects.create(catalog_index=0, title="Ready", poster_path="/ready.jpg")
    with patch("movies.management.commands.backfill_posters.TMDBClient") as client:
        call_command("backfill_posters", stdout=StringIO())
    client.assert_not_called()


@pytest.mark.django_db
def test_filters_and_limit_do_not_refetch_complete_rows(missing_movie, tmdb):
    Movie.objects.create(catalog_index=0, title="Ready", poster_path="/ready.jpg")
    Movie.objects.create(catalog_index=9, tmdb_id=101, title="Other")
    output, _ = run_backfill(tmdb, limit=1, only_missing=True)
    assert "Already complete: 0" in output
    assert "Scanned: 1" in output
    assert "already complete" not in output
    tmdb.get_movie_metadata.assert_called_once_with(100)
    assert Movie.objects.get(catalog_index=9).poster_path == ""
    tmdb.get_movie_metadata.return_value = {"tmdb_id": 101, "poster_path": "/other.jpg"}
    run_backfill(tmdb, catalog_index=9, tmdb_id=101)
    assert Movie.objects.get(catalog_index=9).poster_path == "/other.jpg"


@pytest.mark.parametrize("options", [{"limit": 0}, {"catalog_index": -1}, {"tmdb_id": 0}, {"delay": -1}, {"delay": float("nan")}])
def test_invalid_command_options_fail_before_queries(options):
    with pytest.raises(CommandError):
        call_command("backfill_posters", **options)


@pytest.mark.django_db
@pytest.mark.parametrize("path", [None, "None", " ", "/broken"])
def test_missing_or_invalid_tmdb_poster_stays_unresolved(missing_movie, tmdb, path):
    tmdb.get_movie_metadata.return_value["poster_path"] = path
    output, _ = run_backfill(tmdb)
    assert "Unresolved: 1" in output
    missing_movie.refresh_from_db()
    assert missing_movie.poster_path == ""


@pytest.mark.django_db
def test_invalid_stored_poster_can_be_repaired(missing_movie, tmdb):
    missing_movie.poster_path = "nan"
    missing_movie.save(update_fields=["poster_path"])
    run_backfill(tmdb)
    missing_movie.refresh_from_db()
    assert missing_movie.poster_path == "/arrival.jpg"


@pytest.mark.django_db
def test_wrong_details_identity_is_not_persisted(missing_movie, tmdb):
    tmdb.get_movie_metadata.return_value["tmdb_id"] = 999
    assert repair_movie_poster(missing_movie, tmdb_client=tmdb).status == "unresolved"
    missing_movie.refresh_from_db()
    assert missing_movie.poster_path == "" and missing_movie.tmdb_id == 100


@pytest.mark.django_db
def test_duplicate_identity_is_not_attached_to_second_catalog_row(missing_movie, tmdb):
    other = Movie.objects.create(catalog_index=9, title="Arrival", year=2016)
    result = repair_movie_poster(other, tmdb_client=tmdb)
    assert result.status == "unresolved"
    other.refresh_from_db()
    assert other.tmdb_id is None and other.poster_path == ""
    assert Movie.objects.count() == 2


@pytest.mark.django_db
def test_ambiguous_search_does_not_fetch_details_or_persist(missing_movie, tmdb):
    missing_movie.tmdb_id = None
    missing_movie.save(update_fields=["tmdb_id"])
    tmdb.search_movie.return_value.append({"id": 999, "title": "Arrival", "release_date": "2016-09-01"})
    result = repair_movie_poster(missing_movie, tmdb_client=tmdb)
    assert result.status == "unresolved"
    tmdb.get_movie_metadata.assert_not_called()
    missing_movie.refresh_from_db()
    assert missing_movie.tmdb_id is None and missing_movie.poster_path == ""


@pytest.mark.django_db
def test_concurrent_repair_is_not_overwritten(missing_movie, tmdb):
    def metadata(_):
        Movie.objects.filter(pk=missing_movie.pk).update(poster_path="/already-repaired.jpg")
        return {"tmdb_id": 100, "poster_path": "/late.jpg"}
    tmdb.get_movie_metadata.side_effect = metadata
    assert repair_movie_poster(missing_movie, tmdb_client=tmdb).status == "unresolved"
    missing_movie.refresh_from_db()
    assert missing_movie.poster_path == "/already-repaired.jpg"


@pytest.mark.django_db
def test_baseline_sync_preserves_poster_repairs_and_catalog_alignment(small_artifacts, tmdb):
    small_artifacts.movies.loc[0, ["poster_path", "tmdb_id"]] = [None, None]
    append_missing_movies(small_artifacts)
    movie = Movie.objects.get(catalog_index=0)
    tmdb.search_movie.return_value = [{"id": 900, "title": movie.title, "release_date": f"{movie.year}-01-01"}]
    tmdb.get_movie_metadata.return_value = {"tmdb_id": 900, "poster_path": "/repaired.jpg"}
    assert repair_movie_poster(movie, tmdb_client=tmdb).poster_recovered
    with patch("movies.catalog.load_recommender_artifacts", return_value=small_artifacts):
        call_command("sync_catalog", stdout=StringIO())
    assert validate_database_catalog(small_artifacts) == 14
    movie.refresh_from_db()
    assert movie.tmdb_id == 900 and movie.poster_path == "/repaired.jpg"


@pytest.mark.django_db
def test_dynamic_tmdb_metadata_keeps_poster_through_expansion_and_sync(small_artifacts):
    from src.catalog.expansion import append_movie_to_catalog
    metadata = TMDBClient._parse_movie_metadata({
        "id": 900, "title": "New film", "release_date": "2024-01-01", "poster_path": "/new.jpg",
        "genres": [{"name": "Drama"}], "keywords": {"keywords": [{"name": "Family"}]},
    })
    result = append_movie_to_catalog(small_artifacts.movies, small_artifacts.metadata_matrix,
        small_artifacts.contextual_matrix, small_artifacts.vectorizer, small_artifacts.feature_names, metadata)
    small_artifacts.movies = result.movies
    small_artifacts.metadata_matrix = result.metadata_matrix
    small_artifacts.contextual_matrix = result.contextual_matrix
    append_missing_movies(small_artifacts)
    movie = Movie.objects.get(catalog_index=14)
    assert movie.tmdb_id == 900 and movie.poster_path == "/new.jpg"
    assert movie.poster_url == "https://image.tmdb.org/t/p/w342/new.jpg"


@pytest.mark.django_db
def test_all_surfaces_use_saved_posters_without_changing_scores_or_order(client, missing_movie, tmdb):
    from imports.models import ImportJob
    from recommendations.services import _recommendation_items

    other = Movie.objects.create(catalog_index=2, title="Arrival Again", year=2017, poster_path="not-a-poster")
    results = pd.DataFrame([
        {"catalog_index": 8, "title": "Arrival", "year": 2016, "score": .8},
        {"catalog_index": 2, "title": "Arrival Again", "year": 2017, "score": .4},
    ])
    before = _recommendation_items(results, "score")
    assert all(item.poster_url == "" for item in before)
    assert repair_movie_poster(missing_movie, tmdb_client=tmdb).poster_recovered
    after = _recommendation_items(results, "score")
    assert [(i.catalog_index, i.rank, i.raw_score, i.display_match_score) for i in before] == [
        (i.catalog_index, i.rank, i.raw_score, i.display_match_score) for i in after
    ]
    user = get_user_model().objects.create_user(username="poster-viewer")
    ImportJob.objects.create(user=user, status=ImportJob.Status.COMPLETED)
    client.force_login(user)
    with patch("src.catalog.tmdb.TMDBClient", side_effect=AssertionError("Rendering must not query TMDB")):
        for endpoint, service in (("top_ten", "get_top_recommendations"), ("more_like_this", "get_more_like_this")):
            with patch(f"recommendations.views.{service}", return_value=after):
                response = client.get(reverse(f"recommendations:{endpoint}"), {"seed": missing_movie.pk})
                assert response.status_code == 200
                assert b"https://image.tmdb.org/t/p/w185/arrival.jpg" in response.content
                assert b"Poster unavailable for Arrival Again" in response.content
                assert b"data-poster-fallback" in response.content
        response = client.get(reverse("recommendations:movie_autocomplete"), {"q": "Arrival"})
        payload = response.json()["results"]
        assert [row["id"] for row in payload] == [missing_movie.pk, other.pk]
        assert payload[0]["poster_url"] == "https://image.tmdb.org/t/p/w92/arrival.jpg"
        assert payload[1]["poster_url"] == ""

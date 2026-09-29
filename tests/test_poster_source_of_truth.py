"""Real routes, ORM, ranking adapters and templates; only external inputs are mocked."""
from io import StringIO
import json
from statistics import median
from time import perf_counter
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from imports.models import ImportJob
from library.models import UserMovie
from movies.catalog import append_missing_movies
from movies.models import Movie


@pytest.fixture
def ready_user(client, django_user_model):
    user = django_user_model.objects.create_user(username="source-of-truth")
    ImportJob.objects.create(user=user, status=ImportJob.Status.COMPLETED)
    client.force_login(user)
    return user


def search(client, query="Film"):
    response = client.get(reverse("recommendations:movie_autocomplete"), {"q": query})
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    return {row["catalog_index"]: row for row in response.json()["results"]}


def ranking(response):
    return [(item.catalog_index, item.rank, item.raw_score, item.display_match_score)
            for item in response.context["recommendations"]]


@pytest.mark.django_db
def test_db_changes_and_backfill_reach_all_real_routes_with_stale_artifacts(
    client, ready_user, small_artifacts, monkeypatch,
):
    artifacts = small_artifacts
    artifacts.movies["poster_path"] = "/stale-artifact.jpg"
    append_missing_movies(artifacts)
    Movie.objects.update(poster_path="")
    UserMovie.objects.create(user=ready_user, movie=Movie.objects.get(catalog_index=0), rating=5, watched=True)
    seed = Movie.objects.get(catalog_index=2)
    movie = Movie.objects.get(catalog_index=4)
    identities = list(Movie.objects.values_list("pk", "catalog_index", "tmdb_id"))
    original_catalog = artifacts.movies.copy(deep=True)
    original_matrices = [artifacts.metadata_matrix.copy(), artifacts.contextual_matrix.copy()]
    original_vocabulary = dict(artifacts.vectorizer.vocabulary_)
    monkeypatch.setattr("src.artifacts.loader.load_recommender_artifacts", lambda: artifacts)

    def pages():
        responses = [
            client.get(reverse("recommendations:top_ten")),
            client.get(reverse("recommendations:more_like_this"), {"seed": seed.pk}),
        ]
        for response in responses:
            assert response.status_code == 200
            assert "no-store" in response.headers["Cache-Control"]
            assert b"stale-artifact.jpg" not in response.content
        return responses

    # Guard the entire real presentation path, including missing-poster pages.
    with patch("src.catalog.tmdb.TMDBClient") as tmdb_constructor, \
         patch("requests.sessions.Session.request") as http, \
         patch("src.artifacts.store.save_catalog_snapshot") as publish:
        before = pages()
        for path in ("", "/known-test-poster.jpg", "/changed-poster.jpg"):
            Movie.objects.filter(pk=movie.pk).update(poster_path=path)
            # Search must not even load the stale artifact input used by ranking.
            with patch("src.artifacts.loader.load_recommender_artifacts") as loader:
                payload = search(client, movie.title)[movie.catalog_index]
                loader.assert_not_called()
            assert payload["tmdb_id"] == movie.tmdb_id
            assert payload["poster_url"] == (f"https://image.tmdb.org/t/p/w92{path}" if path else "")
            for initial, response in zip(before, pages()):
                assert ranking(response) == ranking(initial)
                item = next(item for item in response.context["recommendations"] if item.catalog_index == movie.catalog_index)
                assert item.poster_url == (f"https://image.tmdb.org/t/p/w185{path}" if path else "")
                expected = f'src="{item.poster_url}"' if path else f'alt="Poster unavailable for {movie.title}"'
                assert expected.encode() in response.content

        # Mandatory missing -> command -> persisted row -> JSON -> rendered HTML chain.
        Movie.objects.filter(pk=movie.pk).update(poster_path="")
        assert search(client, movie.title)[movie.catalog_index]["poster_url"] == ""
        tmdb = Mock()
        tmdb.get_movie_metadata.return_value = {"tmdb_id": movie.tmdb_id, "poster_path": "/repaired.jpg"}
        with patch("movies.management.commands.backfill_posters.TMDBClient", return_value=tmdb):
            call_command("backfill_posters", catalog_index=movie.catalog_index, delay=0, stdout=StringIO())
            call_command("backfill_posters", catalog_index=movie.catalog_index, delay=0, stdout=StringIO())
        movie.refresh_from_db()
        assert movie.poster_path == "/repaired.jpg"
        assert search(client, movie.title)[movie.catalog_index]["poster_url"] == "https://image.tmdb.org/t/p/w92/repaired.jpg"
        for initial, response in zip(before, pages()):
            assert ranking(response) == ranking(initial)
            assert b'src="https://image.tmdb.org/t/p/w185/repaired.jpg"' in response.content
            assert b"Poster unavailable for" in response.content  # Other missing rows remain placeholders.
            assert b"data-poster-fallback" in response.content
        tmdb.get_movie_metadata.assert_called_once_with(movie.tmdb_id)
        tmdb.search_movie.assert_not_called()
        # Other mutable display fields follow the same DB precedence after ranking.
        Movie.objects.filter(pk=movie.pk).update(title="Current DB Title", year=2025)
        for initial, response in zip(before, pages()):
            assert ranking(response) == ranking(initial)
            item = next(item for item in response.context["recommendations"] if item.catalog_index == movie.catalog_index)
            assert (item.title, item.year) == ("Current DB Title", 2025)
            assert b'alt="Current DB Title poster"' in response.content
        tmdb_constructor.assert_not_called()
        http.assert_not_called()
        publish.assert_not_called()

    assert list(Movie.objects.values_list("pk", "catalog_index", "tmdb_id")) == identities
    pd.testing.assert_frame_equal(artifacts.movies, original_catalog)
    assert (artifacts.metadata_matrix != original_matrices[0]).nnz == 0
    assert (artifacts.contextual_matrix != original_matrices[1]).nnz == 0
    assert artifacts.vectorizer.vocabulary_ == original_vocabulary


@pytest.mark.django_db
def test_ten_populated_searches_use_one_movie_query_and_zero_tmdb_calls(client, ready_user):
    Movie.objects.bulk_create([
        Movie(catalog_index=index, title=f"Benchmark {index}", poster_path=f"/poster-{index}.jpg", genres=["Drama"])
        for index in range(10)
    ])
    timings = []
    with patch("src.catalog.tmdb.TMDBClient") as tmdb, \
         patch("src.artifacts.loader.load_recommender_artifacts") as artifacts, \
         patch("requests.sessions.Session.request") as http:
        for _ in range(10):
            start = perf_counter()
            with CaptureQueriesContext(connection) as queries:
                payload = search(client, "Benchmark")
            timings.append((perf_counter() - start) * 1000)
            assert len(payload) == 10 and all(row["poster_url"] for row in payload.values())
            movie_queries = [q["sql"] for q in queries if 'FROM "movies_movie"' in q["sql"]]
            assert len(movie_queries) == 1
            assert '"overview"' not in movie_queries[0]
        # The no-JavaScript search shares this queryset and also displays genres.
        with CaptureQueriesContext(connection) as queries:
            response = client.get(reverse("recommendations:more_like_this"), {"q": "Benchmark"})
        assert response.status_code == 200 and b"Drama" in response.content
        assert len([q for q in queries if 'FROM "movies_movie"' in q["sql"]]) == 1
        tmdb.assert_not_called()
        artifacts.assert_not_called()
        http.assert_not_called()
    print(f"Autocomplete ({connection.vendor}): 10 requests, median={median(timings):.2f}ms, max={max(timings):.2f}ms, TMDB=0")


@pytest.mark.django_db
def test_inspection_is_read_only_and_default_backfill_selects_only_missing():
    for index, path in enumerate(("/good.jpg", "", " None ", "nan", "null", " ")):
        Movie.objects.create(catalog_index=index, title=f"Inspect {index}", poster_path=path)
    before = list(Movie.objects.values())
    output = StringIO()
    with CaptureQueriesContext(connection) as queries, patch("src.catalog.tmdb.TMDBClient") as tmdb:
        call_command("inspect_posters", stdout=output)
        tmdb.assert_not_called()
    assert all(q["sql"].lstrip().upper().startswith("SELECT") for q in queries)
    assert "Total Movie rows: 6" in output.getvalue()
    assert "Missing posters: 5" in output.getvalue()
    rows = [json.loads(line) for line in output.getvalue().splitlines()[2:]]
    assert [row["catalog_index"] for row in rows] == [1, 2, 3, 4, 5]
    assert set(rows[0]) == {"catalog_index", "title", "year", "tmdb_id", "poster_path"}
    output = StringIO()
    call_command("inspect_posters", catalog_index=[0], stdout=output)
    assert '"poster_path": "/good.jpg"' in output.getvalue()
    assert list(Movie.objects.values()) == before

    with patch("movies.management.commands.backfill_posters.repair_movie_poster") as repair, \
         patch("movies.management.commands.backfill_posters.TMDBClient"), \
         CaptureQueriesContext(connection) as queries:
        from movies.posters import PosterRepairResult
        repair.return_value = PosterRepairResult(status="unresolved")
        call_command("backfill_posters", limit=2, delay=0, stdout=StringIO())
    assert [call.args[0].catalog_index for call in repair.call_args_list] == [1, 2]
    assert len(queries) == 1
    assert "WHERE" in queries[0]["sql"] and "LIMIT 2" in queries[0]["sql"]


@pytest.mark.django_db
def test_explicit_invalid_path_repair_and_unresolved_next_row_continue():
    first = Movie.objects.create(catalog_index=0, title="Unavailable", tmdb_id=100, poster_path="/broken")
    second = Movie.objects.create(catalog_index=1, title="Repairable", tmdb_id=101)
    tmdb = Mock()
    tmdb.get_movie_metadata.side_effect = [{"tmdb_id": 100, "poster_path": None}, {"tmdb_id": 101, "poster_path": "/good.jpg"}]
    output = StringIO()
    with patch("movies.management.commands.backfill_posters.TMDBClient", return_value=tmdb):
        call_command("backfill_posters", include_invalid=True, delay=0, stdout=output)
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.get_poster_url() == "" and second.poster_path == "/good.jpg"
    assert "Unresolved: 1" in output.getvalue() and "Posters repaired: 1" in output.getvalue()


@pytest.mark.django_db
def test_new_tmdb_movie_poster_reaches_search_during_real_zip_import(
    client, ready_user, small_artifacts, tmp_path, monkeypatch,
):
    from imports.tests import export_zip
    from src.services.import_service import process_letterboxd_import

    append_missing_movies(small_artifacts)
    monkeypatch.setattr("src.artifacts.loader.load_recommender_artifacts", lambda: small_artifacts)
    # Isolate the snapshot destination; importer, expansion and DB persistence run normally.
    monkeypatch.setattr("src.services.import_service.process_letterboxd_import", lambda **kwargs:
                        process_letterboxd_import(snapshot_root=tmp_path / "snapshots", **kwargs))
    tmdb = Mock()
    tmdb.resolve_and_fetch.return_value = {
        "tmdb_id": 999, "title": "New Discovery", "year": 2024,
        "genres": ["Drama"], "keywords": ["Family"], "directors": [], "cast": [],
        "poster_path": "/discovery.jpg",
    }
    uploads = [
        ("ratings.csv", b"Date,Name,Year,Letterboxd URI,Rating\n2026-01-01,New Discovery,2024,https://example.test/new/,5\n"),
        ("watched.csv", b"Date,Name,Year,Letterboxd URI\n2026-01-01,New Discovery,2024,https://example.test/new/\n"),
        ("watchlist.csv", b"Date,Name,Year,Letterboxd URI\n"),
    ]
    with patch("src.catalog.tmdb.TMDBClient", return_value=tmdb), \
         patch("movies.posters.repair_movie_poster") as backfill:
        response = client.post(reverse("imports:index"), {"letterboxd_zip": export_zip(uploads)})
        assert response.status_code == 302 and response.url == reverse("core:home")
        backfill.assert_not_called()
    movie = Movie.objects.get(catalog_index=14)
    assert movie.tmdb_id == 999 and movie.poster_path == "/discovery.jpg"
    assert search(client, "New Discovery")[14]["poster_url"] == "https://image.tmdb.org/t/p/w92/discovery.jpg"
    assert UserMovie.objects.get(user=ready_user, movie=movie).watched
    assert list(Movie.objects.values_list("catalog_index", flat=True)) == list(range(15))
